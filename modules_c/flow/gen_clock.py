#!/usr/bin/python3
"""
Clock generator board: convert the LTspice schematic circuit_sims/bjt/clock_gen.asc into a KiCad schematic.

usage: gen_clock.py OUTDIR
writes OUTDIR/clock_gen/clock_gen.kicad_sch (+ .kicad_pro, lib tables) and clock_gen.ports.json.

The drawing keeps the LTspice layout: every LTspice grid step (16 units) becomes 2.54 mm, so every LTspice point is
on KiCad's grid. Wires, ground and VCC flags, net labels and comments are carried over as drawn. Each part keeps its
reference and value; its KiCad symbol is placed inside the LTspice symbol's outline, in the orientation that matches
the LTspice pins, and short wires run from the KiCad pins out to the LTspice pin positions.

Changes from the simulation schematic:
- the crystal's motional model (L1, C2, R51 in series, C3 across them) is one 8 MHz crystal, Y1, at C3's position;
- the VCC supply (a voltage source) comes from the edge connector instead;
- simulation directives are left out; wires left dangling by the removed parts are dropped.

Edge connector (as on the logic boards): GND on A10/A11, VCC on B10/B11, then sys_clk1..8, sys_clk1_ef..sys_clk8_ef
(the emitter-follower outputs, for heavy loads), CLK_RST (the power-on reset that also holds the divider), RST_REQ (an
input: a reset request, pulled down on the board) and CPU_RST (the CPU's reset: set at once by RST_REQ or CLK_RST,
released only when sys_clk2 rises, by a two-stage synchronizer clocked by sys_clk6 and sys_clk2; through R72, 22 ohm,
which damps the backplane line's ringing).
"""
import os, re, sys, json, uuid
from collections import defaultdict
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import gen_boards as gb
from asc2net import PINS as LT_PINS, xform

REPO = gb.REPO
ASC = os.path.join(REPO, "circuit_sims", "bjt", "clock_gen.asc")
DEVICE_LIB = "/usr/share/kicad/symbols/Device.kicad_sym"
S = 2.54 / 16              # mm per LTspice unit
G = 1.27                   # KiCad grid
MARGIN = 25.4

CRYSTAL = {"L1", "C2", "R51", "C3"}         # motional model -> Y1, placed where C3 is
SIGNALS = [f"sys_clk{k}" for k in range(1, 9)] + [f"sys_clk{k}_ef" for k in range(1, 9)] + ["CLK_RST", "RST_REQ", "CPU_RST"]
INPUTS = ["RST_REQ"]

# KiCad symbol per LTspice symbol; pins in LTspice pin order (asc2net.PINS); None: a two-pin part either way round
KICAD = {"npn": ("tcomp:2N3904", ["1", "2", "3"]), "pnp": ("tcomp:2N3906", ["1", "2", "3"]),   # C B E
         "schottky": ("tcomp:BAT54LT1G", ["1", "3"]), "diode": ("tcomp:BAT54LT1G", ["1", "3"]),  # A K
         "res": ("Device:R_Small_US", None), "cap": ("Device:C_Small", None)}
PREFIX = {"npn": "Q", "pnp": "Q", "schottky": "D", "diode": "D", "res": "R", "cap": "C"}

def block_at(s, i):
    d = 0
    for k in range(i, len(s)):
        if s[k] == "(": d += 1
        elif s[k] == ")":
            d -= 1
            if d == 0: return s[i:k + 1]
    raise ValueError

# ---------------------------------------------------------------- symbols and instance templates
SRC = open(gb.SRC).read()
def template(lib):
    i = SRC.find(f'(lib_id "{lib}")'); i = SRC.rfind("\n\t(symbol", 0, i) + 2
    return block_at(SRC, i)
gb.TEMPLATES["Device:C_Small"] = template("Device:C_Small")
xt = template("Device:C_Small").replace('(lib_id "Device:C_Small")', '(lib_id "Device:Crystal_Small")')
xt = re.sub(r'\(property "Footprint" "[^"]*"', '(property "Footprint" "Crystal:Crystal_HC49-4H_Vertical"', xt)
xt = re.sub(r'\(property "Description" "[^"]*"', '(property "Description" "Two pin crystal, small symbol"', xt)
gb.TEMPLATES["Device:Crystal_Small"] = xt
dev = open(DEVICE_LIB).read()
crystal_sym = block_at(dev, dev.find('(symbol "Crystal_Small"')).replace('(symbol "Crystal_Small"', '(symbol "Device:Crystal_Small"', 1)
c_sym = block_at(SRC, SRC.find('(symbol "Device:C_Small"'))
LIB_SYMBOLS = gb.LIB_SYMBOLS[:-1].rstrip() + "\n\t\t" + c_sym + "\n\t\t" + crystal_sym.replace("\n", "\n\t") + "\n\t)"

