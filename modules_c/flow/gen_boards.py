#!/usr/bin/python3
"""
Generate the option-C gate and latch boards as flat KiCad schematics, in the aoi_4x4 logic family:
PNP emitter-follower AND inputs (520 ohm), NPN emitter-follower OR (220/220 divider), Schottky-clamped
inverter with a 100 ohm pull-up (~OUT), NPN follower + second clamped inverter (OUT).

usage: gen_boards.py OUTDIR
writes OUTDIR/<board>/<board>.kicad_sch (+ .kicad_pro, lib tables) for aoi32, nand2, latch8, alu_slice, add4, cmp7, mux5x4,
and OUTDIR/<board>/<board>.ports.json (signal names and edge-connector pins) for characterization.
Symbols and instance templates are taken from modules/aoi_4x4. Every run makes new UUIDs.
"""
import re, uuid, sys, os, json, shutil
from collections import defaultdict

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))   # modules_c/flow -> repo
SRC = os.path.join(REPO, "modules/aoi_4x4/aoi_4x4.kicad_sch")
src = open(SRC).read()

def block_at(s, i):
    d = 0
    for k in range(i, len(s)):
        if s[k] == "(": d += 1
        elif s[k] == ")":
            d -= 1
            if d == 0: return s[i:k + 1]
    raise ValueError

KEEP = ("Device:R_Small_US", "Simulation_SPICE:0", "power:VCC", "tcomp:2N3904", "tcomp:2N3906", "tcomp:BAT54LT1G",
        "tcomp:PCIe_4x_edge")
LIBSYM = block_at(src, src.find("(lib_symbols"))
parts = [block_at(LIBSYM, m.start() + 3) for m in re.finditer(r'\n\t\t\(symbol "([^"]+)"', LIBSYM) if m.group(1) in KEEP]
LIB_SYMBOLS = "(lib_symbols\n\t\t" + "\n\t\t".join(parts) + "\n\t)"
TEMPLATES = {}
for lib in KEEP:
    i = src.find(f'(lib_id "{lib}")'); i = src.rfind("\n\t(symbol", 0, i) + 2
    TEMPLATES[lib] = block_at(src, i)
PNP, NPN, D, R = "tcomp:2N3906", "tcomp:2N3904", "tcomp:BAT54LT1G", "Device:R_Small_US"

# edge connector pin offsets (schematic coordinates, symbol at rot 0)
def conn_pin(side, num):
    ys = {1: 38.1, 2: 35.56, 3: 33.02, 4: 30.48, 5: 27.94, 6: 25.4, 7: 22.86, 8: 20.32, 9: 17.78, 10: 15.24, 11: 12.7}
    py = ys[num] if num <= 11 else 7.62 - (num - 12) * 2.54
    return (-5.08 if side == "A" else 7.62), -py


