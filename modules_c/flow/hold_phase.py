#!/usr/bin/python3
"""
Phase-aware hold check on top of the two-pass STA (sta_run.py).

usage: hold_phase.py LIB WORKDIR     (reads the phase register's reset value from synth/build/Cpu.sv)

Pass 2 of sta_run.py checks hold between every pair of latch groups as if both were clocked every phase. But a
latch that closes at the end of phase p can only be disturbed by a source latch whose output can change right after
that edge:

  - a source enabled in phase p too: it may still pass its own input through until it closes (the pass-2 check);
  - a source enabled in the next phase only: its output can't change before it opens in that phase, so the launch
    moves from its closing time to its opening time (measured in pass 1, through clk_n or clk_2);
  - any other source is stable across that edge: no hold check.

The phases in which each latch group can be enabled come from the mapped netlist itself: for every value of the
phase register the enables are evaluated in the second half of the phase (clk low, clk_n and clk_2 high), with every
other latch output, every RS flop and every input unknown. Paths from input ports keep the pass-2 check.

Writes WORKDIR/hold_phase.txt and prints it.
"""
import sys, os, re, json, itertools, subprocess

STA = "/opt/asic_tools/opensta/bin/sta"
NEXT = {0: [1], 1: [2], 2: [3, 4], 3: [4], 4: [5], 5: [0]}      # 2 -> 3 for SWAP and memory destinations
X = None

def lib_functions(lib):
    """cell -> {output pin: (python expression, input names)}"""
    txt = open(lib).read()
    funcs = {}
    for m in re.finditer(r"cell \((\w+)\) \{", txt):
        cell = m.group(1)
        end = txt.find("\n  cell (", m.end())
        body = txt[m.end(): end if end > 0 else len(txt)]
        for pm in re.finditer(r'pin \((\w+)\) \{\s*direction : output;(.*?)\n    \}', body, re.S):
            f = re.search(r'function : "([^"]*)"', pm.group(2))
            if not f or "IQ" in f.group(1):
                continue
            expr = f.group(1)
            names = sorted(set(re.findall(r"[A-Za-z_]\w*", expr)))
            py = expr.replace("!", " not ").replace("&", " and ").replace("|", " or ").strip()
            funcs.setdefault(cell, {})[pm.group(1)] = (compile(py, cell, "eval"), names)
    return funcs

def eval3(code, names, vals):
    xs = [n for n in names if vals[n] is X]
    if len(xs) > 10:
        return X
    seen = set()
    for combo in itertools.product((False, True), repeat=len(xs)):
        env = {n: bool(vals[n]) for n in names if vals[n] is not X}
        env.update(zip(xs, combo))
        seen.add(bool(eval(code, {}, env)))
        if len(seen) == 2:
            return X
    return int(seen.pop())

# The phase counter: binary (3 bits, phase k stored as k) or one-hot (6 bits, phase k as 1 << k). init_phase() reads
# it from the netlist: the register is L_sequencer_phase_<bit>, its master the latch whose output feeds each bit's D.
PH = {"nb": 3, "master": {}}
def init_phase(netv):
    lat = {i: dict(re.findall(r"\.(\w+)\(([^)]*)\)", p)) for i, p in re.findall(r"^\s*LATCH\w* (\S+) \((.*?)\);", netv, re.M)}
    regs = {int(m.group(1)): i for i in lat for m in [re.match(r"L_sequencer_phase_(\d+)$", i)] if m}
    assert sorted(regs) in (list(range(3)), list(range(6))), regs
    PH["nb"] = len(regs)
    for b, r in regs.items():
        d = lat[r]["D"]
        PH["master"][b] = next(i for i, p in lat.items() if d in (p.get("Q"), p.get("QN")) and i != r)
def phase_code(k):
    return k if PH["nb"] == 3 else 1 << k
def phase_bits():
    return range(PH["nb"])

def phase_reset_value(sv):
    """The phase register's reset value from the RTL. Latches only have a set pin, so the mapping stores a bit that
    resets to 0 inverted (its latch is set by rst)."""
    m = re.search(r"if \(rst\) phase = \d+'h([0-9a-fA-F]+);", open(sv).read())
    return int(m.group(1), 16)

