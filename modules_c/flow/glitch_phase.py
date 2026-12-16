#!/usr/bin/python3
"""
Glitch check of the latch enables and RS-flop set/clear inputs.

usage: glitch_phase.py LIB WORKDIR      (after sta_run.py; reads the phase register's reset value from synth/build/Cpu.sv)

A latch enable is glitch-free if, while the clock term that opens it is high, nothing it depends on changes. Two parts:

1. Timing. Everything launched at the start of a phase (the phase register, the first-half latches, every latch
   closing at the phase change) must have reached the enable before its clock term opens it: clk_n for the gated
   enables, clk_2 for bus_a (decode & (clk_n | clk_2)). Arrival from OpenSTA with the pass-2 clocks (sta_run.py),
   from every latch (no case analysis: pessimistic), against the earliest opening through the clock (pass 1).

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
from hold_phase import phase_reset_value, STA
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
    phase_l = {b: f"L_sequencer_phase_{b}" for b in range(3)}
    master_l = {b: f"L_sequencer_l_phase_next_output_port_{b}" for b in range(3)}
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
    def phase_bits(src, k, j=None):
        for b in range(3):
            stored = ((k >> b) & 1) ^ (1 - ((phase_rst >> b) & 1))
            v = const(stored)
            if j is not None and ((j ^ k) >> b) & 1: v = CH
            set_latch(src, phase_l[b], v)
    def master_bits(src, k):
        for b in range(3): set_latch(src, master_l[b], const(((k >> b) & 1) ^ mpol[b]))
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
            mst = {b: const(((master_k >> b) & 1) ^ mpol[b]) for b in range(3)}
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
                for b in range(3):
                    d = val.get(latches[master_l[b]]["D"], U)
                    kb = ((master_k >> b) & 1) ^ mpol[b]
                    differ = (d.zero if kb else d.one) | d.chg
                    nm[b] = T(ALL if kb else differ, differ if kb else ALL, differ | mst[b].chg)
            same = all(nl[i].key() == lat[i].key() for i in dyn) and all(nr[i].key() == rs[i].key() for i in rsl) and \
                   (mst is None or all(nm[b].key() == mst[b].key() for b in range(3)))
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
        phase_bits(src, k); master_bits(src, k); inst_bits(src, False)
        val, _, _ = window(src, transparent=first_half, force=no_io_fetch(k))
        res_w1[k] = val
        sel_d[k] = {i: val.get(latches[i]["D"], U) for i in first_half}
    for k in [0, 1, 2, 3, 4, 5]:
        src = dict(base_clk["W2"], **async_in)
        phase_bits(src, k); inst_bits(src, k == 0)
        for i in first_half: set_latch(src, i, T(sel_d[k][i].one, sel_d[k][i].zero, 0))
        val, _, _ = window(src, master_k=k, force=no_io_fetch(k))
        res_w2[k] = val
        if k == 2:                                       # the words that go on to phase 3
            m = ALL
            for b in range(3):
                d = val.get(latches[master_l[b]]["D"], U)
                d = d if mpol[b] == 0 else ~d
                m &= d.one if (3 >> b) & 1 else d.zero
            valid[3] = m
    for k in range(6):
        check("W1", k, res_w1[k], valid[k])
        check("W2", k, res_w2[k], valid[k])
    # W0: static hazards at the phase change
    hazards = []
    for k in range(6):
        for j in PRED[k]:
            src = dict(base_clk["W0"], **async_in)
            phase_bits(src, k, j); master_bits(src, k); inst_bits(src, False)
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

    # timing: decode settled before the clock term opens the enable
    probes = json.load(open(os.path.join(wd, "en_probes.json")))
    lat = json.load(open(os.path.join(wd, "en_latency.json")))
    p2 = open(os.path.join(wd, "pass2.tcl")).read()
    p2 = re.sub(r"(read_verilog \S*)cpu_c\.v", r"\1cpu_c_probe.v", p2[:p2.index('puts "WORST"')])
    tim = {}
    pl = [p for p in probes if p in lat and "settle" in lat[p]]
    t = p2 + "".join(f'puts "P {p}"\nreport_checks -from [all_registers] -to [get_ports {p}] -path_delay max -format end -digits 2\n'
                     for p in pl)
    fn = os.path.join(wd, "glitch_timing.tcl")
    open(fn, "w").write(t + "exit\n")
    out = subprocess.run([STA, "-no_init", "-exit", fn], capture_output=True, text=True).stdout
    for blk in out.split("\nP ")[1:]:
        head, body = blk.split("\n", 1)
        m = re.search(r"^\S+ \(output\)\s+([-\d.]+)\s+([-\d.]+)", body, re.M)
        if m: tim[head.strip()] = float(m.group(2))
    net2probe = {(f"n{b}" if isinstance(b, int) else b): p for p, b in probes.items()}

    # report
    name_of = lambda n: watch.get(n, n)
    o = ["Glitch check of the latch enables and RS-flop set/clear inputs (see glitch_phase.py).", "",
         "Timing: the decode must have settled before the clock term opens the enable (pass-2 launch times, no case analysis)",
         f"  {'enable':<14s} {'what':<48s} {'settles':>8s} {'opens':>8s} {'margin':>8s}"]
    worst_t = None
    for p in pl:
        n = probes[p]; n = f"n{n}" if isinstance(n, int) else n
        s_all = max(tim.get(p, float("-inf")), lat[p]["settle"])
        m = lat[p]["rise_min"] - s_all
        worst_t = m if worst_t is None else min(worst_t, m)
        o.append(f"  {p:<14s} {name_of(n)[:48]:<48s} {s_all:8.1f} {lat[p]['rise_min']:8.1f} {m:8.1f}" + ("   VIOLATION" if m < 0 else ""))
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
    o.append(f"Worst decode settle margin: {worst_t:.1f} ns; {nlog} logic findings (plus asynchronous inputs by design), {len(hazards)} static hazards")
    txt = "\n".join(o) + "\n"
    open(os.path.join(wd, "glitch_phase.txt"), "w").write(txt)
    print(txt, end="")

if __name__ == "__main__":
    main()