class Sheet:
    def __init__(self, project, title, paper="A2", origin=(10, 25)):
        self.project, self.title, self.paper = project, title, paper
        self.dx, self.dy = origin          # everything is drawn relative to this point of the sheet
        self.root = str(uuid.uuid4())
        self.items, self.segments, self.labels, self.texts = [], [], [], []
        self.extra_junctions = []
        self.refs = defaultdict(int)
        self.pwr = 0

    def ref(self, prefix):
        self.refs[prefix] += 1
        return f"{prefix}{self.refs[prefix]}"

    def place(self, lib, value, x, y, rot=0, mirror=None, ref=None):
        x, y = round(x + self.dx, 3), round(y + self.dy, 3)
        if ref is None:
            ref = self.ref({"tcomp:2N3904": "Q", "tcomp:2N3906": "Q", "tcomp:BAT54LT1G": "D", "Device:R_Small_US": "R",
                            "tcomp:PCIe_4x_edge": "J"}[lib])
        t = TEMPLATES[lib]
        m = re.search(r"\(at ([\d.\-]+) ([\d.\-]+)(?: ([\d.\-]+))?\)", t)
        dx, dy = x - float(m.group(1)), y - float(m.group(2))
        t = t[:m.start()] + f"(at {x:g} {y:g} {rot})" + t[m.end():]
        t = re.sub(r"\n\t\t\(mirror \w\)", "", t)
        if mirror:
            t = t.replace(f"(at {x:g} {y:g} {rot})", f"(at {x:g} {y:g} {rot})\n\t\t(mirror {mirror})", 1)
        head, rest = t.split("(property", 1)
        rest = re.sub(r"\(at ([\d.\-]+) ([\d.\-]+) ([\d.\-]+)\)",
                      lambda mm: f"(at {float(mm.group(1)) + dx:.4g} {float(mm.group(2)) + dy:.4g} {mm.group(3)})", rest)
        t = head + "(property" + rest
        t = re.sub(r'\(uuid "[^"]+"\)', lambda _: f'(uuid "{uuid.uuid4()}")', t)
        t = re.sub(r'\(property "Reference" "[^"]*"', f'(property "Reference" "{ref}"', t)
        t = re.sub(r'\(property "Value" "[^"]*"', f'(property "Value" "{value}"', t)
        t = re.sub(r'\(project "[^"]*"', f'(project "{self.project}"', t)
        t = re.sub(r'\(path "[^"]*"', f'(path "/{self.root}"', t)
        t = re.sub(r'\(reference "[^"]*"\)', f'(reference "{ref}")', t)
        self.items.append(t)
        return ref

    def vcc(self, x, y):
        self.pwr += 1; self.place("power:VCC", "VCC", x, y, ref=f"#PWR{self.pwr:03d}")
    def gnd(self, x, y):
        self.pwr += 1; self.place("Simulation_SPICE:0", "GND", x, y, ref=f"#GND{self.pwr:03d}")
    def wire(self, *pts):
        self.segments.append([(round(x + self.dx, 3), round(y + self.dy, 3)) for x, y in pts])
    def label(self, name, x, y, angle):
        x, y = round(x + self.dx, 3), round(y + self.dy, 3)
        just = {0: "left bottom", 180: "right bottom", 90: "left bottom", 270: "right bottom"}[angle]
        self.labels.append(f'''(label "{name}"
		(at {x:g} {y:g} {angle})
		(effects
			(font
				(size 1.27 1.27)
			)
			(justify {just})
		)
		(uuid "{uuid.uuid4()}")
	)''')
    def text(self, s, x, y, size=1.27):
        x, y = round(x + self.dx, 3), round(y + self.dy, 3)
        s = s.replace('"', '\\"').replace("\n", "\\n")
        self.texts.append(f'''(text "{s}"
		(exclude_from_sim yes)
		(at {x:g} {y:g} 0)
		(effects
			(font
				(size {size} {size})
			)
			(justify left)
		)
		(uuid "{uuid.uuid4()}")
	)''')

    # ------------------------------------------------------------------------------------------
    def gate(self, ox, oy, products, out, outn, title=None, second=True):
        """AOI gate block. products: list of lists of input net names (one PNP each).
        out = OR of the products (second stage), outn = its complement (first stage).
        second=False leaves the second stage (follower + inverter, 2 transistors) off: then out must be None."""
        assert second or out is None
        PITCH, PNP_DX = 27.94, 20.32
        P = len(products); L = max(len(p) for p in products)
        mid = (P - 1) // 2
        yr0 = oy + 7.62
        if yr0 + mid * PITCH + 5.08 - 20.32 < oy:           # room for the output stage above the X node
            yr0 = oy + 20.32 - 5.08 - mid * PITCH
        x0 = ox + 5.08
        xe = x0 + 7.62 + (L - 1) * PNP_DX + 2.54 + 12.7      # product emitter followers
        xX = xe + 7.62                                         # X bus
        if title:
            self.text(title, ox, oy, 1.6)
        for k, ins in enumerate(products):
            yr = yr0 + k * PITCH
            self.place(R, "520", x0, yr - 2.54); self.vcc(x0, yr - 5.08)
            for j, net in enumerate(ins):
                xp = x0 + 7.62 + j * PNP_DX
                self.place(PNP, "2N3906", xp, yr + 10.16, mirror="x")
                self.gnd(xp + 2.54, yr + 15.24)
                self.wire((xp + 2.54, yr + 5.08), (xp + 2.54, yr))
                self.wire((xp - 5.08, yr + 10.16), (xp - 7.62, yr + 10.16))
                self.label(net, xp - 7.62, yr + 10.16, 180)
            pts = [(x0, yr)] + [(x0 + 7.62 + j * PNP_DX + 2.54, yr) for j in range(len(ins))] + [(xe - 5.08, yr)]
            self.wire(*pts)
            self.place(NPN, "2N3904", xe, yr); self.vcc(xe + 2.54, yr - 5.08)
            self.wire((xe + 2.54, yr + 5.08), (xX, yr + 5.08))
        if P > 1:
            self.wire(*[(xX, yr0 + k * PITCH + 5.08) for k in range(P)])
        ax, ay = xX, yr0 + mid * PITCH + 5.08
        o = lambda dx, dy: (ax + dx, ay + dy)
        self.wire(o(0, 0), o(7.62, 0))
        self.place(R, "220", *o(7.62, 2.54)); self.place(R, "220", *o(7.62, 7.62)); self.gnd(*o(7.62, 10.16))
        self.wire(o(7.62, 5.08), o(10.16, 5.08), o(12.7, 5.08))
        self.place(NPN, "2N3904", *o(17.78, 5.08)); self.gnd(*o(20.32, 10.16))
        self.place(D, "BAT54LT1G", *o(13.97, -5.08), rot=180)
        self.wire(o(10.16, 5.08), o(10.16, -5.08))
        self.wire(o(17.78, -5.08), o(20.32, -5.08), o(25.4, -5.08), *([o(27.94, -5.08)] if second else []))
        self.place(R, "100", *o(20.32, -12.7)); self.vcc(*o(20.32, -15.24))
        self.wire(o(20.32, -10.16), o(20.32, -5.08), o(20.32, 0))
        if outn:
            self.wire(o(25.4, -5.08), o(25.4, -20.32)); self.label(outn, *o(25.4, -20.32), 90)
        if not second:
            return
        self.place(NPN, "2N3904", *o(33.02, -5.08)); self.vcc(*o(35.56, -10.16))
        self.place(R, "220", *o(35.56, 2.54)); self.place(R, "220", *o(35.56, 7.62)); self.gnd(*o(35.56, 10.16))
        self.wire(o(35.56, 5.08), o(38.1, 5.08), o(40.64, 5.08))
        self.place(NPN, "2N3904", *o(45.72, 5.08)); self.gnd(*o(48.26, 10.16))
        self.place(D, "BAT54LT1G", *o(41.91, -5.08), rot=180)
        self.wire(o(38.1, 5.08), o(38.1, -5.08))
        self.wire(o(45.72, -5.08), o(48.26, -5.08))
        self.place(R, "100", *o(48.26, -12.7)); self.vcc(*o(48.26, -15.24))
        self.wire(o(48.26, -10.16), o(48.26, -7.62), o(48.26, -5.08), o(48.26, 0))
        if out:
            self.wire(o(48.26, -7.62), o(53.34, -7.62)); self.label(out, *o(53.34, -7.62), 0)

    def connector(self, x, y, signals):
        """Edge connector: GND on A10/A11, VCC on B10/B11, signals on B12..B32 then A12..A32."""
        self.place("tcomp:PCIe_4x_edge", "PCIe_4x_edge", x, y, ref="J1")
        slots = [("B", n) for n in range(12, 33)] + [("A", n) for n in range(12, 33)]
        assert len(signals) <= len(slots), "too many signals for the edge connector"
        pinmap = {}
        for (side, n), sig in zip(slots, signals):
            px, py = conn_pin(side, n)
            px, py = x + px, y + py
            if side == "A":
                self.wire((px, py), (px - 5.08, py)); self.label(sig, px - 5.08, py, 180)
            else:
                self.wire((px, py), (px + 5.08, py)); self.label(sig, px + 5.08, py, 0)
            pinmap[sig] = f"{side}{n}"
        for n in (10, 11):
            px, py = conn_pin("A", n); self.wire((x + px, y + py), (x + px - 5.08, y + py)); self.gnd(x + px - 5.08, y + py)
            px, py = conn_pin("B", n); self.wire((x + px, y + py), (x + px + 5.08, y + py)); self.vcc(x + px + 5.08, y + py)
        pinmap.update({"GND": "A10,A11", "VCC": "B10,B11"})
        return pinmap

    # ------------------------------------------------------------------------------------------
    def write(self, path):
        points = set(p for seg in self.segments for p in seg)
        def on(p, a, b):
            (x, y), (x1, y1), (x2, y2) = p, a, b
            if abs(x1 - x2) < 1e-6 and abs(x - x1) < 1e-6: return min(y1, y2) < y < max(y1, y2)
            if abs(y1 - y2) < 1e-6 and abs(y - y1) < 1e-6: return min(x1, x2) < x < max(x1, x2)
            return False
        edges = []
        for seg in self.segments:
            for a, b in zip(seg, seg[1:]):
                cuts = sorted([p for p in points if on(p, a, b)] + [a, b], key=lambda p: abs(p[0] - a[0]) + abs(p[1] - a[1]))
                edges += list(zip(cuts, cuts[1:]))
        deg = defaultdict(int)
        for a, b in edges: deg[a] += 1; deg[b] += 1
        junctions = sorted(set([p for p, n in deg.items() if n >= 3] + self.extra_junctions))
        wire_s = lambda a, b: f'''(wire
		(pts
			(xy {a[0]:g} {a[1]:g}) (xy {b[0]:g} {b[1]:g})
		)
		(stroke
			(width 0)
			(type default)
		)
		(uuid "{uuid.uuid4()}")
	)'''
        junc_s = lambda p: f'''(junction
		(at {p[0]:g} {p[1]:g})
		(diameter 0)
		(color 0 0 0 0)
		(uuid "{uuid.uuid4()}")
	)'''
        body = [LIB_SYMBOLS] + [junc_s(p) for p in junctions] + [wire_s(a, b) for a, b in edges] + self.texts + self.labels + self.items
        out = f'''(kicad_sch
	(version 20250114)
	(generator "eeschema")
	(generator_version "9.0")
	(uuid "{self.root}")
	(paper "{self.paper}")
	(title_block
		(title "{self.title}")
	)
	''' + "\n\t".join(body) + '''
	(sheet_instances
		(path "/"
			(page "1")
		)
	)
	(embedded_fonts no)
)
'''
        open(path, "w").write(out)


