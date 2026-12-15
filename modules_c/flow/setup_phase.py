#!/usr/bin/python3
"""
Phase-aware setup check on top of the two-pass STA (sta_run.py).

usage: setup_phase.py LIB WORKDIR

Pass 2 of sta_run.py treats every latch as a flip-flop that launches and captures at the end of its phase, so every
latch-to-latch path gets exactly one period. Knowing in which phases each latch group is enabled (from hold_phase.py),
the arrival at a latch closing at the end of phase k is, over every source group s:

  - s not enabled in phase k, last enabled n phases before it: s closed n - 1 periods before phase k started, so its
    data launches then (n = 1 is the pass-2 check; the phase sequence is 0 1 2 (3) 4 5, phase 3 for SWAP only);
  - s enabled in phase k too: s is transparent while open, so its new value launches when it opens or when its own
    data arrives, whichever is later (computed the same way, recursively). Pass 2 doesn't see these flow-through paths;
  - paths from the phase register and from input ports: as in pass 2.

The path delays are taken from OpenSTA with the phase register held at each phase value (set_case_analysis), so logic
that is only selected in other phases drops out; the latch enables are disconnected, so they don't turn into constants.
A flow-through path is timed with the enable-to-Q delay, not the (unmodelled) D-to-Q delay.

Writes WORKDIR/setup_phase.txt and prints it.
"""
import sys, os, re, json, subprocess
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from hold_phase import lib_functions, enable_phases, phase_reset_value, STA

PRED = {0: [5], 1: [0], 2: [1], 3: [2], 4: [3, 2], 5: [4]}
INF = float("inf")

def run(tcl, fn):
    open(fn, "w").write(tcl + "\nexit\n")
    return subprocess.run([STA, "-no_init", "-exit", fn], capture_output=True, text=True).stdout

class DR:
    """dual-rail value over all instruction words at once: bit i of one/zero = can be 1/0 for instruction word i"""
    __slots__ = ("one", "zero")
    def __init__(self, one, zero): self.one, self.zero = one, zero
    def __and__(a, b): return DR(a.one & b.one, a.zero | b.zero)
    def __or__(a, b): return DR(a.one | b.one, a.zero & b.zero)
    def __invert__(a): return DR(a.zero, a.one)

def lib_functions_dr(lib):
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
            funcs.setdefault(cell, {})[pm.group(1)] = (compile(expr.replace("!", "~").strip(), cell, "eval"),
                                                       sorted(set(re.findall(r"[A-Za-z_]\w*", expr))))
    return funcs

def constant_nets(netv, funcs, phase_rst, ph, inst_cells):
    """nets that are constant in phase ph (second half: clk low, clk_n and clk_2 high) for every instruction word,
    with every other latch and RS flop output unknown. Returns net -> (0 or 1, driving pin)."""
    W = 1 << len(inst_cells)
    ALL = (1 << W) - 1
    def var(i):                         # bit pattern of instruction bit i over all words
        pat = 0
        blk = (1 << (1 << i)) - 1        # 2^i ones
        step = 1 << (i + 1)
        for base in range(1 << i, W, step):
            pat |= blk << base
        return pat
    insts = [(t, i, dict(re.findall(r"\.(\w+)\(([^)]*)\)", p_))) for t, i, p_ in re.findall(r"^\s*(\w+) (\S+) \((.*?)\);", netv, re.M)]
    c0, c1, X = DR(0, ALL), DR(ALL, 0), DR(ALL, ALL)
    val = {"1'b0": c0, "1'b1": c1, "clk": c0, "clk_n": c1, "clk_2": c1, "rst": c0}
    for bit in range(3):
        b = ((ph >> bit) & 1) ^ (1 - ((phase_rst >> bit) & 1))
        pins = dict(re.findall(r"\.(\w+)\(([^)]*)\)", re.search(rf"LATCH L_sequencer_phase_{bit} \((.*?)\);", netv).group(1)))
        if "Q" in pins: val[pins["Q"]] = c1 if b else c0
        if "QN" in pins: val[pins["QN"]] = c0 if b else c1
    for i, cell in enumerate(inst_cells):
        pins = dict(re.findall(r"\.(\w+)\(([^)]*)\)", re.search(rf"LATCH {cell} \((.*?)\);", netv).group(1)))
        v = var(i)
        if "Q" in pins: val[pins["Q"]] = DR(v, ALL ^ v)
        if "QN" in pins: val[pins["QN"]] = DR(ALL ^ v, v)
    driver = {}
    for _ in range(200):
        changed = False
        for typ, inst, pins in insts:
            if typ not in funcs: continue
            for out, (code, names) in funcs[typ].items():
                n = pins.get(out)
                if n is None: continue
                driver[n] = f"{inst}/{out}"
                v = eval(code, {}, {k: val.get(pins.get(k, "1'b0"), X) for k in names})
                o = val.get(n)
                if o is None or o.one != v.one or o.zero != v.zero:
                    val[n] = v
                    changed = True
        if not changed: break
    res = {}
    for n, v in val.items():
        if n in driver and (v.one == 0 or v.zero == 0):
            res[n] = (1 if v.zero == 0 else 0, driver[n])
    return res

