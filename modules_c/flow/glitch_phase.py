#!/usr/bin/python3
"""
Glitch check of the latch enables and RS-flop set/clear inputs.

usage: glitch_phase.py LIB WORKDIR      (after sta_run.py; reads the phase register's reset value from synth/build/Cpu.sv)

A latch enable is glitch-free if, while the clock term that opens it is high, nothing it depends on changes. Two parts:

1. Timing, for the gated enables and the RS set/clear inputs (tapped with ports of their own):
   - opening: everything launched at the start of a phase (the phase register, the first-half latches, every latch
     closing at the phase change) must have reached the net before its clock term opens it: clk_n, or clk_2 for
     bus_a (decode & (clk_n | clk_2)). Arrival from OpenSTA with the pass-2 clocks (sta_run.py), from every latch (no
     case analysis: pessimistic), against the earliest opening through the clock (pass 1). An RS input without a
     clock term must have settled, and the flop answered, before the first gated enable opens: the logic check
     takes a steady set or clear as already acted on in the second half;
   - closing: the clock term's fall (clk_n falls just before clk rises) must have reached the net before the decode
     can change for the next phase (the earliest change from the phase register and the first-half latches, which
     launch when clk rises): otherwise a decode rising early opens the latch, or sets or clears the flop, briefly;
   - the clk_n | clk_2 overlap: clk_n must rise before clk_2 falls, or bus_a's enable dips in mid-phase.

2. Logic. In each phase and window, the mapped netlist is evaluated in a hazard-aware three-valued logic, for every
   instruction word at once (bit w of a value: instruction word w). A net is "changing" if it can change during the
   window; a gate's output is changing if a changing input is not masked by another input that is stably at the
   controlling value (0 for AND, 1 for OR), so a reconvergent a & ~a counts as a possible glitch. Stable but
   unknown values (other latches, RS flops) never mask. Windows of phase k:

     W1 first half, after clk_2 rose (clk, clk_sel high; clk_n low; clk_2 high): the phase register and the phase
        master hold k; the first-half latches (clk_sel) are transparent, so they pass their D through;
     W2 second half (clk_n high; clk, clk_sel low; clk_2 falls in it): the first-half latches hold what they loaded
        in W1, the phase master is open and switches to the next phase where that differs, inst is open in phase 0;
     W0 the phase change (clk rising; clk_n, clk_2 low): the phase register bits that differ between the previous
        phase j and k change, the first-half latches switch from their W1(j) value to their new D.

   Changing sources: latches that may be open in the window (enable may be 1; a gated latch opens with clk_n, so its
   output changes inside W2), RS flops whose set or clear may be 1 (in W2: may change; a steady set or clear acted
   before clk_n rose),
   the asynchronous inputs (interrupts), the memory data (bus_d_in), clk_2 in W2. Reported:
     - W1 and W2: every enable and RS set/clear input that may change (for gated enables in W2 that is the latch
       opening or closing while clk_n is high: a glitch, or the enable decided by data instead of the clock);
     - W0: static hazards: the value is the same before (W2 of j) and after (W1 of k), but may glitch in between.
   Phase 3 is only checked for the instruction words that take it (SWAP, memory destinations).
   No execution from I/O space (as in setup_phase.py): in phases 0 and 1 the address latch holds the fetch address,
   which is never in page -1, so address bit 15 is held at 0 there (it blocks the 13-input I/O page decode).
   For one example word, the changing sources are traced back through the netlist.

Writes WORKDIR/glitch_phase.txt and prints it.
"""
import sys, os, re, json, subprocess
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from hold_phase import phase_reset_value, STA, PH, init_phase, phase_code, phase_bits
from setup_phase import lib_functions_dr, latch_pins, master_polarity

PRED = {0: [5], 1: [0], 2: [1], 3: [2], 4: [2, 3], 5: [4]}
CLOCKS = ("clk", "clk_n", "clk_2", "clk_sel")