def project_files(d, name):
    os.makedirs(d, exist_ok=True)
    pro = os.path.join(REPO, "modules/aoi_2x2/aoi_2x2.kicad_pro")
    open(os.path.join(d, f"{name}.kicad_pro"), "w").write(open(pro).read().replace('"aoi_2x2.kicad_pro"', f'"{name}.kicad_pro"'))
    for f in ("sym-lib-table", "fp-lib-table"):
        shutil.copy(os.path.join(REPO, f"modules/aoi_4x4/{f}"), d)


def aoi32(outdir):
    name = "aoi32"; d = os.path.join(outdir, name); project_files(d, name)
    s = Sheet(name, "AOI 3x2 board: five AOI 3x2 gates, both output polarities")
    signals, ports = [], {}
    pos = [(80, 25), (205, 25), (330, 25), (80, 135), (205, 135)]
    for g, (x, y) in enumerate(pos, 1):
        ins = [[f"G{g}_A1", f"G{g}_A2"], [f"G{g}_B1", f"G{g}_B2"], [f"G{g}_C1", f"G{g}_C2"]]
        s.gate(x, y, ins, f"G{g}_Y", f"G{g}_YN", title=f"Gate {g}:  G{g}_Y = A1*A2 + B1*B2 + C1*C2,  G{g}_YN = NOT G{g}_Y")
        signals += [n for p in ins for n in p] + [f"G{g}_Y", f"G{g}_YN"]
        ports[f"G{g}"] = {"inputs": [n for p in ins for n in p], "Y": f"G{g}_Y", "YN": f"G{g}_YN"}
    pins = s.connector(30, 150, signals)
    s.text("Edge connector: GND on A10/A11, VCC on B10/B11, signals from B12 upward, then A12 upward.\n"
           "Unused gate inputs: tie a product's inputs high to use it, or one input low to disable it.", 330, 250)
    s.write(os.path.join(d, f"{name}.kicad_sch"))
    json.dump({"gates": ports, "pins": pins}, open(os.path.join(d, f"{name}.ports.json"), "w"), indent=1)


