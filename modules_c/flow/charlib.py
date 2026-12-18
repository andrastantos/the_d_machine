#!/usr/bin/python3
"""
Characterize the option-C boards with ngspice: timing arcs (delay, output slew) over input slew x load,
input pin capacitances, latch setup/hold. Writes <outdir>/char.json.

usage: charlib.py BOARDDIR [only-board ...]      (CHAR_TEMP=C sets the temperature, default 25)
  BOARDDIR/<board>/<board>.net.txt (sch2net.py) and .ports.json for aoi32, nand2, latch8, alu_slice, dec38,
  add4, cmp7, mux5x4.
  Pin capacitances: "caps" is the charge a full 0 <-> VCC input swing draws (what loads a driver),
  "caps_ss" the small-signal value at 1 MHz (much larger on a conducting PNP; not used).
"""
import os, sys, json, re, math, random, itertools, subprocess
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from boardsim import spice_body, MODELS, WORK, TEMP
from rtl_slice import SLICE_MODEL, SLICE_PAIRS

VCC = 3.3
VTH, VLO, VHI = 0.5 * VCC, 0.2 * VCC, 0.8 * VCC
SLEWS = [5, 15, 40, 100]          # ns, 20-80 %
LOADS = [3, 10, 30, 100, 300]     # pF
LATCH_LOADS = LOADS + [700]       # latch outputs drive whole control buses (up to ~650 pF)
QN_BUCKETS = [30, 100, 300]       # pF on QN while Q's arcs are measured (Q is driven from QN inside the latch)
Q_NOMINAL = 100                   # pF on Q while QN's arcs are measured (Q's load hardly affects QN)
T1, T2, TEND = 100.0, 700.0, 1300.0
WIRE_PF = 3.0                     # board trace + edge connector + backplane share, added to every input pin

def sim(body, static, drives, outs, loads, slew=None, tend=TEND, name="ch", extra=(), temp=TEMP):
    """drives: node -> list of (t_ns, v) PWL points (or a single edge description via pulse())"""
    lines = ["* char", f'.include "{MODELS}"', f".temp {temp}"] + body + [f"Vcc vcc 0 {VCC}"]
    for n, v in static.items(): lines.append(f"Vs_{n} {n} 0 {VCC * v}")
    for n, pts in drives.items():
        lines.append(f"Vd_{n} {n} 0 PWL(" + " ".join(f"{t:.4f}n {v:.4f}" for t, v in pts) + ")")
    for n, c in loads.items(): lines.append(f"Cl_{n} {n} 0 {c}p")
    lines += list(extra)
    vec = list(drives) + list(outs)
    dat = os.path.join(WORK, f"{name}.dat")
    lines += [".control", f"tran 0.1n {tend}n 0 0.25n", "wrdata " + dat + " " + " ".join(f"v({n})" for n in vec), "quit", ".endc", ".end"]
    cir = os.path.join(WORK, f"{name}.cir")
    open(cir, "w").write("\n".join(lines) + "\n")
    r = subprocess.run(["ngspice", "-b", cir], capture_output=True, text=True)
    rows = []
    for l in open(dat):
        f = l.split()
        if not f: continue
        rows.append([float(f[0])] + [float(f[2 * i + 1]) for i in range(len(vec))])
    t = [r_[0] * 1e9 for r_ in rows]
    return t, {n: [r_[i + 1] for r_ in rows] for i, n in enumerate(vec)}

def crossings(t, v, level):
    out = []
    for i in range(1, len(v)):
        a, b = v[i - 1] - level, v[i] - level
        if a < 0 <= b or a >= 0 > b:
            tc = t[i - 1] + (t[i] - t[i - 1]) * (-a) / (b - a) if b != a else t[i]
            out.append((tc, "r" if b > a else "f"))
    return out

def edge(t, v, t0, t1):
    """The output transition between t0 and t1: (t50, direction, slew20-80) or None."""
    c = [x for x in crossings(t, v, VTH) if t0 <= x[0] < t1]
    if not c: return None
    tm, d = c[-1]
    lo = [x[0] for x in crossings(t, v, VLO) if t0 <= x[0] < t1 and x[1] == d]
    hi = [x[0] for x in crossings(t, v, VHI) if t0 <= x[0] < t1 and x[1] == d]
    sl = None
    if lo and hi:
        sl = (hi[-1] - lo[-1]) if d == "r" else (lo[-1] - hi[-1])
    else:   # output never reaches one of the levels (e.g. a weak low): extrapolate from 50 % and the other
        if d == "r" and hi: sl = (hi[-1] - tm) * 2
        if d == "f" and lo: sl = (lo[-1] - tm) * 2
        if d == "r" and lo: sl = (tm - lo[-1]) * 2
        if d == "f" and hi: sl = (tm - hi[-1]) * 2
    return tm, d, sl