def phases_back(k, ps):
    """smallest n >= 1 such that the phase n steps before phase k (along some phase sequence) is in ps"""
    front, n, seen = {k}, 0, set()
    while front and n < 12:
        n += 1
        front = {p for q in front for p in PRED[q]}
        if front & ps:
            return n
    return None

def main():
    lib, wd = sys.argv[1], sys.argv[2]
    netv = open(os.path.join(wd, "cpu_c.v")).read()
    sv = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "synth", "build", "Cpu.sv")
    phase_rst = phase_reset_value(sv)
    phases, latch_en = enable_phases(netv, lib_functions(lib), phase_rst)
    lat = json.load(open(os.path.join(wd, "en_latency.json")))
    probes = json.load(open(os.path.join(wd, "en_probes.json")))
    src = json.load(open(os.path.join(wd, "clk_source.json")))
    P = src["clk"]["period"]
    bit2probe = {f"n{b}": p for p, b in probes.items()}
    groups = {}
    for inst, en in latch_en.items():
        groups.setdefault(en, []).append(inst)
    names = {en: f"en_{k}" for k, en in enumerate(sorted(groups))}      # same numbering as sta_run.py pass 2
    inst2grp = {i: en for en, insts in groups.items() for i in insts}
    phase_grp = latch_en["L_sequencer_phase_0"]

    # latest opening time of every enable, after the clk rise that starts the phase
    t1 = open(os.path.join(wd, "pass1.tcl")).read()
    t1 = t1[:t1.index('puts "PROBE')]
    for p in probes:
        for c in ("clk_n", "clk_2"):
            if c in src:
                t1 += (f'puts "PROBE {p} {c}"\n'
                       f"report_checks -from [get_ports {c}] -rise_to [get_ports {p}] -path_delay max -format end\n")
    r = run(t1, os.path.join(wd, "setup_phase_open.tcl"))
    open_max = {}
    for blk in r.split("PROBE ")[1:]:
        head, body = blk.split("\n", 1)
        p = head.split()[0]
        m = re.search(r"^\S+ \(output\)\s+[-\d.]+\s+([-\d.]+)", body, re.M)
        if m:
            open_max[p] = max(open_max.get(p, -INF), float(m.group(1)))
    def opening(en):
        p = bit2probe.get(en, en)
        if p == "clk": return 0.0
        if p in src: return src[p]["rise"]
        if p in open_max: return open_max[p]
        print(f"  note: no opening time for {names[en]} ({p}); assuming it opens when clk_n rises")
        return src["clk_n"]["rise"]
    def closing(en):                    # latest closing time, after the clk rise that ends the phase
        p = bit2probe.get(en, en)
        if p == "clk": return 0.0
        if p in src: return src[p]["fall"] - P
        return lat[p]["fall_max"]

    # path delays per phase: (dest endpoint, source group) -> (required, delay from the source's closing edge)
    base = open(os.path.join(wd, "pass2.tcl")).read()
    base = base[:base.index('puts "WORST"')]
    cut = [f"disconnect_pin {en} {i}/EN" for i, en in latch_en.items()]
    m = re.search(r"link_design \S+\n", base)
    base = base[:m.end()] + "\n".join(cut) + "\n" + base[m.end():]
    q_pins = {}
    for bit in range(3):
        pins = re.search(rf"LATCH L_sequencer_phase_{bit} \((.*?)\);", netv).group(1)
        q_pins[bit] = [pn for pn in ("Q", "QN") if f".{pn}(" in pins]
    def reports(srcs):
        t = ""
        for s_ in srcs:
            frm = "[all_inputs]" if s_ == "@inputs" else f"[get_cells {{{' '.join(groups[s_])}}}]"
            t += (f'puts "FROM {names.get(s_, s_)}"\n'
                  f"report_checks -path_delay max -from {frm} -to [get_pins {{{' '.join(i + '/D' for i in latch_en)}}}] "
                  f"-group_path_count 10000 -endpoint_path_count 1 -format end -digits 2\n")
        return t
    rev = {v: k for k, v in names.items()}
    def parse(r):
        d = {}
        for blk in r.split("FROM ")[1:]:
            head, body = blk.split("\n", 1)
            s_ = rev.get(head.strip(), head.strip())
            for ep, req, arr in re.findall(r"^(\S+)/D \(LATCH\)\s+([-\d.]+)\s+([-\d.]+)\s+[-\d.]+", body, re.M):
                d[(ep, s_)] = (float(req), float(arr))
        return d
    lat_src = {en: closing(en) for en in groups}
    # pass-2 view (no case analysis): phase register and input ports as sources, and the plain pass-2 arrival
    r = run(base + reports(list(groups) + ["@inputs"]), os.path.join(wd, "setup_phase_p2.tcl"))
    flat = parse(r)
    per_phase = {}
    funcs_dr = lib_functions_dr(lib)
    inst_cells = sorted((i for i in latch_en if re.match(r"L_data_path_inst_\d+$", i)), key=lambda i: int(i.rsplit("_", 1)[1]))
    for k in range(6):
        ca = []
        for bit, pns in q_pins.items():
            b = ((k >> bit) & 1) ^ (1 - ((phase_rst >> bit) & 1))
            for pn in pns:
                ca.append(f"set_case_analysis {b if pn == 'Q' else 1 - b} [get_pins L_sequencer_phase_{bit}/{pn}]")
        consts = constant_nets(netv, funcs_dr, phase_rst, k, inst_cells)
        ca += [f"set_case_analysis {v} [get_pins {drv}]" for n, (v, drv) in sorted(consts.items())
               if not drv.startswith("L_")]
        print(f"  phase {k}: {len(consts)} nets constant for every instruction")
        r = run(base + "\n".join(ca) + "\n" + reports([g for g in groups if g != phase_grp]),
                os.path.join(wd, f"setup_phase_{k}.tcl"))
        per_phase[k] = parse(r)
    endpoints = sorted({ep for ep, _ in flat})
    req = {ep: rq for (ep, _), (rq, _) in flat.items()}

    # arrival at every endpoint in every phase in which its latch is enabled
    memo, busy, loops = {}, set(), []
    def d_arrival(g, k):                # latest data arrival at any D of group g in phase k, and its source chain
        key = (g, k)
        if key in memo: return memo[key]
        if key in busy:
            loops.append(key)
            return (-INF, [])
        busy.add(key)
        best = (-INF, [])
        for i in groups[g]:
            a = arrival(i, k)
            if a[0] > best[0]: best = a
        busy.discard(key)
        memo[key] = best
        return best
    ep_memo = {}
    def arrival(ep, k):
        if (ep, k) in ep_memo: return ep_memo[(ep, k)]
        best = (-INF, [])
        for (e, s_), (rq, arr) in flat.items():          # phase register and inputs: as in pass 2
            if e == ep and s_ in (phase_grp, "@inputs") and arr > best[0]:
                best = (arr, [names.get(s_, s_)])
        for (e, s_), (rq, arr) in per_phase[k].items():
            if e != ep: continue
            delay = arr - lat_src[s_]
            ps = phases.get(s_, set())
            if k in ps:                                  # open in the same phase: flow-through
                da, chain = d_arrival(s_, k)
                start = max(opening(s_), da)
                a = (start + delay, [f"{names[s_]}*"] + (chain if da > opening(s_) else []))
            else:
                n = phases_back(k, ps)
                if n is None: continue
                a = (lat_src[s_] - (n - 1) * P + delay, [f"{names[s_]}-{n}"])
            if a[0] > best[0]: best = a
        ep_memo[(ep, k)] = best
        return best

    out = ["Phase-aware setup at period %.0f ns: worst slack per register and phase (pass 2 in brackets)." % P,
           "Source chain: en_X-n = loaded n phases earlier, en_X* = open in the same phase (flow-through).", ""]
    rows = []
    for ep in endpoints:
        g = inst2grp[ep]
        if g == phase_grp: continue
        p2 = min(rq - arr for (e, s_), (rq, arr) in flat.items() if e == ep)
        for k in sorted(phases.get(g, [])):
            a, chain = arrival(ep, k)
            if a == -INF: continue
            rows.append((req[ep] - a, ep, k, p2, chain))
    def reg(ep): return re.sub(r"_\d+$", "", ep)
    worst = {}
    for slack, ep, k, p2, chain in rows:
        key = (reg(ep), k)
        if key not in worst or slack < worst[key][0]:
            worst[key] = (slack, ep, p2, chain)
    p2reg = {}
    for slack, ep, k, p2, chain in rows:
        p2reg[reg(ep)] = min(p2reg.get(reg(ep), INF), p2)
    out.append(f"{'register':40s} phase   slack  (pass 2)  source chain")
    for (rg, k), (slack, ep, p2, chain) in sorted(worst.items(), key=lambda kv: kv[1][0]):
        if slack > 150: continue
        out.append(f"{rg:40s} {k:5d} {slack:7.1f}  ({p2reg[rg]:6.1f})  {' <- '.join(chain)}")
    out.append(f"(registers and phases with more than 150 ns of slack not shown)")
    if loops:
        out.append("")
        out.append("Flow-through loops (a latch reaching itself through latches open in the same phase):")
        for g, k in sorted(set(loops)):
            out.append(f"  {names[g]} in phase {k}")
    ws = min(r_[0] for r_ in rows)
    out.append("")
    out.append(f"Worst phase-aware setup slack: {ws:.1f} ns (pass 2: {min(p2reg.values()):.1f} ns)")
    txt = "\n".join(out)
    open(os.path.join(wd, "setup_phase.txt"), "w").write(txt + "\n")
    print(txt)

if __name__ == "__main__":
    main()