def nand2(outdir):
    name = "nand2"; d = os.path.join(outdir, name); project_files(d, name)
    s = Sheet(name, "2-input gate board: ten AND2/NAND2 gates, both output polarities")
    signals, ports = [], {}
    pos = [(80 + 125 * c, 20 + 48 * r) for r in range(4) for c in range(3)][:10]
    for g, (x, y) in enumerate(pos, 1):
        ins = [[f"G{g}_A", f"G{g}_B"]]
        s.gate(x, y, ins, f"G{g}_Y", f"G{g}_YN", title=f"Gate {g}:  G{g}_Y = A*B,  G{g}_YN = NOT G{g}_Y")
        signals += ins[0] + [f"G{g}_Y", f"G{g}_YN"]
        ports[f"G{g}"] = {"inputs": ins[0], "Y": f"G{g}_Y", "YN": f"G{g}_YN"}
    pins = s.connector(30, 150, signals)
    s.text("Edge connector: GND on A10/A11, VCC on B10/B11, signals from B12 upward, then A12 upward.\n"
           "With both outputs and inverted inputs (from the drivers' other outputs) each gate is any of\n"
           "AND, NAND, OR, NOR of two signals.", 330, 215)
    s.write(os.path.join(d, f"{name}.kicad_sch"))
    json.dump({"gates": ports, "pins": pins}, open(os.path.join(d, f"{name}.ports.json"), "w"), indent=1)