def ramp(t0, slew, up):
    full = slew / 0.6
    a, b = (0, VCC) if up else (VCC, 0)
    return [(t0 - full / 2, a), (t0 + full / 2, b)]

def pulse_pts(slew, start_high=False):
    a = 0 if not start_high else VCC
    p = [(0, a)] + ramp(T1, slew, not start_high) + ramp(T2, slew, start_high)
    return p

def measure_arc(body, static, pin, outs, loadset, slew, name, start_high=False, extra=()):
    """Toggle pin (up at T1, down at T2). Returns {out: [(in_edge, out_edge, delay, out_slew), ...]}"""
    t, w = sim(body, static, {pin: pulse_pts(slew, start_high)}, outs, loadset, name=name, extra=extra)
    tin = [x for x in crossings(t, w[pin], VTH)]
    res = {}
    for o in outs:
        r = []
        for k, (ti, di) in enumerate(tin):
            e = edge(t, w[o], ti - 5, (tin[k + 1][0] if k + 1 < len(tin) else TEND) - 1)
            if e: r.append((di, e[1], e[0] - ti, e[2]))
        res[o] = r
    return res

def table_arc(body, static, pin, out, other_outs=(), name="ch", start_high=False, slews=SLEWS, loads=LOADS, extra=()):
    """NLDM tables for one arc. Returns dict with sense and rise/fall delay/transition tables [slew][load]."""
    tab = {"cell_rise": [], "cell_fall": [], "rise_transition": [], "fall_transition": []}
    senses = set()
    for s in slews:
        rows = {k: [] for k in tab}
        for c in loads:
            ld = {out: c}
            for o in other_outs: ld[o] = 10
            r = measure_arc(body, static, pin, [out], ld, s, name, start_high, extra)[out]
            got = {}
            for di, do, dl, sl in r:
                senses.add("positive_unate" if di == do else "negative_unate")
                got[do] = (dl, sl)
            for do, kd, kt in (("r", "cell_rise", "rise_transition"), ("f", "cell_fall", "fall_transition")):
                dl, sl = got.get(do, (float("nan"), float("nan")))
                rows[kd].append(round(dl, 3)); rows[kt].append(round(sl, 3) if sl is not None else float("nan"))
        for k in tab: tab[k].append(rows[k])
    return {"related": pin, "sense": senses.pop() if len(senses) == 1 else "non_unate", "slews": slews, "loads": loads, **tab}

def input_cap(body, static, pin, name="cap"):
    """Small-signal input capacitance (pF) at 1 MHz with the pin held low and high; returns the max."""
    cs = []
    for lvl in (0, 1):
        st = {k: v for k, v in static.items() if k != pin}
        lines = ["* cap", f'.include "{MODELS}"'] + body + [f"Vcc vcc 0 {VCC}"]
        lines += [f"Vs_{n} {n} 0 {VCC * v}" for n, v in st.items()]
        lines += [f"Vin {pin} 0 DC {VCC * lvl} AC 1", ".control", "ac lin 1 1meg 1meg", "print imag(i(Vin))", "quit", ".endc", ".end"]
        cir = os.path.join(WORK, f"{name}.cir"); open(cir, "w").write("\n".join(lines) + "\n")
        out = subprocess.run(["ngspice", "-b", cir], capture_output=True, text=True).stdout
        m = re.search(r"imag\(i\(vin\)\)\s*=\s*([-\d.e+]+)", out, re.I)
        cs.append(abs(float(m.group(1))) / (2 * math.pi * 1e6) * 1e12)
    return round(max(cs), 3), [round(c, 3) for c in cs]