class T:
    """per instruction word: can be 1 (one), can be 0 (zero), may change during the window (chg)"""
    __slots__ = ("one", "zero", "chg")
    def __init__(self, one, zero, chg): self.one, self.zero, self.chg = one, zero, chg
    def __invert__(a): return T(a.zero, a.one, a.chg)
    def __and__(a, b):
        a0 = a.zero & ~a.one & ~a.chg; b0 = b.zero & ~b.one & ~b.chg       # stably 0
        return T(a.one & b.one, a.zero | b.zero, (a.chg & ~b0) | (b.chg & ~a0))
    def __or__(a, b):
        a1 = a.one & ~a.zero & ~a.chg; b1 = b.one & ~b.zero & ~b.chg       # stably 1
        return T(a.one | b.one, a.zero & b.zero, (a.chg & ~b1) | (b.chg & ~a1))
    def key(a): return (a.one, a.zero, a.chg)

def main():
    lib, wd = sys.argv[1], sys.argv[2]
    netv = open(os.path.join(wd, "cpu_c.v")).read()
    init_phase(netv)
    sv = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "synth", "build", "Cpu.sv")
    phase_rst = phase_reset_value(sv)
    mpol = master_polarity(netv, phase_rst)
    funcs = lib_functions_dr(lib)
    insts = [(t, i, dict(re.findall(r"\.(\w+)\(([^)]*)\)", p))) for t, i, p in re.findall(r"^\s*(\w+) (\S+) \((.*?)\);", netv, re.M)]
    latches = {i: p for t, i, p in insts if t.startswith("LATCH")}
    rsl = {i: p for t, i, p in insts if t == "RSL"}
    inst_cells = sorted((i for i in latches if re.match(r"L_data_path_inst_\d+$", i)), key=lambda i: int(i.rsplit("_", 1)[1]))
    nb = len(inst_cells)
    W = 1 << nb
    ALL = (1 << W) - 1
    def var(i):
        pat, blk, step = 0, (1 << (1 << i)) - 1, 1 << (i + 1)
        for base in range(1 << i, W, step): pat |= blk << base
        return pat
    C0, C1, CH, U = T(0, ALL, 0), T(ALL, 0, 0), T(ALL, ALL, ALL), T(ALL, ALL, 0)
    const = lambda b: C1 if b else C0
    phase_l = {b: f"L_sequencer_phase_{b}" for b in phase_bits()}
    master_l = {b: PH["master"][b] for b in phase_bits()}
    first_half = [i for i, p in latches.items() if p["EN"] in ("clk", "clk_sel") and i not in phase_l.values()]
    fixed = set(phase_l.values()) | set(master_l.values()) | set(inst_cells) | set(first_half)
    dyn = [i for i in latches if i not in fixed]          # latches that are open or closed depending on their enable

    # combinational gates in topological order (latch and RS outputs, ports and constants are sources)
    gates = [(t, i, p) for t, i, p in insts if t in funcs]
    drv = {}
    for g in gates:
        for out in funcs[g[0]]:
            if g[2].get(out): drv[g[2][out]] = g
    order, state = [], {}
    def visit(g):
        st = state.get(g[1])
        if st == 2: return
        if st == 1: return                                   # a combinational loop: iterated below
        state[g[1]] = 1
        t, i, p = g
        for pin, n in p.items():
            if pin not in funcs[t] and n in drv: visit(drv[n])
        state[g[1]] = 2
        order.append(g)
    sys.setrecursionlimit(20000)
    for g in gates: visit(g)

    def evaluate(src, transparent=None, old=None):
        """src: net -> T for the sources. transparent: first-half latches passing D through (old: their value before
        the window, for W0). Returns net -> T."""
        val = dict(src)
        val.setdefault("1'b0", C0); val.setdefault("1'b1", C1)
        for _ in range(50):
            changed = False
            for t, i, p in order:
                for out, (code, names) in funcs[t].items():
                    n = p.get(out)
                    if not n: continue
                    v = eval(code, {}, {k: val.get(p.get(k, "1'b0"), U) for k in names})
                    o = val.get(n)
                    if o is None or o.key() != v.key():
                        val[n] = v; changed = True
            for i in transparent or ():
                p = latches[i]
                d = val.get(p["D"], U)
                if old is not None:
                    o = old[i]
                    d = T(d.one | o.one, d.zero | o.zero, d.chg | (o.one & d.zero) | (o.zero & d.one))
                for pin, v in (("Q", d), ("QN", ~d)):
                    n = p.get(pin)
                    if n and (n not in val or val[n].key() != v.key()):
                        val[n] = v; changed = True
            if not changed: break
        return val

    def set_latch(src, i, v):
        p = latches[i]
        if p.get("Q"): src[p["Q"]] = v
        if p.get("QN"): src[p["QN"]] = ~v
    def set_phase_bits(src, k, j=None):
        for b in phase_bits():
            stored = ((phase_code(k) >> b) & 1) ^ (1 - ((phase_rst >> b) & 1))
            v = const(stored)
            if j is not None and ((phase_code(j) ^ phase_code(k)) >> b) & 1: v = CH
            set_latch(src, phase_l[b], v)
    def master_bits(src, k):
        for b in phase_bits(): set_latch(src, master_l[b], const(((phase_code(k) >> b) & 1) ^ mpol[b]))
    a15 = next(((i, pn) for i, p in latches.items() for pn in ("Q", "QN") if p.get(pn) == "bus_a[15]"), None)
    def no_io_fetch(k):
        f = {}
        if a15 and k in (0, 1):
            i, pn = a15
            f[latches[i][pn]] = C0
            other = "QN" if pn == "Q" else "Q"
            if latches[i].get(other): f[latches[i][other]] = C1
        return f
    def inst_bits(src, changing):
        for b, i in enumerate(inst_cells):
            v = var(b)
            set_latch(src, i, CH if changing else T(v, ALL ^ v, 0))

    def window(base, transparent=None, old=None, master_k=None, force=None):
        """the dynamic latches, RS flops (and in W2 the phase master) start stable and may change once their enable
        (set, clear, next phase) can be 1 or change: the least fixpoint, so a loop can't justify its own change"""
        lat = {i: U for i in dyn}
        rs = {i: U for i in rsl}
        mst = None
        if master_k is not None:
            mst = {b: const(((phase_code(master_k) >> b) & 1) ^ mpol[b]) for b in phase_bits()}
        for _ in range(30):
            src = dict(base)
            for i, v in lat.items(): set_latch(src, i, v)
            for i, v in rs.items():
                p = rsl[i]
                if p.get("Q"): src[p["Q"]] = v
                if p.get("QN"): src[p["QN"]] = ~v
            if mst is not None:
                for b, v in mst.items(): set_latch(src, master_l[b], v)
            src.update(force or {})
            val = evaluate(src, transparent, old)
            nl = {}
            for i in dyn:
                en = val.get(latches[i]["EN"], U)
                nl[i] = T(ALL, ALL, en.one | en.chg)
            nr = {}
            for i, p in rsl.items():
                s, r = val.get(p["S"], U), val.get(p["R"], U)
                # in W2 a set or clear that is steady was acted on before clk_n rose; in W1 and W0 it may still act
                nr[i] = T(ALL, ALL, s.chg | r.chg if master_k is not None else s.one | s.chg | r.one | r.chg)
            nm = None
            if mst is not None:
                nm = {}
                for b in phase_bits():
                    d = val.get(latches[master_l[b]]["D"], U)
                    kb = ((phase_code(master_k) >> b) & 1) ^ mpol[b]
                    differ = (d.zero if kb else d.one) | d.chg
                    nm[b] = T(ALL if kb else differ, differ if kb else ALL, differ | mst[b].chg)
            same = all(nl[i].key() == lat[i].key() for i in dyn) and all(nr[i].key() == rs[i].key() for i in rsl) and \
                   (mst is None or all(nm[b].key() == mst[b].key() for b in phase_bits()))
            lat, rs, mst = nl, nr, nm
            if same: break
        return val, lat, rs

    # what to watch: every latch enable that isn't a clock, every RS set and clear
    watch = {}
    for i, p in latches.items():
        if p["EN"] not in CLOCKS:
            grp = re.sub(r"_\d+$", "", i)
            watch.setdefault(p["EN"], f"enable of {grp}")
    for i, p in rsl.items():
        watch.setdefault(p["S"], f"set of {i}"); watch.setdefault(p["R"], f"clear of {i}")
    # the bus strobes: outside the CPU they may write or have side effects on any pulse, without a clock gate
    for n in ("bus_rd", "bus_wr"):
        if re.search(rf"^\s*output\s+{n}\s*;", netv, re.M): watch.setdefault(n, f"bus strobe {n}")
    gated_by = {}                                        # the clock term on each enable's last gate
    for n in watch:
        g = drv.get(n)
        names = set(g[2].values()) if g else set()
        gated_by[n] = "clk_2" if "clk_2" in names or any(drv.get(x) and "clk_2" in drv[x][2].values() for x in names) else \
                      "clk_n" if "clk_n" in names else "-"

    def sources(val, n, w, seen=None):
        """the changing sources behind net n for instruction word w"""
        seen = seen if seen is not None else set()
        if n in seen: return set()
        seen.add(n)
        g = drv.get(n)
        if g is None:
            for i, p in latches.items():
                if n in (p.get("Q"), p.get("QN")):
                    if i in first_half and ((val.get(p["D"], U).chg >> w) & 1):
                        return sources(val, p["D"], w, seen)
                    return {i}
            for i, p in rsl.items():
                if n in (p.get("Q"), p.get("QN")): return {i}
            return {n}
        out = set()
        for pin, x in g[2].items():
            if pin in funcs[g[0]]: continue
            if (val.get(x, U).chg >> w) & 1: out |= sources(val, x, w, seen)
        return out

    def bits(x): return bin(x).count("1")
    def lowest(x): return (x & -x).bit_length() - 1

    base_clk = {"W1": {"clk": C1, "clk_sel": C1, "clk_n": C0, "clk_2": C1, "rst": C0},
                "W2": {"clk": C0, "clk_sel": C0, "clk_n": C1, "clk_2": CH, "rst": C0},
                "W0": {"clk": CH, "clk_sel": CH, "clk_n": C0, "clk_2": C0, "rst": C0}}
    inputs = re.findall(r"^\s*input\s+(?:\[(\d+):(\d+)\]\s+)?(\w+)\s*;", netv, re.M)
    def port_bits(name):
        for hi, lo, nm in inputs:
            if nm == name:
                return [f"{nm}[{b}]" for b in range(int(lo), int(hi) + 1)] if hi else [nm]
        return []
    async_in = {n: CH for n in port_bits("interrupts") + port_bits("bus_d_in")}

    res_w1, res_w2, sel_d, valid = {}, {}, {}, {k: ALL for k in range(6)}
    findings = []
    def check(win, k, val, mask):
        for n, what in watch.items():
            v = val.get(n, U)
            c = v.chg & mask
            if not c: continue
            if win == "W1" and gated_by[n] == "clk_n": continue      # masked by clk_n (can't happen; kept for safety)
            w = lowest(c)
            findings.append((win, k, n, what, gated_by[n], bits(c), w, (v.one >> w) & 1, (v.zero >> w) & 1,
                             sorted(sources(val, n, w))))
    for k in range(6):
        src = dict(base_clk["W1"], **async_in)
        set_phase_bits(src, k); master_bits(src, k); inst_bits(src, False)
        val, _, _ = window(src, transparent=first_half, force=no_io_fetch(k))
        res_w1[k] = val
        sel_d[k] = {i: val.get(latches[i]["D"], U) for i in first_half}
    for k in [0, 1, 2, 3, 4, 5]:
        src = dict(base_clk["W2"], **async_in)
        set_phase_bits(src, k); inst_bits(src, k == 0)
        for i in first_half: set_latch(src, i, T(sel_d[k][i].one, sel_d[k][i].zero, 0))
        val, _, _ = window(src, master_k=k, force=no_io_fetch(k))
        res_w2[k] = val
        if k == 2:                                       # the words that go on to phase 3
            m = ALL
            for b in phase_bits():
                d = val.get(latches[master_l[b]]["D"], U)
                d = d if mpol[b] == 0 else ~d
                m &= d.one if (phase_code(3) >> b) & 1 else d.zero
            valid[3] = m
    for k in range(6):
        check("W1", k, res_w1[k], valid[k])
        check("W2", k, res_w2[k], valid[k])
    # W0: static hazards at the phase change
    hazards = []
    for k in range(6):
        for j in PRED[k]:
            src = dict(base_clk["W0"], **async_in)
            set_phase_bits(src, k, j); master_bits(src, k); inst_bits(src, False)
            old = {i: T(sel_d[j][i].one, sel_d[j][i].zero, 0) for i in first_half}
            val, _, _ = window(src, transparent=first_half, old=old, force=no_io_fetch(k))
            mask = valid[k] & valid[j]
            if k == 4: mask &= valid[3] if j == 3 else ALL ^ valid[3]
            for n, what in watch.items():
                v, a, e = val.get(n, U), res_w2[j].get(n, U), res_w1[k].get(n, U)
                same = ((a.one & ~a.zero) & (e.one & ~e.zero)) | ((a.zero & ~a.one) & (e.zero & ~e.one))
                c = v.chg & mask & same & ~a.chg & ~e.chg
                if c:
                    w = lowest(c)
                    hazards.append((j, k, n, what, bits(c), w, (a.one >> w) & 1, sorted(sources(val, n, w))))

    # timing. The enables (probe ports from post.py) and the RS set/clear inputs (tapped here with ports of their
    # own) are timed in two runs on a copy of the probe netlist:
    #  - pass-2 clocks (every latch launches when it closes): the latest change of the decode in a phase;
    #  - pass-1 clocks (the real clock waveforms; the phase register and the first-half latches launch when clk rises):
    #    when the clock term opens and closes each net, and the earliest change of the decode after clk rises.
    probes = json.load(open(os.path.join(wd, "en_probes.json")))
    lat = json.load(open(os.path.join(wd, "en_latency.json")))
    net2probe = {(f"n{b}" if isinstance(b, int) else b): p for p, b in probes.items()}
    pv = open(os.path.join(wd, "cpu_c_probe.v")).read()
    in_ports = set(re.findall(r"^\s*input\s+(?:\[[^\]]*\]\s+)?(\w+)\s*;", pv, re.M))
    rs_nets = []
    for i, p in rsl.items():
        for pin in ("S", "R"):
            n = p[pin]
            if n.split("[")[0] not in in_ports and n not in rs_nets and n not in net2probe: rs_nets.append(n)
    ren = {n: f"rs_probe_{k}" for k, n in enumerate(rs_nets)}
    for n, q in ren.items():
        pv = re.sub(rf"(?<![\w\[]){re.escape(n)}(?![\w\[])", q, pv)
    pv = pv.replace(");", ", " + ", ".join(ren.values()) + ");", 1) if ren else pv
    pv = re.sub(r"^(\s*output\s)", "".join(f"  output {q};\n" for q in ren.values()) + r"\1", pv, count=1, flags=re.M)
    gv = os.path.join(wd, "glitch_probe.v")
    open(gv, "w").write(pv)
    port_of = dict(net2probe, **ren)                     # net -> port
    def stawith(tcl, verilog):
        t = re.sub(r"read_verilog \S+", f"read_verilog {verilog}", tcl, count=1)
        for n, q in ren.items():
            t = re.sub(rf"(?<![\w\[]){re.escape(n)}(?![\w\[])", q, t)
        return t
    def run_sta(t, name):
        fn = os.path.join(wd, name)
        open(fn, "w").write(t + "exit\n")
        return subprocess.run([STA, "-no_init", "-exit", fn], capture_output=True, text=True).stdout
    def parse(out, tag):
        """report blocks start with a line '@@<tag> <key>'; a block without a path gives no entry"""
        r = {}
        for blk in out.split("\n@@")[1:]:
            head, body = (blk.split("\n", 1) + [""])[:2]
            if not head.startswith(tag + " "): continue
            m = re.search(r"^\S+ \(output\)\s+([-\d.]+)\s+([-\d.]+)", body, re.M)
            if m: r[head[len(tag) + 1:].strip()] = float(m.group(2))
        return r
    # the nets to time: gated enables (pass 1 found a clock closing them) and every RS input that isn't a pin
    checked = [(probes[p] if not isinstance(probes[p], int) else f"n{probes[p]}", p) for p in probes
               if p in lat and "settle" in lat[p]]
    checked += [(n, ren[n]) for n in rs_nets]
    p2 = open(os.path.join(wd, "pass2.tcl")).read()
    p2 = stawith(p2[:p2.index('puts "WORST"')], gv)
    settle = parse(run_sta(p2 + "".join(f'puts "\\n@@P {q}"\nreport_checks -from [all_registers] -to [get_ports {q}] '
                                        f'-path_delay max -format end -digits 2\n' for n, q in checked),
                           "glitch_timing.tcl"), "P")
    p1 = open(os.path.join(wd, "pass1.tcl")).read()
    p1 = stawith(p1[:p1.index('puts "PROBE')], gv)
    launch = " ".join(list(phase_l.values()) + first_half)
    t = p1
    for n, q in checked:
        for c in ("clk_n", "clk_2"):
            t += (f'puts "\\n@@O {q}:{c}"\nreport_checks -from [get_ports {c}] -rise_to [get_ports {q}] -path_delay min -format end -digits 2\n'
                  f'puts "\\n@@C {q}:{c}"\nreport_checks -from [get_ports {c}] -fall_to [get_ports {q}] -path_delay max -format end -digits 2\n')
        t += f'puts "\\n@@E {q}"\nreport_checks -from [get_cells {{{launch}}}] -rise_to [get_ports {q}] -path_delay min -format end -digits 2\n'
    out = run_sta(t, "glitch_timing1.tcl")
    opens, closes, early_d = parse(out, "O"), parse(out, "C"), parse(out, "E")
    P = float(re.search(r"create_clock -name clk -period ([\d.]+)", p1).group(1))
    wave = {c: [float(x) for x in re.search(rf"create_clock -name {c} -period [\d.]+ -waveform {{([\d.]+) ([\d.]+)}}", p1).groups()]
            for c in ("clk", "clk_n", "clk_2") if re.search(rf"create_clock -name {c} ", p1)}
    # the RS flop's own response (set or clear at 15 ns slew, up to 100 pF)
    rtxt = open(lib).read()
    rcell = rtxt[rtxt.index("cell (RSL)"):]
    rcell = rcell[:rcell.find("\n  cell (", 10) if rcell.find("\n  cell (", 10) > 0 else len(rcell)]
    rs_delay = 0.0
    for pin in ("S", "R"):
        m = re.search(rf'related_pin : "{pin}";.*?values \(\s*"[^"]*",\s*\\\s*"([^"]*)"', rcell, re.S)
        if m: rs_delay = max(rs_delay, max(float(x) for x in m.group(1).split(",")[:4]))
    # the first enable that clk_n opens (bus_a opens earlier, with clk_2: the logic check takes RS flops as changing
    # in the first half anyway)
    gated_open = min((lat[p]["rise_min"] for p in lat if "settle" in lat[p] and lat[p].get("rise_min", 0) > wave["clk_n"][0]),
                     default=wave["clk_n"][0])

    # timing through the RS flops: when a flop's Q can change (set or clear), at every latch D it reaches through
    # logic, against that latch's closing. Pass 1 disconnects the RS inputs and pass 2 disables the flops, so this
    # is a run of its own: the pass-1 clocks with the RS inputs connected and OpenSTA's preset/clear arcs enabled.
    # Sources: the clock port for an input with a clock term (its decode settles before the clock opens it, see
    # the opening check), else the phase register and the first-half latches (the logic check shows those inputs
    # change only at the start of a phase). Inputs straight from a port or another RS flop are asynchronous by design.
    fan = {}
    for t_, i_, p_ in gates:
        outs = [p_[o] for o in funcs[t_] if p_.get(o)]
        for pn, n in p_.items():
            if pn not in funcs[t_]: fan.setdefault(n, []).extend(outs)
    d_of = {}
    for i, p_ in latches.items(): d_of.setdefault(p_["D"], []).append(i)
    rs_dest = {}
    for f, p_ in rsl.items():
        seen, todo = {p_["Q"]}, [p_["Q"]]
        while todo:
            for o_ in fan.get(todo.pop(), []):
                if o_ not in seen: seen.add(o_); todo.append(o_)
        rs_dest[f] = sorted({i for n in seen for i in d_of.get(n, [])})
    def closing(i):                                     # (min, max) closing of latch i, from the clk rise starting
        en = latches[i]["EN"]                           # the phase it closes in or the one before
        if en in ("clk", "clk_sel", "clk_n", "clk_2"):
            c = wave.get(en, wave["clk"]); return (c[1], c[1])
        pr = net2probe.get(en)
        v = lat.get(pr) if pr else None
        if v is None: return None
        if v.get("first_half"): return (v["close_min"], v["close_max"])
        return (P + v["fall_min"], P + v["fall_max"])
    p1rs = "set sta_preset_clear_arcs_enabled 1\n" + "\n".join(
        l_ for l_ in p1.split("\n") if not re.match(r"disconnect_pin \S+ RS_\S+/[SR]$", l_))
    rs_src = {"clk_n": "[get_ports clk_n]", "clk_2": "[get_ports clk_2]", "-": f"[get_cells {{{launch}}}]"}
    rs_arcs, rs_async = [], []
    t = p1rs
    for f in sorted(rsl):
        for arc in ("S", "R"):
            n = rsl[f][arc]
            if not rs_dest[f] or n in ("1'b0", "rst"): continue
            gb = gated_by.get(n, "-")
            # clk_n anywhere in its logic (not only on the last gate): steady 0 in the first half of every phase
            if gb == "-" and n in drv and all(((res_w1[k].get(n, U).one | res_w1[k].get(n, U).chg) & valid[k]) == 0
                                              for k in range(6)):
                gb = "clk_n"
            if gb == "-" and n not in drv:
                rs_async.append(f"{f}/{arc}"); continue
            rs_arcs.append((f, arc, gb))
            for i in rs_dest[f]:
                for mm in ("max", "min"):
                    t += (f'puts "\\n@@Q {f}:{arc}:{i}:{mm}"\n'
                          f"report_checks -from {rs_src[gb]} -through [get_pins {f}/{arc}] -through [get_pins {f}/Q] "
                          f"-to [get_pins {i}/D] -path_delay {mm} -unconstrained -format end -digits 2\n")
    rs_arr = {}
    for blk in run_sta(t, "glitch_rs.tcl").split("\n@@")[1:]:
        head, body = (blk.split("\n", 1) + [""])[:2]
        m = re.search(r"^\S+/D \(LATCH\w*\)\s+\S+\s+([-\d.]+)", body, re.M)
        if head.startswith("Q ") and m: rs_arr[head[2:].strip()] = float(m.group(1))

    # report
    name_of = lambda n: watch.get(n, n)
    o = ["Glitch check of the latch enables and RS-flop set/clear inputs (see glitch_phase.py).", "",
         "Timing, opening: the decode must have settled before the clock term opens the net (pass-2 launch times, no case",
         "analysis). An RS input without a clock term must have settled, and the flop answered "
         f"({rs_delay:.1f} ns), before the first gated enable opens ({gated_open:.1f} ns).",
         f"  {'net':<14s} {'what':<48s} {'settles':>8s} {'opens':>8s} {'margin':>8s}"]
    worst_t, worst_c = None, None
    rows_c = []
    for n, q in checked:
        op = min([opens[f"{q}:{c}"] for c in ("clk_n", "clk_2") if f"{q}:{c}" in opens], default=None)
        st = settle.get(q, float("-inf"))
        if q in lat: st, op = max(st, lat[q]["settle"]), lat[q]["rise_min"]
        if op is None:                                   # an RS input without a clock term
            m, opl = gated_open - st - rs_delay, gated_open
        else:
            m, opl = op - st, op
        if st == float("-inf"):                         # nothing timed reaches it (an RS flop's output)
            o.append(f"  {q:<14s} {name_of(n)[:48]:<48s} {'-':>8s} {opl:8.1f} {'-':>8s}   (driven by an RS flop only)")
        else:
            worst_t = m if worst_t is None else min(worst_t, m)
            o.append(f"  {q:<14s} {name_of(n)[:48]:<48s} {st:8.1f} {opl:8.1f} {m:8.1f}" + ("   VIOLATION" if m < 0 else ""))
        cl = max([closes[f"{q}:{c}"] - P for c in ("clk_n", "clk_2") if f"{q}:{c}" in closes], default=None)
        if op is not None and cl is not None and q in early_d:
            mc = early_d[q] - cl
            worst_c = mc if worst_c is None else min(worst_c, mc)
            rows_c.append(f"  {q:<14s} {name_of(n)[:48]:<48s} {cl:8.1f} {early_d[q]:8.1f} {mc:8.1f}" + ("   VIOLATION" if mc < 0 else ""))
    o.append("")
    o.append("Timing, closing: the clock term must have closed the net (its fall, after the clk rise that starts the next phase)")
    o.append("before the decode can change for that phase (earliest rise, from the phase register and the first-half latches)")
    o.append(f"  {'net':<14s} {'what':<48s} {'closed':>8s} {'decode':>8s} {'margin':>8s}")
    o += rows_c or ["  none"]
    o.append("")
    if "clk_2" in wave and "clk_n" in wave:
        ov = wave["clk_2"][1] - wave["clk_n"][0]
        o.append(f"Clock overlap (clk_n | clk_2, bus_a): clk_n rises at {wave['clk_n'][0]:.1f} ns, clk_2 falls at {wave['clk_2'][1]:.1f} ns: "
                 f"overlap {ov:.1f} ns" + ("   VIOLATION" if ov <= 0 else ""))
        o.append("")
    o.append("Timing, through the RS flops: when Q can change (set or clear), at each latch D it reaches, against that")
    o.append("latch's closing: settled before it, or arriving after it (then the latch takes it at its next closing)")
    o.append(f"  {'flop':<22s} {'arc':>3s} {'via':>6s} {'latch':<38s} {'arrives':>15s} {'closes':>15s} {'margin':>8s}")
    worst_rs = None
    for f, arc, gb in rs_arcs:
        best = None
        for i in rs_dest[f]:
            a0, a1 = rs_arr.get(f"{f}:{arc}:{i}:min"), rs_arr.get(f"{f}:{arc}:{i}:max")
            c = closing(i)
            if a0 is None or a1 is None or c is None: continue
            m = max(c[0] - a1, a0 - c[1])
            if best is None or m < best[0]: best = (m, i, a0, a1, c)
        if best is None:
            o.append(f"  {f:<22s} {arc:>3s} {gb:>6s} (no path from a timed source)"); continue
        m, i, a0, a1, c = best
        worst_rs = m if worst_rs is None else min(worst_rs, m)
        o.append(f"  {f:<22s} {arc:>3s} {gb if gb != '-' else 'phase':>6s} {i[:38]:<38s} {a0:6.1f}-{a1:6.1f}  {c[0]:6.1f}-{c[1]:6.1f}  {m:8.1f}"
                 + ("   VIOLATION" if m < 0 else ""))
    if rs_async: o.append("  asynchronous by design (not timed): " + ", ".join(rs_async))
    o.append("")
    o.append("Logic: enables and RS inputs that may change while their window is open")
    o.append("  (W1 first half, W2 second half; words: how many instruction words, e.g. one of them)")
    if not findings: o.append("  none")
    grp = {}
    for win, k, n, what, gb, cnt, w, one, zero, srcs in findings:
        grp.setdefault((what, n, gb, tuple(srcs)), []).append((win, k, cnt, w))
    asyn = []
    rs_out = {p.get(pn): i for i, p in rsl.items() for pn in ("Q", "QN") if p.get(pn)}
    def by_design(n, srcs):
        """a set input wired straight to an asynchronous input pin or to another RS flop (an interrupt source)"""
        return (srcs == (n,) and n.split("[")[0] in ("interrupts", "bus_d_in")) or (n in rs_out and srcs == (rs_out[n],))
    for (what, n, gb, srcs), lst in grp.items():
        if by_design(n, srcs):
            asyn.append(n if n not in rs_out else f"{rs_out[n]} (on {n})"); continue
        where = ", ".join(f"{win} ph{k} ({cnt} words, e.g. {w:#06x})" for win, k, cnt, w in lst)
        o.append(f"  {what} ({net2probe.get(n, n)}, clock term {gb}): changing {', '.join(srcs[:8])}{' ...' if len(srcs) > 8 else ''}")
        o.append(f"      in {where}")
    if asyn:
        o.append(f"  asynchronous by design: the set inputs driven straight from {', '.join(sorted(asyn))}")
    o.append("")
    o.append("Static hazards at the phase change (same value before and after, may glitch in between)")
    if not hazards: o.append("  none")
    for j, k, n, what, cnt, w, v, srcs in hazards:
        o.append(f"  {j} -> {k}: {what} ({net2probe.get(n, n)}) stays {v}: {cnt} words, e.g. {w:#06x}; "
                 f"changing sources: {', '.join(srcs[:8])}{' ...' if len(srcs) > 8 else ''}")
    o.append("")
    nlog = sum(1 for (what, n, gb, srcs) in grp if not by_design(n, srcs))
    o.append(f"Worst decode settle margin: {worst_t:.1f} ns; worst closing margin: {worst_c:.1f} ns; "
             + (f"worst RS output margin: {worst_rs:.1f} ns; " if worst_rs is not None else "")
             + f"{nlog} logic findings (plus asynchronous inputs by design), {len(hazards)} static hazards")
    txt = "\n".join(o) + "\n"
    open(os.path.join(wd, "glitch_phase.txt"), "w").write(txt)
    print(txt, end="")

if __name__ == "__main__":
    main()