def latch8(outdir):
    name = "latch8"; d = os.path.join(outdir, name); project_files(d, name)
    s = Sheet(name, "8-bit latch board: transparent while EN is high, S sets all bits", paper="A1")
    signals, ports = [], {}
    pos = [(80 + 125 * c, 20 + 140 * r) for r in range(2) for c in range(4)]
    for b, (x, y) in enumerate(pos):
        # Q = D*EN + Q*EN_N + D*Q + S   (hazard-free: the consensus term D*Q holds the value while EN changes)
        ins = [[f"D{b}", "EN"], [f"Q{b}", "EN_N"], [f"D{b}", f"Q{b}"], ["S_R"]]
        s.gate(x, y, ins, f"Q{b}", f"QN{b}", title=f"Bit {b}:  Q{b} = D{b}*EN + Q{b}*/EN + D{b}*Q{b} + S")
        ports[f"B{b}"] = {"D": f"D{b}", "Q": f"Q{b}", "QN": f"QN{b}"}
    # enable inverter: a one-input gate; its first-stage output is EN_N (its second-stage output is unused)
    s.gate(80, 300, [["EN"]], "EN_BUF", "EN_N", title="Enable inverter: EN_N = NOT EN (EN_BUF unused)")
    # S reaches the eight set PNPs through a series resistor: driven through the backplane's inductance, the PNP
    # emitter followers oscillate after the reset is released (see the modules_c README, Distributing the reset)
    s.place(R, "47", 210, 345)
    s.wire((210, 342.46), (210, 337.38)); s.label("S", 210, 337.38, 90)
    s.wire((210, 347.54), (210, 352.62)); s.label("S_R", 210, 352.62, 270)
    s.text("R: 47 ohm in series with S, against oscillation of the set followers on the backplane's reset line.", 220, 345)
    signals = [f"D{b}" for b in range(8)] + [f"Q{b}" for b in range(8)] + [f"QN{b}" for b in range(8)] + ["EN", "S"]
    pins = s.connector(30, 150, signals)
    s.text("Latch: Q follows D while EN = 1 and holds when EN = 0. S = 1 forces Q = 1 (all bits).\n"
           "For a bit that resets to 0, connect the complement of the data to D and use QN as the output:\n"
           "S then clears it. Every driver in this family has both output polarities, so this is free.\n"
           "Edge connector: GND on A10/A11, VCC on B10/B11, signals from B12 upward, then A12 upward.", 205, 300)
    s.write(os.path.join(d, f"{name}.kicad_sch"))
    json.dump({"bits": ports, "pins": pins, "enable": "EN", "set": "S"}, open(os.path.join(d, f"{name}.ports.json"), "w"), indent=1)


SLICE_PINS = {
    "e": (["a_in", "b_in", "c_in", "inv_a_in", "inv_a_in_n", "inv_b_in", "inv_b_in_n", "nand_en", "nor_en_n", "and1_en",
           "rol_en", "ror_en", "a_prev_n", "a_next_n", "cout_0_n", "cout_1"],
          ["a_n_out", "o_out", "o_out_n", "c_out_n", "c_out"]),
    "o": (["a_in", "b_in", "c_in", "c_in_n", "inv_a_in", "inv_a_in_n", "inv_b_in", "inv_b_in_n", "nand_en", "nor_en_n",
           "and1_en", "rol_en", "ror_en", "a_prev_n", "a_next_n", "cout_0", "cout_1_n"],
          ["a_n_out", "o_out", "o_out_n", "c_out", "c_out_n"]),
}