# ---------------------------------------------------------------------------------------------
def char_gate(bdir, board, ins_static, drive, y, yn, inputs):
    body = spice_body(os.path.join(bdir, board, f"{board}.net.txt"))
    ports = json.load(open(os.path.join(bdir, board, f"{board}.ports.json")))
    allin = [n.lower() for g in ports["gates"].values() for n in g["inputs"]]
    static = {n: 0 for n in allin}; static.update(ins_static); static.pop(drive, None)
    print(f"{board}: Y arc", flush=True)
    ay = table_arc(body, static, drive, y, [yn], name=board)
    print(f"{board}: YN arc", flush=True)
    ayn = table_arc(body, static, drive, yn, [y], name=board)
    caps = {p: input_cap(body, {**static, drive: 0}, p, name=board + "_cap") for p in inputs}
    return {"Y": ay, "YN": ayn, "caps": caps}

def char_mux(bdir):
    """Mux board (mux5x4): bit 0's arcs from a data input and from a select, to both outputs; the other bits and
    legs are the same gate. Pin capacitances: large-signal, a select loading one input of each of the four bits."""
    body = spice_body(os.path.join(bdir, "mux5x4", "mux5x4.net.txt"))
    ports = json.load(open(os.path.join(bdir, "mux5x4", "mux5x4.ports.json")))
    zero = {n: 0 for n in ports["inputs"]}
    arcs = {}
    for pin, st in (("d0_0", {"s0": 1}), ("s0", {"d0_0": 1})):
        static = {**zero, **st}; static.pop(pin)
        for out, other in (("y0", "yn0"), ("yn0", "y0")):
            print(f"mux5x4: {pin} -> {out}", flush=True)
            arcs[f"{pin}>{out}"] = table_arc(body, static, pin, out, [other], name="mux")
    caps = {"d": max(input_cap_ls(body, {**zero, "s0": v}, "d0_0") for v in (0, 1)),
            "s": max(input_cap_ls(body, {**zero, **{f"d0_{b}": v for b in range(4)}}, "s0") for v in (0, 1))}
    return {"arcs": arcs, "caps": caps}

def char_dec(bdir):
    body = spice_body(os.path.join(bdir, "dec38", "dec38.net.txt"))
    base = {"a": 0, "b": 0, "c": 0, "en2": 1, "en3": 1, "n_en0": 0, "n_en1": 0}
    arcs = {}
    for pin, pos_out in (("a", "o6"), ("b", "o5"), ("c", "o3")):
        st = dict(base); st.pop(pin)
        print(f"dec38: {pin}", flush=True)
        arcs[pin + ">pos"] = table_arc(body, st, pin, pos_out, ["o7"], name="dec")
        arcs[pin + ">neg"] = table_arc(body, st, pin, "o7", [pos_out], name="dec")
    for pin in ("en2", "n_en0"):
        st = dict(base); st.pop(pin)
        print(f"dec38: {pin}", flush=True)
        arcs[pin] = table_arc(body, st, pin, "o7", name="dec", start_high=(pin == "en2"))
    caps = {p: input_cap(body, base, p, name="dec_cap") for p in base}
    return {"arcs": arcs, "caps": caps}