def lib_pins(lib):
    """pin number -> (x, y) in library coordinates (y up)"""
    b = block_at(LIB_SYMBOLS, LIB_SYMBOLS.find(f'(symbol "{lib}"'))
    return {num: (float(x), float(y)) for x, y, num in
            re.findall(r'\(pin \w+ \w+\s*\(at ([\d.\-]+) ([\d.\-]+) \d+\).*?\(number "([^"]*)"', b, re.S)}

def kicad_xform(px, py, ang, mirror):
    """library pin offset -> schematic offset, as KiCad (and sch2net.py) place it: y flips, rotate, then mirror"""
    py = -py
    for _ in range(ang // 90):
        px, py = py, -px
    if mirror == "x": py = -py
    return px, py

# ---------------------------------------------------------------- the LTspice schematic
def read_asc(fn):
    wires, flags, syms, texts, cur = [], [], [], [], None
    for l in open(fn, encoding="latin-1").read().splitlines():
        f = l.split()
        if not f: continue
        if f[0] == "WIRE": wires.append(((int(f[1]), int(f[2])), (int(f[3]), int(f[4]))))
        elif f[0] == "FLAG": flags.append(((int(f[1]), int(f[2])), f[3]))
        elif f[0] == "SYMBOL":
            cur = {"kind": f[1].split("\\")[-1].lower(), "at": (int(f[2]), int(f[3])), "rot": f[4], "attr": {}}
            syms.append(cur)
        elif f[0] == "SYMATTR" and cur is not None:
            cur["attr"][f[1]] = l.split(None, 2)[2] if len(f) > 2 else ""
        elif f[0] == "TEXT":
            body = l.split(None, 5)[5] if len(f) > 5 else ""
            if body.startswith(";"):
                texts.append(((int(f[1]), int(f[2])), int(f[4]), body[1:].replace("\\n", "\n")))
    for s in syms:
        s["pins"] = [(s["at"][0] + dx, s["at"][1] + dy) for dx, dy in (xform(px, py, s["rot"]) for px, py in LT_PINS[s["kind"]])]
        s["ref"] = s["attr"]["InstName"]
    return wires, flags, syms, texts

def on_seg(p, a, b, inner=False):
    (x, y), (x1, y1), (x2, y2) = p, a, b
    if x1 == x2 == x: lo, hi = sorted((y1, y2)); v = y
    elif y1 == y2 == y: lo, hi = sorted((x1, x2)); v = x
    else: return False
    return lo < v < hi if inner else lo <= v <= hi

def prune(wires, keep_pts):
    """drop wires with an end that touches nothing (no other wire, pin or flag), until none is left"""
    while True:
        ends = defaultdict(int)
        for a, b in wires: ends[a] += 1; ends[b] += 1
        def live(p, w):
            if p in keep_pts or ends[p] > 1: return True
            return any(on_seg(p, a, b, inner=True) for a, b in wires if (a, b) != w)
        dead = [w for w in wires if not (live(w[0], w) and live(w[1], w))]
        if not dead: return wires
        wires = [w for w in wires if w not in dead]

def place_fields(item, c, kp, kind, ang):
    """Reference and value beside the symbol, horizontal, on the side away from its leads: right of a vertical
    two-pin part, above a horizontal one, and for a transistor on the collector/emitter side, away from the base.
    A field's angle is relative to the symbol's: a symbol turned by 90 or 270 degrees gets fields at 90."""
    fa = 90 if ang in (90, 270) else 0
    xs, ys = [p[0] for p in kp], [p[1] for p in kp]
    if kind in ("npn", "pnp"):
        ce_x, b_x = kp[0][0], kp[1][0]
        if b_x < ce_x: at, just = [(ce_x + 1.27, c[1] - 1.27), (ce_x + 1.27, c[1] + 1.27)], "left"
        else: at, just = [(ce_x - 1.27, c[1] - 1.27), (ce_x - 1.27, c[1] + 1.27)], "right"
    elif max(xs) - min(xs) < 0.01:          # vertical
        at, just = [(c[0] + 1.27, c[1] - 1.27), (c[0] + 1.27, c[1] + 1.27)], "left"
    else:                                   # horizontal
        at, just = [(c[0], c[1] - 5.08), (c[0], c[1] - 2.54)], None
    if just and (ang + fa) % 360 == 180:    # KiCad turns upside-down text over to read it, which swaps the justification
        just = {"left": "right", "right": "left"}[just]
    for (x, y), name in zip(at, ("Reference", "Value")):
        i = item.find(f'(property "{name}"')
        blk = block_at(item, i)
        val = re.match(r'\(property "[^"]*" "([^"]*)"', blk).group(1)
        new = (f'(property "{name}" "{val}"\n\t\t\t(at {x:g} {y:g} {fa})\n\t\t\t(effects\n\t\t\t\t(font\n\t\t\t\t\t(size 1.27 1.27)\n'
               f'\t\t\t\t)' + (f'\n\t\t\t\t(justify {just})' if just else '') + '\n\t\t\t)\n\t\t)')
        item = item[:i] + new + item[i + len(blk):]
    item = item.replace("\t\t(fields_autoplaced yes)\n", "")
    return item

def main():
    outdir = sys.argv[1]
    name = "clock_gen"; d = os.path.join(outdir, name); gb.project_files(d, name)
    wires, flags, syms, texts = read_asc(ASC)
    by_ref = {s["ref"]: s for s in syms}
    c3 = by_ref["C3"]
    syms = [s for s in syms if s["kind"] in KICAD and s["ref"] not in CRYSTAL]
    syms.append({"kind": "crystal", "ref": "Y1", "pins": c3["pins"], "attr": {"Value": "8MHz"}, "at": c3["at"]})
    keep = set(p for s in syms for p in s["pins"]) | set(p for p, _ in flags)
    wires = prune(wires, keep)
    used = set(p for w in wires for p in w) | set(p for s in syms for p in s["pins"])
    flags = [(p, n) for p, n in flags if p in used or any(on_seg(p, a, b) for a, b in wires)]

    xs = [p[0] for w in wires for p in w] + [p[0] for s in syms for p in s["pins"]]
    ys = [p[1] for w in wires for p in w] + [p[1] for s in syms for p in s["pins"]]
    x0, y0 = min(xs), min(ys)
    T = lambda p: (round((p[0] - x0) * S + MARGIN, 3), round((p[1] - y0) * S + MARGIN, 3))
    width = (max(xs) - x0) * S + 2 * MARGIN + 80
    height = max((max(ys) - y0) * S + 2 * MARGIN, 160)

    sh = gb.Sheet(name, "Clock generator: 8 MHz crystal oscillator, Johnson divider to eight 2 MHz phases, "
                        "emitter followers, power-on reset, CPU reset synchronizer", origin=(0, 0))
    segs = [(T(a), T(b)) for a, b in wires]
    cut_pts = set()                     # LTspice pin and flag points: wires are split there, so junctions show
    kicad_pins = []
    # ---- parts
    for s in syms:
        lt = [T(p) for p in s["pins"]]
        cut_pts |= set(lt)
        if s["kind"] == "crystal":
            lib, order = "Device:Crystal_Small", None
        else:
            lib, order = KICAD[s["kind"]]
        pins = lib_pins(lib)
        nums = order or sorted(pins)
        best = None
        for ang in (0, 90, 180, 270):
            for mir in (None, "x"):
                for perm in ([nums] if order else [nums, nums[::-1]]):
                    off = [kicad_xform(*pins[n], ang, mir) for n in perm]
                    mx = sum(l[0] - o[0] for l, o in zip(lt, off)) / len(lt); my = sum(l[1] - o[1] for l, o in zip(lt, off)) / len(lt)
                    # centres on the grid around the mean: short, straight leads (a bent one costs extra)
                    for i in range(-6, 7):
                        for j in range(-6, 7):
                            c = (round((round(mx / G) + i) * G, 3), round((round(my / G) + j) * G, 3))
                            kp = [(round(c[0] + o[0], 3), round(c[1] + o[1], 3)) for o in off]
                            cost = sum(abs(a[0] - b[0]) + abs(a[1] - b[1]) + (20 if a[0] != b[0] and a[1] != b[1] else 0)
                                       for a, b in zip(kp, lt))
                            if best is None or cost < best[0] - 1e-6:
                                best = (cost, ang, mir, perm, c, kp)
        _, ang, mir, perm, c, kp = best
        ref = s["ref"]
        val = s["attr"].get("Value", "")
        if s["kind"] in ("npn", "pnp", "schottky", "diode"):
            val = {"BAT54": "BAT54LT1G"}.get(val, val)
        sh.place(lib, val, c[0], c[1], rot=ang, mirror=mir, ref=ref)
        sh.items[-1] = place_fields(sh.items[-1], c, kp, s["kind"], ang)
        for a, b in zip(kp, lt):            # lead from the KiCad pin to the LTspice pin position
            kicad_pins.append(a)
            if a == b: continue
            if a[0] == b[0] or a[1] == b[1]: segs.append((a, b))
            else: segs += [(a, (b[0], a[1])), ((b[0], a[1]), b)]
    # ---- flags: ground, VCC, net labels
    for p, n in flags:
        q = T(p); cut_pts.add(q)
        if n == "0": sh.gnd(*q)
        elif n.upper() == "VCC": sh.vcc(*q)
        else: sh.label(n, *q, 0)
    # ---- comments
    for p, size, body in texts:
        if body.lstrip().startswith("."): continue          # a commented-out simulation directive
        sh.text(body, *T(p), size=1.27 * max(size, 2) / 2 * 1.5)
    # ---- edge connector, right of the drawing
    cx = round(((max(xs) - x0) * S + MARGIN + 40) / G) * G
    pins = sh.connector(cx, round(height / 2 / G) * G, SIGNALS)
    sh.text("Edge connector: GND on A10/A11, VCC on B10/B11, signals from B12 upward, then A12 upward.\n"
            "sys_clkN: the divider outputs; sys_clkN_ef: the same through an emitter follower, for heavy loads.\n"
            "CLK_RST: the power-on reset (high while it holds the divider).\n"
            "RST_REQ (input, pulled down): a reset request. CPU_RST: the CPU's reset, set at once by RST_REQ or\n"
            "CLK_RST, released only when sys_clk2 rises (the synchronizer).\n"
            "Generated from circuit_sims/bjt/clock_gen.asc by modules_c/flow/gen_clock.py; the crystal's\n"
            "motional model (L1, C2, R51, C3) is Y1.", cx - 20, round(height / 2 / G) * G + 50)

    # no KiCad pin may land on a wire it doesn't belong to (a false connection)
    for p in kicad_pins:
        for a, b in [(T(a), T(b)) for a, b in wires]:
            if on_seg(p, a, b) and p not in (a, b) and p not in cut_pts:
                raise SystemExit(f"KiCad pin at {p} lies on wire {a}-{b}")
    sh.segments += [list(sg) for sg in segs]     # after the connector's own wires
    sh.paper = f"User {round(width, 1)} {round(height + 40, 1)}"
    write(sh, os.path.join(d, f"{name}.kicad_sch"), cut_pts)
    json.dump({"pins": pins, "inputs": INPUTS, "outputs": [x for x in SIGNALS if x not in INPUTS]}, open(os.path.join(d, f"{name}.ports.json"), "w"), indent=1)
    print(f"{name}: {len(syms)} parts, {len(segs)} wire segments")

def write(sh, path, cut_pts):
    """gen_boards.Sheet.write with the extra symbols, a custom page size, and wires also split at cut_pts"""
    orig_lib, gb.LIB_SYMBOLS = gb.LIB_SYMBOLS, LIB_SYMBOLS
    # Sheet.write splits wires only where another wire ends: split them at LTspice pin and flag points too, so a
    # third thing meeting a wire there gets its junction
    pts = sorted(cut_pts)
    extra = []
    def on_inner(p, a, b): return on_seg(p, a, b, inner=True)
    for p in pts:
        for sg in sh.segments:
            if any(on_inner(p, a, b) for a, b in zip(sg, sg[1:])):
                extra.append(p)
                break
    segs = []
    for sg in sh.segments:
        for a, b in zip(sg, sg[1:]):
            cuts = sorted([p for p in extra if on_inner(p, a, b)] + [a, b], key=lambda p: abs(p[0] - a[0]) + abs(p[1] - a[1]))
            segs += [[u, v] for u, v in zip(cuts, cuts[1:])]
    sh.segments = segs
    paper = sh.paper
    sh.paper = "A4"
    try:
        sh.write(path)
    finally:
        gb.LIB_SYMBOLS = orig_lib
    s = open(path).read().replace('(paper "A4")', f'(paper "{paper.split()[0]}" {paper.split()[1]} {paper.split()[2]})', 1)
    open(path, "w").write(s)

if __name__ == "__main__":
    main()