def alu_slice(outdir, variant):
    """The RTL Board_AluBitSlice, one gate per term (see synth/build/Cpu.sv), in two carry polarities.

    The carry ripples through the fast first stage of each slice's carry gate, so its polarity alternates:
      e (even bits): carry in true (c_in); fast carry out inverted (c_out_n), slow true copy (c_out).
      o (odd bits):  carry in inverted (c_in_n) on the carry gate, the previous slice's slow true carry (c_in)
                     on the sum logic; complemented carry controls (cout_0 = NOT cout_0_n, cout_1_n = NOT cout_1);
                     fast carry out true (c_out), slow inverted copy (c_out_n).
    Both bring out o_out_n (the sum gate's second stage)."""
    name = f"alu_slice_{variant}"; d = os.path.join(outdir, name); project_files(d, name)
    title = {"e": "ALU bit slice, even bits: carry in true, fast carry out inverted",
             "o": "ALU bit slice, odd bits: carry in inverted, fast carry out true"}[variant]
    s = Sheet(name, title, paper="A1")
    G = [  # (x, y, products, Y, YN, title)
        (60, 20, [["a_in"]], None, "a_n_out", "a_n_out = NOT a_in"),
        (60, 75, [["b_in"]], None, "b_n", "b_n = NOT b_in"),
        (60, 130, [["inv_a_in", "a_n_out"], ["inv_a_in_n", "a_in"]], "a", "a_n", "a = a_in XOR inv_a_in, a_n = NOT a"),
        (60, 215, [["inv_b_in", "b_n"], ["inv_b_in_n", "b_in"]], "b", "b_n2", "b = b_in XOR inv_b_in, b_n2 = NOT b"),
        (210, 20, [["a", "b", "c_in", "nand_en"]], None, "onand", "onand = NOT (a b c_in nand_en)"),
        (210, 75, [["a"], ["b"], ["c_in"], ["nor_en_n"]], None, "onor", "onor = NOT (a + b + c_in + nor_en_n)"),
        (390, 20, [["onor"], ["a", "b", "onand", "and1_en"], ["a", "c_in", "onand"], ["b", "c_in", "onand"],
                   ["rol_en", "a_prev_n"], ["ror_en", "a_next_n"]], "o_out_n", "o_out",
         "o_out = NOT (onor + a b onand and1_en + a c_in onand + b c_in onand + rol_en a_prev_n + ror_en a_next_n)"),
    ]
    if variant == "e":
        G.append((570, 20, [["a", "b", "cout_0_n"], ["a", "c_in", "cout_0_n"], ["b", "c_in", "cout_0_n"], ["cout_1"]],
                  "c_out", "c_out_n", "c_out = cout_0_n (a b + a c_in + b c_in) + cout_1;  c_out_n (fast) = NOT c_out"))
    else:
        G.append((570, 20, [["cout_1_n", "cout_0"], ["cout_1_n", "a_n", "b_n2"], ["cout_1_n", "a_n", "c_in_n"],
                            ["cout_1_n", "b_n2", "c_in_n"]],
                  "c_out_n", "c_out", "c_out (fast) = NOT (cout_1_n (cout_0 + a_n b_n2 + a_n c_in_n + b_n2 c_in_n))"
                  " = cout_0_n maj(a, b, c) + cout_1"))
    for x, y, prods, yo, yno, ttl in G:
        s.gate(x, y, prods, yo, yno, title=ttl)
    ins, outs = SLICE_PINS[variant]
    pins = s.connector(25, 260, ins + outs)
    s.text("Built from the RTL module Board_AluBitSlice (synth/build/Cpu.sv), one gate per term.\n"
           "Even and odd bits alternate so the carry always leaves through the fast (first-stage) output of the carry gate.\n"
           + ("Odd variant: c_in_n = fast inverted carry from the even bit below, c_in = its slow true carry (sum logic only).\n"
              if variant == "o" else "Even variant: c_in = fast true carry from the odd bit below (or the ALU carry in).\n")
           + "Edge connector: GND on A10/A11, VCC on B10/B11, signals from B12 upward.", 210, 230)
    s.write(os.path.join(d, f"{name}.kicad_sch"))
    json.dump({"pins": pins, "inputs": ins, "outputs": outs}, open(os.path.join(d, f"{name}.ports.json"), "w"), indent=1)


ADD4_PINS = ([f"a{i}" for i in range(4)] + [f"an{i}" for i in range(4)] + [f"b{i}" for i in range(4)] + ["en", "ci", "ci_n"],
             [f"s{i}" for i in range(4)] + [f"sn{i}" for i in range(4)] + ["co", "co_n"])