def char_latch(bdir):
    body = spice_body(os.path.join(bdir, "latch8", "latch8.net.txt"))
    others = {f"d{b}": 0 for b in range(1, 8)}
    res = {}
    # EN -> Q: D held high, Q starts low (S=0). First EN pulse loads the 1, second... we need Q low first:
    # sequence: EN high with D=0 until 50 ns (Q=0), EN low, D->1 at 150, EN rises at T1+..., falls; D->0, EN rises again.
    # Q is driven from QN inside the latch, so Q's delay depends on QN's load as much as on its own: Q's arcs are
    # measured with QN at each of QN_BUCKETS (libgen.py writes one cell per bucket, sta_run.py picks the cell by the
    # QN load in the netlist); QN's arcs with Q at Q_NOMINAL.
    kinds = ("cell_rise", "cell_fall", "rise_transition", "fall_transition")
    qtabs = {b: {k: [] for k in kinds} for b in QN_BUCKETS}
    qntab = {k: [] for k in kinds}
    def run(s, ld):
        full = s / 0.6
        en = [(0, VCC), (40, VCC), (41, 0)] + ramp(300, s, True) + ramp(600, s, False) + ramp(900, s, True) + ramp(1200, s, False)
        d = [(0, 0), (150, 0), (151, VCC), (750, VCC), (751, 0)]
        t, w = sim(body, {**others, "s": 0}, {"en": en, "d0": d}, ["q0", "qn0"], ld, name="lat", tend=1450)
        ten = crossings(t, w["en"], VTH)
        tin1 = [x[0] for x in ten if 200 < x[0] < 400][0]
        tin2 = [x[0] for x in ten if 800 < x[0] < 1000][0]
        out = {}
        for node in ("q0", "qn0"):
            e1 = edge(t, w[node], 300 - full, 595); e2 = edge(t, w[node], 900 - full, 1195)
            got = {e1[1]: (e1[0] - tin1, e1[2]), e2[1]: (e2[0] - tin2, e2[2])}
            out[node] = {kd: round(got[do][0], 3) for do, kd in (("r", "cell_rise"), ("f", "cell_fall"))}
            out[node].update({kt: round(got[do][1], 3) for do, kt in (("r", "rise_transition"), ("f", "fall_transition"))})
        return out
    print("latch8: EN->Q, EN->QN", flush=True)
    for s in SLEWS:
        rows = {b: {k: [] for k in kinds} for b in QN_BUCKETS}
        qnrow = {k: [] for k in kinds}
        for c in LATCH_LOADS:
            for b in QN_BUCKETS:
                r = run(s, {"q0": c, "qn0": b})["q0"]
                for k in kinds: rows[b][k].append(r[k])
            r = run(s, {"q0": Q_NOMINAL, "qn0": c})["qn0"]
            for k in kinds: qnrow[k].append(r[k])
        for b in QN_BUCKETS:
            for k in kinds: qtabs[b][k].append(rows[b][k])
        for k in kinds: qntab[k].append(qnrow[k])
    arc = lambda tab: {"related": "EN", "sense": "rising_edge", "slews": SLEWS, "loads": LATCH_LOADS, **tab}
    res["en_q"] = {"Q": arc(qtabs[100]), "QN": arc(qntab)}          # LATCH: QN up to 100 pF
    res["en_q_by_qn"] = {str(b): arc(qtabs[b]) for b in QN_BUCKETS}  # LATCH_QN<b>
    res["qn_buckets"], res["q_nominal"] = QN_BUCKETS, Q_NOMINAL
    # S -> Q (preset): Q low, S pulses
    print("latch8: S->Q", flush=True)
    for o, node in (("Q", "q0"), ("QN", "qn0")):
        res["s_" + o] = table_arc(body, {**others, "en": 0, "d0": 0}, "s", node, name="lat",
                                  extra=[f".ic v(q0)=0.3"])
    # setup / hold by bisection (EN and D slews 15 ns, Q loaded 30 pF)
    def captured(d_up, dt, hold=False):
        """EN falls at 500 ns. setup: D changes at 500-dt (new value must be captured).
        hold: D changes at 500+dt (old value must be kept). Returns stored value correct."""
        old, new = (0, 1) if d_up else (1, 0)
        en = [(0, VCC)] + ramp(500, 15, False)
        tchg = 500 + dt if hold else 500 - dt
        d = [(0, VCC * old)] + ramp(tchg, 15, bool(new))
        t, w = sim(body, {**others, "s": 0}, {"en": en, "d0": d}, ["q0"], {"q0": 30, "qn0": 30}, name="lat_sh", tend=900)
        q = w["q0"][-1] > VTH
        want = old if hold else new
        return q == bool(want)
    sh = {}
    for d_up in (True, False):
        lo, hi = -60.0, 120.0           # setup: smallest dt that still captures
        for _ in range(12):
            m = (lo + hi) / 2
            if captured(d_up, m): hi = m
            else: lo = m
        sh["setup_" + ("rise" if d_up else "fall")] = round(hi, 2)
        lo, hi = -60.0, 120.0           # hold: smallest dt after EN fall that keeps the old value
        for _ in range(12):
            m = (lo + hi) / 2
            if captured(d_up, m, hold=True): hi = m
            else: lo = m
        sh["hold_" + ("rise" if d_up else "fall")] = round(hi, 2)
        print("latch8:", sh, flush=True)
    res["constraints"] = sh
    st = {**others, "s": 0, "en": 0, "d0": 0}
    res["caps"] = {p: input_cap(body, st, p, name="lat_cap") for p in ("d0", "en", "s")}
    return res

