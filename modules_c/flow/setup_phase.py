#!/usr/bin/python3
"""
Phase-aware setup check on top of the two-pass STA (sta_run.py).

usage: setup_phase.py LIB WORKDIR [--paths]
  PHASES="en_probe_1=0,2,5;..." overrides the phases in which an enable group loads (what-if, e.g. moving a load).
  --paths prints the worst path of every failing register and phase, gate by gate.

Pass 2 of sta_run.py treats every latch as a flip-flop that launches and captures at the end of its phase, so every
latch-to-latch path gets exactly one period. Knowing in which phases each latch group is enabled (from hold_phase.py),
the arrival at a latch closing at the end of phase k is, over every source group s:

  - s not enabled in phase k, last enabled n phases before it: s closed n - 1 periods before phase k started, so its
    data launches then (n = 1 is the pass-2 check; the phase sequence is 0 1 2 (3) 4 5, phase 3 for SWAP and memory
    destinations);
  - s enabled in phase k too: s is transparent while open, so its new value launches when it opens or when its own
    data arrives, whichever is later (computed the same way, recursively). Pass 2 doesn't see these flow-through paths;
  - paths from the phase register and from input ports: as in pass 2.

The path delays are taken from OpenSTA with the phase register held at each phase value (set_case_analysis), so logic
that is only selected in other phases drops out; the latch enables are disconnected, so they don't turn into constants.

Phases 1 to 5 are checked per instruction class: the instruction words that agree on which latch groups can open in
each phase and on whether phase 3 follows phase 2 (SWAP and memory destinations take it). Each class has its own phase
sequence and enable phases, and the nets that are constant for all its words are held constant in OpenSTA too, so
paths that only exist for other instructions drop out (e.g. l_bus_d loading the ALU's output in phase 4 for SWAP while
it feeds the ALU for others).

Paths from the address latch (bus_a, open in phases 0 and 2) through the I/O page decode (a 13-input AND of address
bits 15..3) are launched when the latch opens, not when the address arrives: a late address can't flip the decode
unless it is in or crosses into page -1. This assumes no execution from I/O space; revisit if boot fetches from there. Phase 0 fetches the next instruction and belongs to no class; looking back from it, the
previous instruction can be of any class. Values inside a flow-through loop depend on where the loop is cut.
A flow-through path is timed with the enable-to-Q delay, not the (unmodelled) D-to-Q delay.

Writes WORKDIR/setup_phase.txt and prints it.
"""
import sys, os, re, json, subprocess
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from hold_phase import lib_functions, enable_phases, phase_reset_value, STA, FIRST_HALF, EARLY_OPEN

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

def latch_pins(netv, cell):
    return dict(re.findall(r"\.(\w+)\(([^)]*)\)", re.search(rf"LATCH {cell} \((.*?)\);", netv).group(1)))

def master_polarity(netv, phase_rst):
    """per bit of the phase master (l_phase_next): 1 if its latch stores the bit inverted. Found from which output
    the phase register bit takes, and how that one is stored."""
    pol = {}
    for bit in range(3):
        m = latch_pins(netv, f"L_sequencer_l_phase_next_output_port_{bit}")
        d = latch_pins(netv, f"L_sequencer_phase_{bit}")["D"]
        slave_inv = 1 - ((phase_rst >> bit) & 1)
        pol[bit] = slave_inv ^ (1 if d == m.get("QN") else 0)
    return pol

def constant_nets(netv, funcs, phase_rst, ph, inst_cells, master=None, mpol=None, seed=None):
    """nets that are constant in phase ph (second half: clk low, clk_n and clk_2 high) for every instruction word,
    with every other latch and RS flop output unknown. ph None: the phase register unknown; master: the value of the
    phase master (else unknown); seed: net -> 0/1 for other latch outputs known to be constant.
    Returns (net -> (0 or 1, driving pin), all values, net -> driving pin)."""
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
        if ph is not None:
            b = ((ph >> bit) & 1) ^ (1 - ((phase_rst >> bit) & 1))
            pins = latch_pins(netv, f"L_sequencer_phase_{bit}")
            if "Q" in pins: val[pins["Q"]] = c1 if b else c0
            if "QN" in pins: val[pins["QN"]] = c0 if b else c1
        if master is not None:
            b = ((master >> bit) & 1) ^ mpol[bit]
            pins = latch_pins(netv, f"L_sequencer_l_phase_next_output_port_{bit}")
            if "Q" in pins: val[pins["Q"]] = c1 if b else c0
            if "QN" in pins: val[pins["QN"]] = c0 if b else c1
    for n, b in (seed or {}).items():
        val[n] = b if isinstance(b, DR) else (c1 if b else c0)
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
    return res, val, driver