def add4(outdir):
    """4-bit adder s = a + (b AND en) + ci for the MMU offset (physical page = logical page + offset).

    Per bit: og = b en (both polarities), p = a XOR og (both), a carry gate and a sum gate. The carry alternates
    polarity like the ALU slices so it always leaves through a fast first stage: even bits take the true carry and
    give ~(a og + p c), odd bits take the inverted one and give ~(~a ~og + p ~c) = the true carry. Each carry gate
    also has its second stage, the other polarity, for the next bit's sum: sn = ~(p ~c + ~p c) = NOT s from the
    fast first stage, s from the second.
    a and an (= NOT a) come from the ALU slice's two outputs; ci, ci_n: carry in and its complement;
    co: fast carry out, co_n its slow complement."""
    name = "add4"; d = os.path.join(outdir, name); project_files(d, name)
    s = Sheet(name, "4-bit adder for the MMU offset: s = a + (b AND en) + ci, carry alternating polarity", paper="A1")
    c = {0: "ci"}; cn = {0: "ci_n"}
    for i in range(4):
        x = 80 + 140 * i
        s.gate(x, 20, [[f"b{i}", "en"]], f"og{i}", f"ogn{i}", title=f"og{i} = b{i} en,  ogn{i} = NOT og{i}")
        s.gate(x, 100, [[f"a{i}", f"ogn{i}"], [f"an{i}", f"og{i}"]], f"p{i}", f"pn{i}",
               title=f"p{i} = a{i} XOR og{i},  pn{i} = NOT p{i}")
        last = i == 3
        if i % 2 == 0:                  # true carry in, fast inverted carry out
            fast, slow = f"cn{i + 1}", f"c{i + 1}"
            s.gate(x, 190, [[f"a{i}", f"og{i}"], [f"p{i}", c[i]]], slow, fast,
                   title=f"{fast} (fast) = NOT (a{i} og{i} + p{i} {c[i]}),  {slow} = NOT {fast}")
        else:                           # inverted carry in, fast true carry out
            fast, slow = ("co", "co_n") if last else (f"c{i + 1}", f"cn{i + 1}")
            s.gate(x, 190, [[f"an{i}", f"ogn{i}"], [f"p{i}", cn[i]]], slow, fast,
                   title=f"{fast} (fast) = NOT (an{i} ogn{i} + p{i} {cn[i]}),  {slow} = NOT {fast}")
        if i % 2 == 0: cn[i + 1], c[i + 1] = fast, slow
        else: c[i + 1], cn[i + 1] = fast, slow
        s.gate(x, 280, [[f"p{i}", cn[i]], [f"pn{i}", c[i]]], f"s{i}", f"sn{i}",
               title=f"sn{i} (fast) = NOT (p{i} {cn[i]} + pn{i} {c[i]}) = NOT (p{i} XOR {c[i]}),  s{i} = NOT sn{i}")
    ins, outs = ADD4_PINS
    pins = s.connector(25, 300, ins + outs)
    s.text("MMU offset adder, 4 bits (two boards for bits 9-15; the second board's bit 3 is unused).\n"
           "a, an: logical address bits from the ALU slice (o_out, o_out_n); b: offset, en: MMU enable;\n"
           "ci/ci_n: carry in (true, complement), co (fast)/co_n: carry out; sn (fast) and s: sum, both polarities.\n"
           "Bits 0 and 2 take the true carry, "
           "bits 1 and 3 the inverted one, so the carry always passes one fast first stage per bit.\n"
           "Edge connector: GND on A10/A11, VCC on B10/B11, signals from B12 upward.", 220, 370)
    s.write(os.path.join(d, f"{name}.kicad_sch"))
    json.dump({"pins": pins, "inputs": ins, "outputs": outs}, open(os.path.join(d, f"{name}.ports.json"), "w"), indent=1)


CMP7_PINS = ([f"a{i}" if i % 2 == 0 else f"an{i}" for i in range(7)] + [f"ln{i}" if i % 2 == 0 else f"l{i}" for i in range(7)],
             ["over", "over_n"])