def char_slice(bdir, board, slews=(5, 30, 90), loads=(5, 30, 100, 300)):
    """Every sensitizable input -> output arc of an ALU slice board, with patterns from rtl_slice.py.
    A pattern keeps complementary pin pairs complementary, except the pair of the pin being toggled."""
    body = spice_body(os.path.join(bdir, board, f"{board}.net.txt"))
    ports = json.load(open(os.path.join(bdir, board, f"{board}.ports.json")))
    ins, outs = ports["inputs"], ports["outputs"]
    model, pairs = SLICE_MODEL[board], SLICE_PAIRS[board]
    rnd = random.Random(1)
    arcs = {}
    for pin in ins:
        others = [i for i in ins if i != pin]
        pats = list(itertools.product((0, 1), repeat=len(others)))
        rnd.shuffle(pats)
        keep = [(p, q) for p, q in pairs if pin not in (p, q)]
        cand = []
        for pt in pats:
            v = dict(zip(others, pt))
            if any(v[p] == v[q] for p, q in keep): continue
            cand.append(v)
            if len(cand) >= 4000: break
        for out in outs:
            found = {}
            for v in cand:
                y0, y1 = model(dict(v, **{pin: 0}))[out], model(dict(v, **{pin: 1}))[out]
                if y0 != y1:
                    found.setdefault("positive_unate" if y1 > y0 else "negative_unate", v)
                if len(found) == 2: break
            if not found: continue
            print(f"{board}: {pin} -> {out} {sorted(found)}", flush=True)
            parts = [table_arc(body, v, pin, out, [o for o in outs if o != out], name="slice", slews=list(slews), loads=list(loads))
                     for v in found.values()]
            a = parts[0]
            if len(parts) == 2:
                a = dict(a, sense="non_unate")
                for k in ("cell_rise", "cell_fall", "rise_transition", "fall_transition"):
                    a[k] = [[max(x, y) for x, y in zip(r1, r2)] for r1, r2 in zip(parts[0][k], parts[1][k])]
            arcs[f"{pin}>{out}"] = a
    caps = {p: max(input_cap_ls(body, {i: 0 for i in ins}, p), input_cap_ls(body, {i: 1 for i in ins}, p)) for p in ins}
    return {"arcs": arcs, "caps": caps}

def input_cap_ls(body, static, pin, name="capls", slew=15):
    """Large-signal effective capacitance (pF): charge drawn from the pin's source over a full 0->VCC (and back)
    ramp, less the DC input current (interpolated across the edge), divided by VCC. Returns (max, [rise, fall])."""
    st = {k: v for k, v in static.items() if k != pin}
    lines = ["* capls", f'.include "{MODELS}"', f".temp {TEMP}"] + body + [f"Vcc vcc 0 {VCC}"]
    lines += [f"Vs_{n} {n} 0 {VCC * v}" for n, v in st.items()]
    pts = [(0, 0)] + ramp(200, slew, True) + ramp(600, slew, False)
    lines.append(f"Vin {pin} 0 PWL(" + " ".join(f"{t:.3f}n {v:.3f}" for t, v in pts) + ")")
    dat = os.path.join(WORK, f"{name}.dat")
    lines += [".control", "tran 0.05n 1000n 0 0.2n", f"wrdata {dat} -i(Vin)", "quit", ".endc", ".end"]
    cir = os.path.join(WORK, f"{name}.cir"); open(cir, "w").write("\n".join(lines) + "\n")
    subprocess.run(["ngspice", "-b", cir], capture_output=True, text=True)
    t, i = [], []
    for l in open(dat):
        f = l.split()
        if f: t.append(float(f[0]) * 1e9); i.append(float(f[1]))
    def avg(t0, t1):
        xs = [x for tt, x in zip(t, i) if t0 <= tt <= t1]; return sum(xs) / len(xs)
    res = []
    for tc in (200, 600):
        a, b = tc - 80, tc + 150            # window: edge +- settling
        i0, i1 = avg(a - 30, a), avg(b, b + 30)
        q = 0.0
        for k in range(1, len(t)):
            if a <= t[k] <= b:
                frac = (t[k] - a) / (b - a)
                idc = i0 + (i1 - i0) * frac
                q += ((i[k] + i[k - 1]) / 2 - idc) * (t[k] - t[k - 1]) * 1e-9
        res.append(abs(q) / VCC * 1e12)
    return round(max(res), 3), [round(x, 3) for x in res]