def enable_phases(netv, funcs, phase_rst):
    insts = []
    for typ, inst, pins in re.findall(r"^\s*(\w+) (\S+) \((.*?)\);", netv, re.M):
        insts.append((typ, inst, dict(re.findall(r"\.(\w+)\(([^)]*)\)", pins))))
    latch_en = {inst: pins["EN"] for typ, inst, pins in insts if typ == "LATCH"}
    phase_q = {}
    for typ, inst, pins in insts:
        m = re.match(r"L_sequencer_phase_(\d+)$", inst)
        if m:
            phase_q[int(m.group(1))] = (pins.get("Q"), pins.get("QN"))
    assert sorted(phase_q) == list(phase_bits()), phase_q
    pins_of = {inst: pins for typ, inst, pins in insts if typ == "LATCH"}
    # the phase master (l_phase_next): how each bit is stored, from which output the phase register takes
    mpol = {}
    for bit in phase_bits():
        m = pins_of[PH["master"][bit]]
        d = pins_of[f"L_sequencer_phase_{bit}"]["D"]
        mpol[bit] = (1 - ((phase_rst >> bit) & 1)) ^ (1 if d == m.get("QN") else 0)
    # first-half latches (on clk or clk_sel) other than the phase register: open from the start of phase k, with the
    # phase master holding k, then closed for the rest of it; they hold what their D computes with the master at k
    sel = [inst for inst, en in latch_en.items() if en in ("clk", "clk_sel") and not inst.startswith("L_sequencer_phase_")]
    def settle(val):
        get = lambda n: val.get(n, X)
        for _ in range(100):
            changed = False
            for typ, inst, pins in insts:
                if typ not in funcs:
                    continue                    # LATCH, RSL: outputs unknown (or fixed above)
                for out, (code, names) in funcs[typ].items():
                    n = pins.get(out)
                    if n is None:
                        continue
                    v = eval3(code, names, {k: get(pins.get(k, "1'b0")) for k in names})
                    if get(n) != v:
                        val[n] = v
                        changed = True
            if not changed:
                break
        return get
    def setq(val, pins, b):
        if pins.get("Q"): val[pins["Q"]] = b
        if pins.get("QN"): val[pins["QN"]] = X if b == X else 1 - b
    result, fh = {}, {}
    FIRST_HALF.clear()
    for ph, half in [(ph, h) for ph in range(6) for h in (2, 1)]:
        if half == 2:                   # second half of the phase
            val = {"1'b0": 0, "1'b1": 1, "clk": 0, "clk_sel": 0, "clk_n": 1, "clk_2": 1, "rst": 0}
        else:                           # first half: latches on clk (directly or through a buffer)
            val = {"1'b0": 0, "1'b1": 1, "clk": 1, "clk_sel": 1, "clk_n": 0, "clk_2": 0, "rst": 0}
        for bit, (q, qn) in phase_q.items():
            b = ((phase_code(ph) >> bit) & 1) ^ (1 - ((phase_rst >> bit) & 1))     # stored inverted if it resets to 0
            if q: val[q] = b
            if qn: val[qn] = 1 - b
        pre = dict(val, clk=1, clk_sel=1, clk_n=0, clk_2=0)
        for bit in phase_bits():
            setq(pre, pins_of[PH["master"][bit]], ((phase_code(ph) >> bit) & 1) ^ mpol[bit])
        g = settle(pre)
        for inst in sel:
            setq(val, pins_of[inst], g(pins_of[inst]["D"]))
        get = settle(val)
        for inst, en in latch_en.items():
            if half == 2 and get(en) in (1, X):
                result.setdefault(en, set()).add(ph)
            if half == 1 and get(en) in (1, X):   # X: depends on the instruction (l_pc on a taken branch)
                fh.setdefault(en, {}).setdefault(ph, get(en))
    EARLY_OPEN.clear()
    for en, ps in fh.items():
        if len(ps) == 6 and all(v == 1 for v in ps.values()):
            FIRST_HALF.add(en)          # open in the first half of every phase (the phase register, early-decoded
            result[en] = set(range(6))  # controls): they load in every phase
        else:                           # opened from the start of these phases by a first-half latch (l_pc in phase
            EARLY_OPEN[en] = set(ps)    # 1, and in phase 5 on a taken branch), closing early in the next phase
            result.setdefault(en, set()).update(ps)
    return result, latch_en