def main():
    lib, wd = sys.argv[1], sys.argv[2]
    netv = open(os.path.join(wd, "cpu_c.v")).read()
    sv = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "synth", "build", "Cpu.sv")
    phase_rst = phase_reset_value(sv)
    phases, latch_en = enable_phases(netv, lib_functions(lib), phase_rst)
    en_net = dict(latch_en)
    # Latches enabled by clk other than the phase register (e.g. early-decoded controls) load in the first half of a
    # phase from latches that were open in the second half of the previous one: a group of their own.
    SEL = "clk:sel"
    sel_net = None
    for i, en in list(latch_en.items()):
        if en in FIRST_HALF and not i.startswith("L_sequencer_phase_"):   # on clk, directly or through a buffer
            latch_en[i] = SEL
            sel_net = en
    if SEL in latch_en.values():
        phases[SEL] = set(range(6))
    lat = json.load(open(os.path.join(wd, "en_latency.json")))
    probes = json.load(open(os.path.join(wd, "en_probes.json")))
    overrides = {}
    for item in filter(None, os.environ.get("PHASES", "").split(";")):
        p, ph = item.split("=")
        net = f"n{probes[p]}" if p in probes else p
        phases[net] = overrides[net] = {int(x) for x in ph.split(",")}
        print(f"  what-if: {p} loads in phases {sorted(phases[net])}")
    src = json.load(open(os.path.join(wd, "clk_source.json")))
    P = src["clk"]["period"]
    bit2probe = {(b if isinstance(b, str) else f"n{b}"): p for p, b in probes.items()}
    groups = {}
    for inst, en in latch_en.items():
        groups.setdefault(en, []).append(inst)
    names = {en: f"en_{k}" for k, en in enumerate(sorted(set(en_net.values())))}      # same numbering as sta_run.py pass 2
    if SEL in groups:
        names[SEL] = names["clk"] + "s"
    phase_grp = latch_en["L_sequencer_phase_0"]
    master_grp = latch_en["L_sequencer_l_phase_next_output_port_0"]
    # A group holding several registers is split into one group per register (same enable): data flowing from one of
    # them through another in the same phase is a flow-through path, not the group reaching itself.
    split_base = {}
    def reg_of(i): return re.sub(r"_\d+$", "", i)
    for en in list(groups):
        regs = sorted({reg_of(i) for i in groups[en]})
        if en in (SEL, phase_grp, master_grp) or len(regs) < 2: continue
        for rg in regs:
            g = f"{en}#{rg}"
            groups[g] = [i for i in groups[en] if reg_of(i) == rg]
            split_base[g] = en
            names[g] = f"{names[en]}/{re.sub(r'^L_|_output_port$', '', rg)}"
            phases[g] = phases.get(en, set())
            if en in EARLY_OPEN: EARLY_OPEN[g] = EARLY_OPEN[en]
            if en in bit2probe: bit2probe[g] = bit2probe[en]
            if en in overrides: overrides[g] = overrides[en]
        del groups[en]
    def base_of(g): return split_base.get(g, g)
    inst2grp = {i: en for en, insts in groups.items() for i in insts}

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
    def sel_lat(key, clk_value):        # edge of the early-decoded controls' enable: clk itself or buffered
        p = bit2probe.get(sel_net, sel_net)
        if p == "clk": return clk_value
        if p in src:                    # a clock port of its own (clk_sel from the clock generator)
            return src[p]["fall"] if key == "close_max" else src[p]["rise"]
        return lat[p][key]
    def opening(en, k=None):
        if en == SEL: return sel_lat("rise_max", 0.0)
        p = bit2probe.get(en, en)
        if k in EARLY_OPEN.get(en, ()): return lat[p]["early_open_max"]   # opened by a first-half latch
        if p == "clk": return 0.0
        if p in src: return src[p]["rise"]
        if p in open_max: return open_max[p]
        print(f"  note: no opening time for {names[en]} ({p}); assuming it opens when clk_n rises")
        return src["clk_n"]["rise"]
    def closing(en):                    # latest closing time, after the clk rise that ends the phase
        if en == SEL: return sel_lat("fall_max", 0.0)     # pass 2 times it as a flop on its opening edge
        p = bit2probe.get(en, en)
        if p == "clk": return 0.0
        if p in src: return src[p]["fall"] - P
        return lat[p]["fall_max"]

    # path delays per phase: (dest endpoint, source group) -> (required, delay from the source's closing edge)
    base = open(os.path.join(wd, "pass2.tcl")).read()
    base = base[:base.index('puts "WORST"')]
    cut = [f"disconnect_pin {en} {i}/EN" for i, en in en_net.items()]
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
            for ep, req, arr in re.findall(r"^(\S+)/D \(LATCH\w*\)\s+([-\d.]+)\s+([-\d.]+)\s+[-\d.]+", body, re.M):
                d[(ep, s_)] = (float(req), float(arr))
        return d
    lat_src = {en: closing(en) for en in groups}
    # pass-2 view (no case analysis): phase register and input ports as sources, and the plain pass-2 arrival
    r = run(base + reports(list(groups) + ["@inputs"]), os.path.join(wd, "setup_phase_p2.tcl"))
    flat = parse(r)
    funcs_dr = lib_functions_dr(lib)
    mpol = master_polarity(netv, phase_rst)
    inst_cells = sorted((i for i in latch_en if re.match(r"L_data_path_inst_\d+$", i)), key=lambda i: int(i.rsplit("_", 1)[1]))
    inst_bits = [int(i.rsplit("_", 1)[1]) for i in inst_cells]
    W = 1 << len(inst_cells)
    ALL = (1 << W) - 1
    Xv = DR(ALL, ALL)
    unclocked = {c: Xv for c in ("clk", "clk_n", "clk_2", "clk_sel")}   # clock-derived nets never count as fixed
    master_pins = {b: latch_pins(netv, f"L_sequencer_l_phase_next_output_port_{b}") for b in range(3)}

    # Every net's value in every phase, over all instruction words at once (bit w of a value: instruction word w).
    #  vals[k]:  the second half of phase k, everything settled;
    #  after[k]: just after the early-decoded controls switch at the start of phase k (the master still k);
    #  mid[k]:   while the phase master switches (second half): the controls settled, the master either value.
    vals, after, mid, sel_v, master_v = {}, {}, {}, {}, {}
    driver = {}
    for k in range(6):
        # first-half latches (early decode) hold, in phase k, what their D was with the phase master at k (phase
        # register unknown, to cover their open window). In phase 0 that was decoded from the previous instruction:
        # only what is the same for every instruction word counts there.
        _, sv, _ = constant_nets(netv, funcs_dr, phase_rst, None, inst_cells, master=k, mpol=mpol)
        seed, sel_v[k] = {}, {}
        for i in groups.get(SEL, []):
            pins = latch_pins(netv, i)
            v = sv.get(pins["D"])
            if v is None or (k == 0 and v.one and v.zero): continue
            sel_v[k][i] = v
            if "Q" in pins: seed[pins["Q"]] = v
            if "QN" in pins: seed[pins["QN"]] = ~v
        # the phase master in the second half of phase k holds what its D computes in phase k (the next phase, which
        # after phase 2 depends on the instruction); its switching is timed separately below
        _, v1, _ = constant_nets(netv, funcs_dr, phase_rst, k, inst_cells, seed=seed)
        mseed, master_v[k] = {}, {}
        for bit in range(3):
            d = v1.get(master_pins[bit]["D"])
            if d is None: continue
            master_v[k][bit] = d
            if "Q" in master_pins[bit]: mseed[master_pins[bit]["Q"]] = d
            if "QN" in master_pins[bit]: mseed[master_pins[bit]["QN"]] = ~d
        _, vals[k], driver = constant_nets(netv, funcs_dr, phase_rst, k, inst_cells, seed={**seed, **mseed})
        _, after[k], _ = constant_nets(netv, funcs_dr, phase_rst, k, inst_cells, master=k, mpol=mpol, seed={**seed, **unclocked})
        _, mid[k], _ = constant_nets(netv, funcs_dr, phase_rst, k, inst_cells, seed={**seed, **unclocked})

    def fixed(val, mask):
        """nets driven by gates that hold one value for every instruction word in mask"""
        out = {}
        for n, v in val.items():
            if n not in driver or driver[n].startswith("L_"): continue
            if not v.one & mask: out[n] = (0, driver[n])
            elif not v.zero & mask: out[n] = (1, driver[n])
        return out
    def const_in(v, mask):
        return 0 if not v.one & mask else 1 if not v.zero & mask else None

    # Instruction classes: the instruction words that agree, in phases 1 to 5, on which latch groups can open and on
    # whether phase 3 follows phase 2. Phase 0 belongs to no class: it fetches the next instruction, and its early-
    # decoded controls come from the previous one.
    feats = [master_v[2][b] for b in sorted(master_v[2])]
    feats += [vals[k][en] for k in range(1, 6) for en in sorted({base_of(g) for g in groups}) if en in vals[k] and en not in FIRST_HALF]
    classes = [ALL]
    for d in feats:
        one_only, zero_only, both = d.one & ~d.zero & ALL, d.zero & ~d.one & ALL, d.one & d.zero & ALL
        classes = [p for m in classes for p in (m & one_only, m & zero_only, m & both) if p]
    classes.sort(key=lambda m: m & -m)
    try:
        sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "rtl"))
        from disasm import disasm_inst
    except Exception:
        disasm_inst = lambda w: ""
    def word(w):
        return sum(((w >> j) & 1) << b for j, b in enumerate(inst_bits))
    def label(mask):
        lo, hi = (mask & -mask).bit_length() - 1, mask.bit_length() - 1
        ex = [f"{word(w):#06x} {disasm_inst(word(w)).lower()}" for w in dict.fromkeys((lo, hi))]
        return f"{bin(mask).count('1')} words, e.g. {'; '.join(ex)}"
    cls = []
    for ci, mask in enumerate(classes):
        nxt = set()                     # the phase after phase 2
        for v in (3, 4):
            m = mask
            for bit, d in master_v[2].items():
                m &= d.one if ((v >> bit) & 1) ^ mpol[bit] else d.zero
            if m: nxt.add(v)
        pred = {0: [5], 1: [0], 2: [1], 3: [2] if 3 in nxt else [],
                4: ([3] if 3 in nxt else []) + ([2] if 4 in nxt else []), 5: [4]}
        live = {0, 1, 2, 4, 5} | ({3} if 3 in nxt else set())
        ph = {}
        for g in groups:
            ph[g] = {k for k in phases.get(g, set()) if k in live and
                     (k == 0 or base_of(g) not in vals[k] or vals[k][base_of(g)].one & mask)}
            if g in overrides:
                ph[g] = overrides[g] & live
        cls.append({"mask": mask, "pred": pred, "ph": ph, "name": f"c{ci}"})
    print(f"  {len(cls)} instruction classes")

    # path delays per phase and class: (dest endpoint, source group) -> (required, delay from the source's closing edge)
    keys = [(None, 0)] + [(ci, k) for ci in range(len(cls)) for k in range(1, 6) if cls[ci]["pred"][k]]
    cache, files = {}, {}
    def sta(ca, srcs, fn):
        key = (tuple(ca), tuple(srcs))
        if key not in cache:
            cache[key] = (parse(run(base + "\n".join(ca) + "\n" + reports(srcs), os.path.join(wd, fn))), fn)
        return cache[key]
    def phase_ca(k):
        ca = []
        for bit, pns in q_pins.items():
            b = ((k >> bit) & 1) ^ (1 - ((phase_rst >> bit) & 1))
            for pn in pns:
                ca.append(f"set_case_analysis {b if pn == 'Q' else 1 - b} [get_pins L_sequencer_phase_{bit}/{pn}]")
        return ca
    def latch_ca(k, mask):              # early-decoded controls and the phase master, where constant in the class
        ca = []
        for i, v in sorted(sel_v[k].items()):
            b = const_in(v, mask)
            if b is None: continue
            pins = latch_pins(netv, i)
            ca += [f"set_case_analysis {vv} [get_pins {i}/{pn}]" for pn, vv in (("Q", b), ("QN", 1 - b)) if pn in pins]
        for bit, d in sorted(master_v[k].items()):
            b = const_in(d, mask)
            if b is None: continue
            ca += [f"set_case_analysis {vv} [get_pins L_sequencer_l_phase_next_output_port_{bit}/{pn}]"
                   for pn, vv in (("Q", b), ("QN", 1 - b)) if pn in master_pins[bit]]
        return ca
    # The I/O page decode: the address latch (bus_a) passes the address through in phases 0 and 2, and the on-chip
    # registers are selected by a 13-input AND of address bits 15..3. An address that settles late (e.g. the ALU still
    # rippling) can't flip it unless it is in page -1 or crosses into it, which needs execution from I/O space in
    # phase 0; reads of on-chip registers in phase 2 flip it, but with the address the latch opens with. So paths
    # through the decode are launched when the latch opens, the others when the address arrives.
    bus_a_grp = inst2grp.get("L_data_path_bus_a_0")
    io_ca = []
    for bit in (15, 14):
        pins = latch_pins(netv, f"L_data_path_bus_a_{bit}") if f"LATCH L_data_path_bus_a_{bit} " in netv else {}
        pn = next((q for q in ("Q", "QN") if pins.get(q) == f"bus_a[{bit}]"), None)
        if pn is None:
            io_ca = []
            print("  note: bus_a outputs not found on the address latches; I/O decode paths timed from the address")
            break
        other = "QN" if pn == "Q" else "Q"
        io_ca.append([f"set_case_analysis 0 [get_pins L_data_path_bus_a_{bit}/{pn}]"] +
                     ([f"set_case_analysis 1 [get_pins L_data_path_bus_a_{bit}/{other}]"] if other in pins else []))
    per_phase, switch, per_phase_noio = {}, {}, {}
    for ci, k in keys:
        mask = ALL if ci is None else cls[ci]["mask"]
        sfx = "" if ci is None else f"_c{ci}"
        consts = fixed(vals[k], mask)
        ca = phase_ca(k) + latch_ca(k, mask) + [f"set_case_analysis {v} [get_pins {drv}]" for n, (v, drv) in sorted(consts.items())]
        per_phase[(ci, k)], files[(ci, k)] = sta(ca, [g for g in groups if g != phase_grp], f"setup_phase_{k}{sfx}.tcl")
        if io_ca and bus_a_grp in groups and k in (phases if ci is None else cls[ci]["ph"]).get(bus_a_grp, set()):
            # the address latch open: its paths other than through the I/O page decode (an address bit held at 0
            # blocks the 13-input AND); two bits in turn, so every other path from either is still seen
            d = {}
            for j, bca in enumerate(io_ca):
                r, _ = sta(ca + bca, [bus_a_grp], f"setup_phase_{k}{sfx}_noio{j}.tcl")
                for key, v in r.items():
                    if key not in d or v[1] > d[key][1]: d[key] = v
            per_phase_noio[(ci, k)] = d
        # switching sources: a net counts as fixed only if it holds the same constant on both sides of the edge (the
        # previous phase's final state and the state just after the switch; for the master, before and after it opens)
        pred = PRED if ci is None else cls[ci]["pred"]
        sw = {}
        for g, now, before in ((SEL, after[k], [vals[j] for j in pred[k]]), (master_grp, mid[k], [vals[k]])):
            if g not in groups: continue
            bf = [fixed(b, ALL if k == 0 else mask) for b in before]
            fx = {n: (v, drv) for n, (v, drv) in fixed(now, mask).items() if all(b.get(n, (None,))[0] == v for b in bf)}
            ca = [f"set_case_analysis {v} [get_pins {drv}]" for n, (v, drv) in sorted(fx.items())]
            tag = "sel" if g == SEL else "master"
            r, files[(ci, k, tag)] = sta(ca, [g], f"setup_phase_{k}{sfx}_sw_{tag}.tcl")
            sw.update(r)
        switch[(ci, k)] = sw
    print(f"  {len(cache)} distinct OpenSTA runs for {len(keys)} (class, phase) pairs")
    endpoints = sorted({ep for ep, _ in flat})
    req = {ep: rq for (ep, _), (rq, _) in flat.items()}

    def ph_of(ci, g):                   # phases group g loads in, in class ci (None, "any": over all instructions)
        return (phases if ci in (None, "any") else cls[ci]["ph"]).get(g, set())
    def phases_back(ci, k, g):
        """smallest n >= 1 such that g loads in the phase n steps before phase k of class ci (before phase 0: the
        previous instruction, of any class)"""
        front, n = {(k, ci)}, 0
        while front and n < 12:
            n += 1
            nf = set()
            for q, cc in front:
                if q == 0 or cc == "any":
                    nf |= {(p, "any") for p in PRED[q]}
                else:
                    nf |= {(p, None if p == 0 else cc) for p in cls[cc]["pred"][q]}
            front = nf
            if any(q in ph_of(cc, g) for q, cc in front):
                return n
        return None

    # arrival at every endpoint in every phase (and class) in which its latch is enabled
    def close_abs(g, k=None):           # latest closing in the frame of the phase it is open in
        if g == SEL: return sel_lat("close_max", src["clk"]["fall"])
        if k in EARLY_OPEN.get(g, ()): return P + lat[bit2probe.get(g, g)]["early_close_max"]
        return P + lat_src[g]
    memo, busy, loops = {}, set(), []
    def d_arrival(g, ci, k):            # latest data arrival at any D of group g in phase k, and its source chain
        key = (g, ci, k)
        if key in memo: return memo[key]
        if key in busy:
            loops.append(key)
            return (-INF, [])
        busy.add(key)
        best = (-INF, [])
        for i in groups[g]:
            a = arrival(i, ci, k)
            if a[0] > best[0]: best = a
        busy.discard(key)
        memo[key] = best
        return best
    ep_memo = {}
    def arrival(ep, ci, k):
        """latest data arrival at ep while its latch is open in phase k of class ci, after the clk rise that starts
        phase k"""
        if inst2grp[ep] != SEL:
            return arrival_core(ep, ci, k)
        if (ep, ci, k) in ep_memo: return ep_memo[(ep, ci, k)]
        best = (-INF, [])
        # a first-half latch takes what was computed in the previous phase (before phase 0: of any instruction)
        srcs = [(c2, 5) for c2 in range(len(cls))] if k == 0 else [(None if j == 0 else ci, j) for j in cls[ci]["pred"][k]]
        for c2, j in srcs:
            a, chain = arrival_core(ep, c2, j)
            if a - P > best[0]: best = (a - P, chain)
        ep_memo[(ep, ci, k)] = best
        return best
    def arrival_core(ep, ci, k):
        if ("c", ep, ci, k) in ep_memo: return ep_memo[("c", ep, ci, k)]
        best = (-INF, [])
        for (e, s_), (rq, arr) in flat.items():          # phase register and inputs: as in pass 2
            if e == ep and s_ in (phase_grp, "@inputs") and arr > best[0]:
                best = (arr, [names.get(s_, s_)])
            if e == ep and s_ == master_grp:             # the phase master switching when it opens
                if (e, s_) not in switch[(ci, k)]: continue
                arr = switch[(ci, k)][(e, s_)][1]
                da, chain = d_arrival(master_grp, ci, k)
                da = min(da, close_abs(master_grp))
                a = max(opening(master_grp), da) + arr - lat_src[master_grp]
                if a > best[0]: best = (a, [names[master_grp] + "^"] + (chain if da > opening(master_grp) else []))
            if e == ep and s_ == SEL:                    # early-decoded controls switching at the start of the phase
                if (e, s_) not in switch[(ci, k)]: continue
                arr = switch[(ci, k)][(e, s_)][1]
                da, chain = d_arrival(SEL, ci, k)
                da = min(da, close_abs(SEL))
                a = max(0.0, da) + arr
                if a > best[0]: best = (a, [names[SEL] + "^"] + (chain if da > 0 else []))
        for (e, s_), (rq, arr) in per_phase[(ci, k)].items():
            if e != ep: continue
            delay = arr - lat_src[s_]
            if k in ph_of(ci, s_):                       # open in the same phase: flow-through
                da, chain = d_arrival(s_, ci, k)
                da = min(da, close_abs(s_, k))           # later than its closing: that latch fails, reported there
                start = max(opening(s_, k), da)
                a = (start + delay, [f"{names[s_]}*"] + (chain if da > opening(s_, k) else []))
                if s_ == bus_a_grp and (ci, k) in per_phase_noio:
                    # through the I/O page decode: from the latch opening; other paths: from the address arrival
                    a = (opening(s_, k) + delay, [f"{names[s_]}*"])
                    if (e, s_) in per_phase_noio[(ci, k)]:
                        late = start + per_phase_noio[(ci, k)][(e, s_)][1] - lat_src[s_]
                        if late > a[0]: a = (late, [f"{names[s_]}*"] + (chain if da > opening(s_, k) else []))
            else:
                n = phases_back(ci, k, s_)
                if n is None: continue
                a = (lat_src[s_] - (n - 1) * P + delay, [f"{names[s_]}-{n}"])
            if a[0] > best[0]: best = a
        ep_memo[("c", ep, ci, k)] = best
        return best

    out = ["Phase-aware setup at period %.0f ns: worst slack per register and phase (pass 2 in brackets), over all" % P,
           "instruction classes (the class of the worst case shown; phase 0 is common to all instructions).",
           "Source chain: en_X-n = loaded n phases earlier, en_X* = open in the same phase (flow-through),",
           "en_0s^ = early-decoded ALU controls switching at the start of the phase, en_1^ = the phase master switching.", ""]
    rows = []
    sel_rows = []
    def cname(ci): return "-" if ci is None else cls[ci]["name"]
    for ep in endpoints:
        g = inst2grp[ep]
        if g == phase_grp: continue
        if g == SEL:                    # settles by the clk rise: a flop; until clk falls: flows through, still works
            for ci, k in keys:
                a, chain = arrival(ep, ci, k)
                if a == -INF: continue
                sel_rows.append((req[ep] - P - a, req[ep] - P + close_abs(SEL) - sel_lat("fall_max", 0.0) - a, ep, k, chain, ci))
            continue
        p2 = min(rq - arr for (e, s_), (rq, arr) in flat.items() if e == ep)
        for ci, k in keys:
            if k not in ph_of(ci, g): continue
            a, chain = arrival(ep, ci, k)
            if a == -INF: continue
            rows.append((req[ep] - a, ep, k, p2, chain, ci))
    def reg(ep): return re.sub(r"_\d+$", "", ep)
    worst = {}
    for slack, ep, k, p2, chain, ci in rows:
        key = (reg(ep), k)
        if key not in worst or slack < worst[key][0]:
            worst[key] = (slack, ep, p2, chain, ci)
    p2reg = {}
    for slack, ep, k, p2, chain, ci in rows:
        p2reg[reg(ep)] = min(p2reg.get(reg(ep), INF), p2)
    shown = set()
    out.append(f"{'register':40s} phase class   slack  (pass 2)  source chain")
    for (rg, k), (slack, ep, p2, chain, ci) in sorted(worst.items(), key=lambda kv: kv[1][0]):
        if slack > 150: continue
        shown.add(ci)
        out.append(f"{rg:40s} {k:5d} {cname(ci):>5s} {slack:7.1f}  ({p2reg[rg]:6.1f})  {' <- '.join(chain)}")
    out.append(f"(registers and phases with more than 150 ns of slack not shown)")
    if sel_rows:
        out.append("")
        out.append("Latches on clk (first half of the phase), fed from the previous phase: margin before the clk rise")
        out.append("(negative: the latch passes its data through late), and before clk falls (negative: fails):")
        worst_sel = {}
        for s1, s2, ep, k, chain, ci in sel_rows:
            if ep not in worst_sel or s1 < worst_sel[ep][0]: worst_sel[ep] = (s1, s2, k, chain, ci)
        for ep, (s1, s2, k, chain, ci) in sorted(worst_sel.items(), key=lambda kv: kv[1][0])[:12]:
            shown.add(ci)
            out.append(f"  {ep:40s} phase {k} {cname(ci):>5s} {s1:7.1f} {s2:7.1f}  {' <- '.join(chain)}")
    if loops:
        out.append("")
        out.append("Flow-through loops (a latch reaching itself through latches open in the same phase):")
        by = {}
        for g, ci, k in set(loops):
            by.setdefault((names.get(g, g), k), set()).add(ci)
        for (gn, k), cis in sorted(by.items()):
            if k == 0 or len(cis) == len(cls):
                out.append(f"  {gn} in phase {k}" + ("" if k == 0 else ", every class"))
            else:
                shown.update(cis)
                out.append(f"  {gn} in phase {k}, classes {' '.join(cname(c) for c in sorted(cis))}")
    out.append("")
    out.append(f"Instruction classes ({len(cls)}; those above):")
    for ci in sorted(c for c in shown if c is not None):
        c = cls[ci]
        seq = "0 1 2 3 4 5" if c["pred"][3] and 2 not in c["pred"][4] else "0 1 2 4 5" if not c["pred"][3] else "0 1 2 (3) 4 5"
        out.append(f"  {c['name']:>4s}: phases {seq}; {label(c['mask'])}")
    ws = min(r_[0] for r_ in rows)
    out.append("")
    out.append(f"Worst phase-aware setup slack: {ws:.1f} ns (pass 2: {min(p2reg.values()):.1f} ns)")
    if "--paths" in sys.argv:
        out.append("")
        for (rg, k), (slack, ep, p2, chain, ci) in sorted(worst.items(), key=lambda kv: kv[1][0]):
            if slack >= 0: continue
            sg = rev.get(re.sub(r"[*^]$|-\d+$", "", chain[0]), chain[0]) if chain else None
            if sg is None: continue
            frm = "[all_inputs]" if sg == "@inputs" else f"[get_cells {{{' '.join(groups[sg])}}}]"
            if chain[0].endswith("^"):                   # a switching source: the run with the cross-edge constants
                f_ = files[(ci, k, "sel" if sg == SEL else "master")]
            else:
                f_ = files[(ci, k)] if sg != phase_grp else "setup_phase_p2.tcl"
            t = open(os.path.join(wd, f_)).read()
            t = t[:t.index('puts "FROM')]
            t += f"report_checks -path_delay max -from {frm} -to [get_pins {ep}/D] -digits 1\n"
            r = run(t, os.path.join(wd, "setup_phase_path.tcl"))
            body = r[r.find("Startpoint"):r.find("data arrival time")]
            out.append(f"== {rg} in phase {k}, class {cname(ci)}: slack {slack:.1f}, chain {' <- '.join(chain)}")
            for line in body.splitlines():
                f_ = line.split()
                if len(f_) >= 4 and re.match(r"[-\d.]+$", f_[0]) and re.match(r"[-\d.]+$", f_[1]) and f_[2] in "^v":
                    out.append(f"     {f_[1]:>7s} {f_[0]:>6s}  {f_[3]} {' '.join(f_[4:])}")
    txt = "\n".join(out)
    open(os.path.join(wd, "setup_phase.txt"), "w").write(txt + "\n")
    print(txt)

if __name__ == "__main__":
    main()