def update_caps(bdir, c):
    """Replace the small-signal pin capacitances by large-signal (charge-based) ones."""
    def gate(board, pin, others):
        body = spice_body(f"{bdir}/{board}/{board}.net.txt")
        ports = json.load(open(f"{bdir}/{board}/{board}.ports.json"))
        allin = {n.lower(): 0 for g in ports["gates"].values() for n in g["inputs"]}
        return {pin: max(input_cap_ls(body, {**allin, **o}, pin) for o in others)}
    c["aoi32"]["caps_ss"] = c["aoi32"]["caps"]
    c["aoi32"]["caps"] = gate("aoi32", "g1_a1", [{"g1_a2": 0}, {"g1_a2": 1}, {"g1_a2": 1, "g1_b1": 1, "g1_b2": 1}])
    c["nand2"]["caps_ss"] = c["nand2"]["caps"]
    c["nand2"]["caps"] = gate("nand2", "g1_a", [{"g1_b": 0}, {"g1_b": 1}])
    body = spice_body(f"{bdir}/dec38/dec38.net.txt")
    base = {"a": 0, "b": 0, "c": 0, "en2": 1, "en3": 1, "n_en0": 0, "n_en1": 0}
    c["dec38"]["caps_ss"] = c["dec38"]["caps"]
    c["dec38"]["caps"] = {p: input_cap_ls(body, base, p) for p in base}
    body = spice_body(f"{bdir}/latch8/latch8.net.txt")
    st = {**{f"d{b}": 0 for b in range(8)}, "s": 0, "en": 0}
    c["latch8"]["caps_ss"] = c["latch8"]["caps"]
    # held (EN = 0), the D pin loads differently with Q = 0 and Q = 1: measure both (the DC solve picks either one)
    # (a 20 mA pulse into or out of each Q for the first 50 ns forces the state; the measurement starts at 120 ns)
    held = lambda q: body + [f"Iheld{b} {'0 q%d' % b if q else 'q%d 0' % b} PWL(0 20m 50n 20m 51n 0)" for b in range(8)]
    c["latch8"]["caps"] = {"d0": max(input_cap_ls(held(0), st, "d0"), input_cap_ls(held(1), st, "d0"),
                                     input_cap_ls(body, {**st, "en": 1}, "d0")),
                           "en": max(input_cap_ls(body, st, "en"), input_cap_ls(body, {**st, **{f"d{b}": 1 for b in range(8)}}, "en")),
                           "s": input_cap_ls(body, st, "s")}

if __name__ == "__main__":
    bdir = sys.argv[1]
    only = sys.argv[2:]
    fn = os.path.join(bdir, "char.json")
    char = json.load(open(fn)) if os.path.exists(fn) else {}
    jobs = {
        "aoi32": lambda: char_gate(bdir, "aoi32", {"g1_a2": 1}, "g1_a1", "g1_y", "g1_yn", ["g1_a1", "g1_a2"]),
        "nand2": lambda: char_gate(bdir, "nand2", {"g1_b": 1}, "g1_a", "g1_y", "g1_yn", ["g1_a", "g1_b"]),
        "dec38": lambda: char_dec(bdir),
        "latch8": lambda: char_latch(bdir),
        "alu_slice_e": lambda: char_slice(bdir, "alu_slice_e"),
        "alu_slice_o": lambda: char_slice(bdir, "alu_slice_o"),
        "add4": lambda: char_slice(bdir, "add4"),
        "cmp7": lambda: char_slice(bdir, "cmp7"),
        "mux5x4": lambda: char_mux(bdir),
    }
    for k, f in jobs.items():
        if only and k not in only: continue
        old = char.get(k, {})
        char[k] = f()
        if "caps_ss" in old and not {"aoi32", "nand2", "dec38", "latch8"} <= set(only or jobs):
            char[k]["caps"], char[k]["caps_ss"] = old["caps"], old["caps_ss"]   # keep the large-signal caps (update_caps)
        json.dump(char, open(fn, "w"), indent=1)
    if not only or {"aoi32", "nand2", "dec38", "latch8"} <= set(only):
        update_caps(bdir, char)
        json.dump(char, open(fn, "w"), indent=1)
    print("done")