def cmp7(outdir):
    """7-bit compare for the MMU limit: over = carry out of a + NOT l (= a > l), a ripple of majority gates.

    Bit 0: ~(a0 ln0). Even bits: ~maj(a, ln, cc) from the true carry; odd bits: ~maj(an, l, ccn) from the
    inverted one, which is the true carry (the majority is self-dual). So the inputs alternate polarity too:
    a/ln on even bits, an/l on odd bits (the other outputs of their drivers). Only the last gate has its second
    stage: over_n (fast) and over."""
    name = "cmp7"; d = os.path.join(outdir, name); project_files(d, name)
    s = Sheet(name, "7-bit limit compare for the MMU: over = a > l, carry chain alternating polarity", paper="A1")
    pos = [(80 + 140 * (i % 4), 30 + 130 * (i // 4)) for i in range(7)]
    for i, (x, y) in enumerate(pos):
        if i == 0:
            s.gate(x, y, [["a0", "ln0"]], None, "ccn1", second=False, title="ccn1 = NOT (a0 ln0)")
        elif i % 2:
            s.gate(x, y, [[f"an{i}", f"l{i}"], [f"an{i}", f"ccn{i}"], [f"l{i}", f"ccn{i}"]], None, f"cc{i + 1}",
                   second=False, title=f"cc{i + 1} = NOT maj(an{i}, l{i}, ccn{i}) = maj(a{i}, ln{i}, cc{i})")
        else:
            last = i == 6
            o = "over_n" if last else f"ccn{i + 1}"
            s.gate(x, y, [[f"a{i}", f"ln{i}"], [f"a{i}", f"cc{i}"], [f"ln{i}", f"cc{i}"]], "over" if last else None, o,
                   second=last, title=f"{o} = NOT maj(a{i}, ln{i}, cc{i})" + (",  over = NOT over_n" if last else ""))
    ins, outs = CMP7_PINS
    pins = s.connector(25, 300, ins + outs)
    s.text("MMU limit compare: over = 1 when the logical page a (address bits 15:9) is above the limit l.\n"
           "Inputs alternate polarity with the carry: a0 ln0, an1 l1, a2 ln2, ... (ln = NOT l, an = NOT a).\n"
           "Edge connector: GND on A10/A11, VCC on B10/B11, signals from B12 upward.", 220, 330)
    s.write(os.path.join(d, f"{name}.kicad_sch"))
    json.dump({"pins": pins, "inputs": ins, "outputs": outs}, open(os.path.join(d, f"{name}.ports.json"), "w"), indent=1)


MUX5X4_PINS = ([f"s{k}" for k in range(5)] + [f"d{k}_{b}" for b in range(4) for k in range(5)],
               [f"y{b}" for b in range(4)] + [f"yn{b}" for b in range(4)])

def mux5x4(outdir):
    """4 bits of a one-hot 5-way mux: y_b = d0_b s0 + d1_b s1 + d2_b s2 + d3_b s3 + d4_b s4, yn_b = NOT y_b.
    One 5x2 gate per bit (18 transistors); the five selects are shared by the four bits."""
    name = "mux5x4"; d = os.path.join(outdir, name); project_files(d, name)
    s = Sheet(name, "Mux board: four one-hot 5-way muxes with shared selects, both output polarities", paper="A1")
    pos = [(80 + 150 * c, 20 + 190 * r) for r in range(2) for c in range(2)]
    for b, (x, y) in enumerate(pos):
        ins = [[f"d{k}_{b}", f"s{k}"] for k in range(5)]
        s.gate(x, y, ins, f"y{b}", f"yn{b}", title=f"Bit {b}:  y{b} = d0_{b}*s0 + d1_{b}*s1 + d2_{b}*s2 + d3_{b}*s3 + d4_{b}*s4")
    ins, outs = MUX5X4_PINS
    pins = s.connector(30, 150, ins + outs)
    s.text("One-hot mux: at most one select high; with none high, y = 0. A select drives one input of each of the\n"
           "four bits. Edge connector: GND on A10/A11, VCC on B10/B11, signals from B12 upward, then A12 upward.", 380, 400)
    s.write(os.path.join(d, f"{name}.kicad_sch"))
    json.dump({"pins": pins, "inputs": ins, "outputs": outs}, open(os.path.join(d, f"{name}.ports.json"), "w"), indent=1)


BOARDS = {"aoi32": aoi32, "nand2": nand2, "latch8": latch8,
          "alu_slice_e": lambda o: alu_slice(o, "e"), "alu_slice_o": lambda o: alu_slice(o, "o"),
          "add4": add4, "cmp7": cmp7, "mux5x4": mux5x4}

if __name__ == "__main__":
    out = sys.argv[1]
    for b in (sys.argv[2:] or BOARDS):      # gen_boards.py OUTDIR [board ...]
        BOARDS[b](out)
    print("done")