FIRST_HALF_CLOCKS = {"clk", "clk_sel"}  # clock ports whose latches load in the first half (see sta_run.py)
FIRST_HALF = set()                      # enable nets open in the first half of every phase (set by enable_phases)
EARLY_OPEN = {}                         # enable net -> phases from whose start it is open, through a first-half latch

def main():
    lib, wd = sys.argv[1], sys.argv[2]
    netv = open(os.path.join(wd, "cpu_c.v")).read()
    init_phase(netv)
    funcs = lib_functions(lib)
    sv = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "synth", "build", "Cpu.sv")
    phases, latch_en = enable_phases(netv, funcs, phase_reset_value(sv))
    lat = json.load(open(os.path.join(wd, "en_latency.json")))
    probes = json.load(open(os.path.join(wd, "en_probes.json")))
    src = json.load(open(os.path.join(wd, "clk_source.json")))
    P = src["clk"]["period"]
    bit2probe = {(b if isinstance(b, str) else f"n{b}"): p for p, b in probes.items()}
    groups = {}
    for inst, en in latch_en.items():
        groups.setdefault(en, []).append(inst)
    names = {en: f"en_{k}" for k, en in enumerate(sorted(groups))}      # same numbering as sta_run.py pass 2
    def closing_min(en):
        p = bit2probe.get(en, en)
        if p in FIRST_HALF_CLOCKS: return src[p]["rise"]
        if p in src: return src[p]["fall"] - P
        return lat[p]["fall_min"]
    def pass2_latency(en):              # clock source latency of the group in pass 2 (min)
        p = bit2probe.get(en, en)
        if p in FIRST_HALF_CLOCKS: return src[p]["rise"]
        if p in src: return src[p]["fall"] - P
        return lat[p]["fall_min"]
    def closing_first_half(en):         # a first-half latch closes when clk falls, plus its buffer
        p = bit2probe.get(en, en)
        if p in src: return src[p]["fall"]
        return lat[p]["close_max"]
    def opening(en):
        p = bit2probe.get(en, en)
        if p == "clk": return 0.0
        if p in src: return src[p]["rise"]
        return lat[p].get("rise_min")
    out = ["Phases in which each latch group can be enabled (second half of the phase; the phase register, on clk, in the first half):"]
    for en in sorted(groups, key=lambda e: names[e]):
        out.append(f"  {names[en]:6s} {bit2probe.get(en, en):12s} {sorted(phases.get(en, [])) or 'never'}"
                   f"  ({len(groups[en])} bits, e.g. {sorted(groups[en])[0]})")
    # hold, per destination group and source group, from the pass-2 constraints
    t = open(os.path.join(wd, "pass2.tcl")).read()
    t = t[:t.index('puts "WORST"')]
    t0 = t
    pairs = []
    for dst in groups:
        for s_ in list(groups) + ["@inputs"]:
            frm = "[all_inputs]" if s_ == "@inputs" else f"[get_cells {{{' '.join(groups[s_])}}}]"
            t += (f'puts "PAIR {names[dst]} {names.get(s_, s_)}"\n'
                  f"report_checks -path_delay min -from {frm} -to [get_pins {{{' '.join(i + '/D' for i in groups[dst])}}}] "
                  f"-group_path_count 1000 -endpoint_path_count 1 -format end -digits 2\n")
            pairs.append((dst, s_))
    fn = os.path.join(wd, "hold_phase.tcl")
    open(fn, "w").write(t + "exit\n")
    r = subprocess.run([STA, "-no_init", "-exit", fn], capture_output=True, text=True).stdout
    open(os.path.join(wd, "hold_phase.log"), "w").write(r)
    rev = {v: k for k, v in names.items()}
    # First-half latches, per phase a source opens in: during the first half of phase p the phase master holds p, so
    # with it held at p, paths that the phase decode blocks drop out (an early-decoded control whose input only depends
    # on a source in other phases). Not for the master itself as the source: it changes in the second half.
    master_grp = latch_en[PH["master"][0]]
    master_pins = {b: dict(re.findall(r"\.(\w+)\(([^)]*)\)", re.search(rf"LATCH {PH['master'][b]} \((.*?)\);",
                                                                       netv).group(1))) for b in phase_bits()}
    phase_rst = phase_reset_value(sv)
    mpol = {}
    for bit in phase_bits():
        d = dict(re.findall(r"\.(\w+)\(([^)]*)\)", re.search(rf"LATCH L_sequencer_phase_{bit} \((.*?)\);", netv).group(1)))["D"]
        mpol[bit] = (1 - ((phase_rst >> bit) & 1)) ^ (1 if d == master_pins[bit].get("QN") else 0)
    fh_arr = {}
    for p in range(6):
        ca, rep_ = [], ""
        for bit in phase_bits():
            b = ((phase_code(p) >> bit) & 1) ^ mpol[bit]
            for pn, v in (("Q", b), ("QN", 1 - b)):
                if pn in master_pins[bit]:
                    ca.append(f"set_case_analysis {v} [get_pins {PH['master'][bit]}/{pn}]")
        for dst in groups:
            if dst not in FIRST_HALF: continue
            for s_ in groups:
                if s_ in FIRST_HALF or s_ == master_grp or p not in phases.get(s_, set()): continue
                rep_ += (f'puts "PAIR {names[dst]} {names[s_]}"\n'
                         f"report_checks -path_delay min -from [get_cells {{{' '.join(groups[s_])}}}] "
                         f"-to [get_pins {{{' '.join(i + '/D' for i in groups[dst])}}}] "
                         f"-group_path_count 1000 -endpoint_path_count 1 -format end -digits 2\n")
        if not rep_: continue
        fn = os.path.join(wd, f"hold_phase_fh_{p}.tcl")
        open(fn, "w").write(t0 + "\n".join(ca) + "\n" + rep_ + "exit\n")
        r2 = subprocess.run([STA, "-no_init", "-exit", fn], capture_output=True, text=True).stdout
        for blk in r2.split("PAIR ")[1:]:
            head, body = blk.split("\n", 1)
            dn, sn = head.split()
            for ep, req, arr, slack in re.findall(r"^(\S+)/D \(LATCH\w*\)\s+([-\d.]+)\s+([-\d.]+)\s+([-\d.]+)", body, re.M):
                fh_arr[(ep, rev[sn], p)] = (float(req), float(arr))
    rows = []
    for blk in r.split("PAIR ")[1:]:
        head, body = blk.split("\n", 1)
        dn, sn = head.split()
        dst, s_ = rev[dn], rev.get(sn, sn)
        for ep, req, arr, slack in re.findall(r"^(\S+)/D \(LATCH\w*\)\s+([-\d.]+)\s+([-\d.]+)\s+([-\d.]+)", body, re.M):
            req, arr, slack = float(req), float(arr), float(slack)
            if s_ == "@inputs":
                rows.append((slack, slack, ep, "inputs", "pass-2 check"))
                continue
            pd, ps = phases.get(dst, set()), phases.get(s_, set())
            shifts = []
            for p in pd:
                if p in ps:
                    shifts.append((0.0, f"both open in phase {p}"))
                elif any(q in ps for q in NEXT[p]):
                    o = opening(s_)
                    shifts.append((o - closing_min(s_), f"source opens in phase {[q for q in NEXT[p] if q in ps][0]} at {o:.0f} ns"))
            if not shifts:
                rows.append((slack, None, ep, names[s_], f"no check: source {sorted(ps)}, destination {sorted(pd)}"))
                continue
            sh, why = min(shifts)
            rows.append((slack, slack + sh, ep, names[s_], why))
            p_ = bit2probe.get(dst, dst)
            for p in EARLY_OPEN.get(dst, ()):
                # opened early in phase p, it closes after the start of the next phase: a source that changes in
                # that phase must not reach it before then
                for q in NEXT[p]:
                    if q not in ps: continue
                    hold_t = req - pass2_latency(dst)
                    chg = opening(s_) + (arr - pass2_latency(s_))
                    cl = lat[p_]["early_close_max"]
                    rows.append((chg - cl - hold_t, chg - cl - hold_t, ep, names[s_],
                                 f"opened early in phase {p}; source opens in phase {q} at {opening(s_):.0f}, destination closes at {cl:.0f} ns"))
            if dst in FIRST_HALF and s_ not in FIRST_HALF and any(p in ps for p in pd):
                # a first-half latch must have closed before a source open in the same phase changes its data: source
                # opening + min delay against destination closing + hold time (per phase, with the master held there)
                for p in sorted(ps & pd) if s_ != master_grp else [None]:
                    if p is None:
                        rq, ar = req, arr
                    elif (ep, s_, p) in fh_arr:
                        rq, ar = fh_arr[(ep, s_, p)]
                    else:
                        continue                 # the phase decode blocks every path in phase p
                    hold_t = rq - pass2_latency(dst)
                    chg = opening(s_) + (ar - pass2_latency(s_))
                    cl = closing_first_half(dst)
                    rows.append((chg - cl - hold_t, chg - cl - hold_t, ep, names[s_],
                                 f"source opens{'' if p is None else f' in phase {p}'} at {opening(s_):.0f}, destination closes at {cl:.0f} ns"))
    fails = [r_ for r_ in rows if r_[1] is not None and r_[1] < 0]
    false_ = [r_ for r_ in rows if r_[0] < 0 and (r_[1] is None or r_[1] >= 0)]
    out.append("")
    out.append(f"Pass-2 hold failures: {sum(1 for r_ in rows if r_[0] < 0)} (endpoint, source group) pairs;"
               f" phase-aware: {len(fails)}")
    def reg(ep): return re.sub(r"_\d+$", "", ep)
    summ = {}
    for slack, ps_, ep, sn, why in false_:
        k = (reg(ep), sn, why)
        a = summ.get(k, (1e9, 1e9, 0))
        summ[k] = (min(a[0], slack), min(a[1], ps_ if ps_ is not None else 1e9), a[2] + 1)
    if summ:
        out.append("Cleared by the phase-aware check:")
        for (rg, sn, why), (s1, s2, n) in sorted(summ.items(), key=lambda kv: kv[1][0]):
            s2t = "    -" if s2 >= 1e9 else f"{s2:7.1f}"
            out.append(f"  {rg:40s} from {sn:7s} {s1:7.1f} -> {s2t}  ({n} bits; {why})")
    if fails:
        out.append("Still failing:")
        summ = {}
        for slack, ps_, ep, sn, why in fails:
            k = (reg(ep), sn, why)
            a = summ.get(k, (1e9, 0))
            summ[k] = (min(a[0], ps_), a[1] + 1)
        for (rg, sn, why), (s2, n) in sorted(summ.items(), key=lambda kv: kv[1][0]):
            out.append(f"  {rg:40s} from {sn:7s} {s2:7.1f}  ({n} bits; {why})")
    fh = sorted((r_ for r_ in rows if "destination closes" in r_[4]), key=lambda r_: r_[1])
    if fh:
        out.append("First-half latches (on clk) closing before second-half sources of the same phase open and change:")
        for slack, ps_, ep, sn, why in fh[:6]:
            out.append(f"  {ep:40s} from {sn:7s} {ps_:7.1f}  ({why})")
    for title, sel in (("from input ports", lambda r_: r_[3] == "inputs"), ("between latches", lambda r_: r_[3] != "inputs")):
        out.append(f"Smallest phase-aware hold margins {title}:")
        for slack, ps_, ep, sn, why in sorted((r_ for r_ in rows if r_[1] is not None and sel(r_)), key=lambda r_: r_[1])[:6]:
            out.append(f"  {ep:40s} from {sn:7s} {ps_:7.1f}  ({why})")
    worst = min((r_[1] for r_ in rows if r_[1] is not None), default=None)
    out.append(f"Worst phase-aware hold slack: {worst:.1f} ns" if worst is not None else "No hold paths.")
    txt = "\n".join(out)
    open(os.path.join(wd, "hold_phase.txt"), "w").write(txt + "\n")
    print(txt)

if __name__ == "__main__":
    main()
