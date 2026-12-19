#!/usr/bin/python3
"""
Two-pass OpenSTA run on the option-C netlist.

usage: sta_run.py LIB WORKDIR [PERIOD_NS]
  WORKDIR has cpu_c.v, cpu_c_probe.v, en_probes.json (post.py).
  CLOCK_GEN (default LIB's folder/clock_gen.json, from clockgen.py) describes the clock generator; CLK_PHASE
  (default sys_clk1_ef, the follower on sys_clk1) names the output that drives clk, CLK_N_PHASE (default sys_clk5_ef) the one that drives clk_n, CLK_2_PHASE (default sys_clk2_ef) clk_2;
  clock nets driven by the same output (clk and clk_sel) load it together. The generator sets the period (unless PERIOD_NS is
  given), the high time and the rise/fall slews on clk, all at the load the clk net puts on it. Without the
  file, clk is an ideal 50 % clock with zero slew.
  MEM_READ (default 400) is the memory's read time in ns: read data (bus_d_in) arrives at the latest that long after
  the clk rise that starts the read phase (setup). For hold the data may change right at that rise (0 ns hold).

Latch cells: EN->Q depends on the load on QN as well (Q is driven from QN inside the board). The library has LATCH
(QN at a nominal load) and LATCH_QN<b> variants; every latch instance is swapped (replace_cell) to the smallest variant
whose QN load covers the one in the netlist. The choices are in WORKDIR/latch_qn.json.

Pass 1: clocks clk and clk_n on their ports (propagated). Report when every latch enable net (probe port) falls,
        i.e. when that latch closes: through clk_n for enables gated by it, else through clk. For gated enables
        also report when the decode in front of the gate settles, which must be before clk_n rises.
Pass 2: one ideal clock per enable net, on its LATCH EN pins, rising at the pass-1 closing time (max).
        A latch counts as capturing and launching at that edge (see libgen.py). Inputs arrive and outputs
        are required at the clk rising edge (virtual clock vclk). rst and interrupts are asynchronous.
        Paths from the instruction register (inst, loaded in phase 0 and held for the instruction) get as many
        periods as the phase-aware checks count (multicycle; hold unchanged): to each latch group, the phases from
        the end of phase 0 to the first of the group's phases in which its D depends on inst, with the phase
        register held at that phase (phase 3 skipped: 1, 2, 3, 3, 4 for phases 1-5, 5 for the next phase 0).
"""
import sys, os, re, json, subprocess

STA = "/opt/asic_tools/opensta/bin/sta"
lib, wd = sys.argv[1], sys.argv[2]
cg_file = os.environ.get("CLOCK_GEN", os.path.join(os.path.dirname(os.path.abspath(lib)), "clock_gen.json"))
cg = json.load(open(cg_file)) if os.path.exists(cg_file) else None
MEM_READ = float(os.environ.get("MEM_READ", 400))
P = float(sys.argv[3]) if len(sys.argv) > 3 else (cg["period"] if cg else 1000.0)

def run(tcl, name):
    fn = os.path.join(wd, name + ".tcl")
    open(fn, "w").write(tcl + "\nexit\n")
    r = subprocess.run([STA, "-no_init", "-exit", fn], capture_output=True, text=True)
    open(os.path.join(wd, name + ".log"), "w").write(r.stdout + r.stderr)
    return r.stdout + r.stderr

def interp(xs, ys, x):
    if x <= xs[0]: return ys[0] + (ys[1] - ys[0]) * (x - xs[0]) / (xs[1] - xs[0])
    for k in range(1, len(xs)):
        if x <= xs[k] or k == len(xs) - 1:
            return ys[k - 1] + (ys[k] - ys[k - 1]) * (x - xs[k - 1]) / (xs[k] - xs[k - 1])

probes = json.load(open(os.path.join(wd, "en_probes.json")))      # port name -> bit id
# ---------------- latch variants by QN load ----------------
libtxt = open(lib).read()
qn_cells = sorted((int(b), c) for b, c in re.findall(r"EN->Q timed with QN loaded (\d+) pF\.\n[^\n]*\*/\n\s*cell \((\w+)\)", libtxt))
replace = []
if len(qn_cells) > 1:
    netv0 = open(os.path.join(wd, "cpu_c.v")).read()
    qn = {i: dict(re.findall(r"\.(\w+)\(([^)]*)\)", c)).get("QN") for i, c in re.findall(r"^\s*LATCH (\S+) \((.*?)\);", netv0, re.M)}
    out = run(f"read_liberty {lib}\nread_verilog {wd}/cpu_c.v\nlink_design Cpu\n" +
              "\n".join(f'puts "QN {i}"\nreport_net -digits 2 {n}' for i, n in qn.items() if n), "latch_qn")
    choice = {i: (qn_cells[0][1], 0.0) for i, n in qn.items() if not n}    # QN unconnected
    for i, body in re.findall(r"QN (\S+)\n(.*?)(?=QN |\Z)", out, re.S):
        c = float(re.search(r"Total capacitance:\s*([\d.]+)", body).group(1))
        cell = next((cl for b, cl in qn_cells if c <= b), qn_cells[-1][1])
        if c > qn_cells[-1][0]:
            print(f"warning: {i} QN drives {c:.0f} pF, above the largest characterized {qn_cells[-1][0]} pF: Q is slower than timed")
        choice[i] = (cell, c)
    json.dump({i: {"cell": cl, "qn_pf": round(c, 1)} for i, (cl, c) in sorted(choice.items())},
              open(os.path.join(wd, "latch_qn.json"), "w"), indent=1)
    replace = [f"replace_cell {i} {cl}" for i, (cl, c) in sorted(choice.items()) if cl != "LATCH"]
# ---------------- clock sources ----------------
# clk rises at 0. clk_n, if the design has it, is placed relative to clk as the generator makes them.
netv = open(os.path.join(wd, "cpu_c.v")).read()
has_clk_n = re.search(r"^\s*input\s+clk_n\s*;", netv, re.M) is not None
clocks = {"clk": os.environ.get("CLK_PHASE", "sys_clk1_ef")}      # every clock through a follower
if has_clk_n:
    clocks["clk_n"] = os.environ.get("CLK_N_PHASE", "sys_clk5_ef")   # through a follower: it drives every gated enable
if re.search(r"^\s*input\s+clk_2\s*;", netv, re.M):
    clocks["clk_2"] = os.environ.get("CLK_2_PHASE", "sys_clk2_ef")
if re.search(r"^\s*input\s+clk_sel\s*;", netv, re.M):  # the early-decoded controls' enable: a follower on clk's output
    clocks["clk_sel"] = os.environ.get("CLK_SEL_PHASE", "sys_clk1_ef")
FIRST_HALF_CLOCKS = {"clk", "clk_sel"}  # latches on these load in the first half of the phase
clk_sdc, src = [], {}
loads = {}
if cg:
    out = run(f"read_liberty {lib}\nread_verilog {wd}/cpu_c.v\nlink_design Cpu\n" +
              "\n".join(f'puts "NET {c}"\nreport_net -digits 2 {c}' for c in clocks), "clknet")
    for c, body in re.findall(r"NET (\S+)\n(.*?)(?=NET |\Z)", out, re.S):
        loads[c] = float(re.search(r"Total capacitance:\s*([\d.]+)", body).group(1))
# ---------------- latch boards: the EN and S load of their unused bits ----------------
# Each LATCH pin carries an eighth of the board's EN and S load (libgen.py). The bits are packed onto boards by
# (EN, S) group, so a group's last board may have unused bits; they still load EN and S. Their share goes on the net:
# a set_load on the enable nets (on the probe ports in pass 1), and onto the generator's load for a clock port.
bl = re.search(r"Board loads: EN ([\d.]+) pF, S ([\d.]+) pF", libtxt)
board_en, board_s = (float(bl.group(1)), float(bl.group(2))) if bl else (0.0, 0.0)
group_bits = {}
for conns in re.findall(r"^\s*LATCH\w* \S+ \((.*?)\);", netv, re.M):
    pin = dict(re.findall(r"\.(\w+)\(([^)]*)\)", conns))
    group_bits[(pin["EN"], pin.get("S", "1'b0"))] = group_bits.get((pin["EN"], pin.get("S", "1'b0")), 0) + 1
extra_load = {}
for (en, sn), n in sorted(group_bits.items()):
    unused = -n % 8
    if unused:
        extra_load[en] = extra_load.get(en, 0.0) + unused * board_en / 8
        if not sn.startswith("1'b"):
            extra_load[sn] = extra_load.get(sn, 0.0) + unused * board_s / 8
ports_in = set(re.findall(r"^\s*input\s+(?:\[[^]]*\]\s*)?(\w+)\s*;", netv, re.M))
ports_out = set(re.findall(r"^\s*output\s+(?:\[[^]]*\]\s*)?(\w+)\s*;", netv, re.M))
net2probe = {(b if isinstance(b, str) else f"n{b}"): p for p, b in probes.items()}
def board_loads(probe_netlist):
    """set_load lines for the unused bits' EN and S load (input ports have an ideal driver: nothing to add)"""
    lines = []
    for net, c in sorted(extra_load.items()):
        if net in ports_in:
            continue
        name = net2probe.get(net, net) if probe_netlist else net
        obj = "ports" if (name in ports_out or (probe_netlist and name in probes)) else "nets"
        lines.append(f"set_load {c:.2f} [get_{obj} {name}]")
    return lines
for net, c in sorted(extra_load.items()):
    print(f"latch boards: {c:.1f} pF of unused bits on {net}" + (" (generator load)" if net in clocks else
                                                                   " (ideal input port)" if net in ports_in else ""))
for c in clocks:
    if c in loads and c in extra_load:
        loads[c] += extra_load[c]
# clock nets on the same generator output (clk and clk_sel both on sys_clk1_ef) load it together
if loads:
    shared = {c: sum(loads[o] for o, p in clocks.items() if p == ph) for c, ph in clocks.items()}
    for c in clocks:
        if shared[c] != loads[c]:
            print(f"{c}: {clocks[c]} also drives {', '.join(o for o, p in clocks.items() if p == clocks[c] and o != c)}: "
                  f"{loads[c]:.0f} pF of its own, {shared[c]:.0f} pF in all")
    loads = shared
ref = None
for c, ph in clocks.items():
    if cg:
        d = {k: interp(cg["loads_pf"], v, loads[c]) for k, v in cg["phases"][ph].items()}
        scale = P / cg["period"]                 # edges scale with the crystal if PERIOD_NS is given
        if ref is None: ref = d["rise"]
        r = ((d["rise"] - ref) * scale) % P
        f = r + (d["fall"] - d["rise"]) * scale
        rs, fs = d["rise_slew"], d["fall_slew"]
    else:
        ph = "ideal"
        r, f = {"clk": (0.0, P / 2), "clk_n": (P / 2, P), "clk_2": (P / 8, P * 5 / 8), "clk_sel": (0.0, P / 2)}[c]
        rs = fs = 0.0
    assert f < P + 1e-6, f"{c}: falling edge {f:.1f} past the period; rotate the waveform"
    clk_sdc += [f"create_clock -name {c} -period {P} -waveform {{{r:.2f} {f:.2f}}} [get_ports {c}]",
                f"set_input_transition -rise {rs:.2f} [get_ports {c}]",
                f"set_input_transition -fall {fs:.2f} [get_ports {c}]"]
    src[c] = {"phase": ph, "load_pf": loads.get(c, 0.0), "period": P, "rise": r, "fall": f, "high": f - r,
              "rise_slew": rs, "fall_slew": fs}
    print(f"{c} = {ph}{' of ' + cg['source'] if cg else ''} into {loads.get(c, 0.0):.1f} pF: period {P:.1f} ns, "
          f"rises {r:.1f} falls {f:.1f} ns, slew rise {rs:.1f} fall {fs:.1f} ns")
json.dump(src, open(os.path.join(wd, "clk_source.json"), "w"), indent=1)
clock_ports = " ".join(clocks)
# The RTL has a loop through the MMU's access-violation flag: writing the MMU register (bus_wr & clk_n) clears the flag,
# and the flag (av) gates bus_wr. STA has to cut it somewhere; cut it at the RS flops (whose set/clear arcs OpenSTA
# doesn't time by default anyway), so that it doesn't pick an arc on the clk_n path.
rsl = re.findall(r"^\s*RSL (\S+) ", netv, re.M)
loop_cuts = [f"set_disable_timing [get_cells {{{' '.join(rsl)}}}]"] if rsl else []

# ---------------- pass 1 ----------------
# For each enable net (probe port): when it closes (its falling edge), through clk_n for enables gated by it, else
# through the decode of the phase register. For gated enables also when the decode in front of the gate has settled
# after the phase change, which must be before clk_n rises and opens the gate.
t = [f"read_liberty {lib}", f"read_verilog {wd}/cpu_c_probe.v", "link_design Cpu"] + replace + board_loads(True) + clk_sdc + [
     "set_propagated_clock [all_clocks]",
     f"set_input_delay 0 -clock clk [delete_from_list [all_inputs] [get_ports {{{clock_ports}}}]]",
     f"set_input_delay -max {MEM_READ} -clock clk [get_ports bus_d_in*]",
     "set_output_delay 0 -clock clk [all_outputs]",
     "set_false_path -from [get_ports {rst interrupts*}]"]
# Pass 1 only needs paths launched by the phase register and the clock paths through the enable gating. The other
# latches' enables and the RS flops are disconnected: through them the clock network has loops (e.g. the MMU control
# register's output feeds av, which gates bus_wr, its own enable), and STA would cut those at arbitrary arcs, possibly
# on the clk_n path.
probe_v = open(os.path.join(wd, "cpu_c_probe.v")).read()
cut = []
first_half, first_half_q = [], []       # latches on a first-half clock port (no loops through them), their outputs
for inst, pins in re.findall(r"^\s*LATCH (\S+) \((.*?)\);", probe_v, re.M):
    en = re.search(r'[.]EN[(]([^)]*)[)]', pins).group(1)
    if en in FIRST_HALF_CLOCKS and not inst.startswith("L_sequencer_phase_"):
        first_half_q += [f"{inst}/{q}" for q in ("Q", "QN") if f".{q}(" in pins]
        first_half.append(inst)
    elif not inst.startswith("L_sequencer_phase_"):
        cut.append(f"disconnect_pin {re.search(r'[.]EN[(]([^)]*)[)]', pins).group(1)} {inst}/EN")
for inst, pins in re.findall(r"^\s*RSL (\S+) \((.*?)\);", probe_v, re.M):
    for pin in ("R", "S"):
        cut.append(f"disconnect_pin {re.search(rf'[.]{pin}[(]([^)]*)[)]', pins).group(1)} {inst}/{pin}")
t[3:3] = cut
phase_regs = "[get_cells L_sequencer_phase_*]"      # the phase register: everything decoded from it changes after clk rises
for p in probes:
    for mm in ("max", "min"):
        if has_clk_n:
            t.append(f'puts "PROBE {p} close_clk_n {mm}"')
            t.append(f"report_checks -from [get_ports clk_n] -fall_to [get_ports {p}] -path_delay {mm} -format end")
        t.append(f'puts "PROBE {p} close_phase {mm}"')
        t.append(f"report_checks -from {phase_regs} -fall_to [get_ports {p}] -path_delay {mm} -format end")
    for mm in ("max", "min"):           # enables buffered from clk (first-half latches): when they open and close
        t.append(f'puts "PROBE {p} close_clk {mm}"')
        t.append(f"report_checks -from [get_ports clk] -fall_to [get_ports {p}] -path_delay {mm} -format end")
        t.append(f'puts "PROBE {p} open_clk {mm}"')
        t.append(f"report_checks -from [get_ports clk] -rise_to [get_ports {p}] -path_delay {mm} -format end")
    for c in clocks:                    # when the enable opens: its rising edge through a clock port
        if c != "clk":
            t.append(f'puts "PROBE {p} open_{c} min"')
            t.append(f"report_checks -from [get_ports {c}] -rise_to [get_ports {p}] -path_delay min -format end")
    if first_half_q:                    # opened from the start of a phase through a first-half latch, and closed at
        for mm in ("max", "min"):       # the start of the next (l_pc in phase 1); the latches start the path
            for e, d in (("early_open", "rise"), ("early_close", "fall")):
                t.append(f'puts "PROBE {p} {e}_sel {mm}"')
                t.append(f"report_checks -from [get_cells {{{' '.join(first_half)}}}] "
                         f"-{d}_to [get_ports {p}] -path_delay {mm} -format end")
    t.append(f'puts "PROBE {p} settle max"')
    t.append(f"report_checks -from {phase_regs} -to [get_ports {p}] -path_delay max -format end")
out = run("\n".join(t), "pass1")
raw = {}
for blk in out.split("PROBE ")[1:]:
    head, body = blk.split("\n", 1)
    p, what, mm = head.split()
    m = re.search(r"^\S+ \(output\)\s+([-\d.]+)\s+([-\d.]+)\s+([-\d.]+)", body, re.M)
    if not m:
        m = re.search(rf"^{re.escape(p)}\s+([-\d.]+)\s+([-\d.]+)\s+([-\d.]+)", body, re.M)
    if m:
        req, arr, slack = map(float, m.groups())
        raw.setdefault(p, {})[f"{what}_{mm}"] = arr
# closing time relative to the clk rising edge that ends the phase
lat = {}
gated = {}
def early(v):                           # opened / closed through a first-half latch (measured above)
    r = {}
    for e in ("early_open", "early_close"):
        for mm in ("max", "min"):
            x = [v[k] for k in v if k.startswith(e + "_") and k.endswith("_" + mm)]
            if x: r[f"{e}_{mm}"] = (max if mm == "max" else min)(x)
    return r
for p, v in raw.items():
    if "close_clk_n_max" in v:          # gated: closes when clk_n falls, just before the end of the period
        gated[p] = True
        lat[p] = {"fall_max": v["close_clk_n_max"] - P, "fall_min": v["close_clk_n_min"] - P,
                  "settle": v.get("settle_max", float("nan"))}
        opens = [v[k] for k in v if k.startswith("open_") and k.endswith("_min")]
        # a path from a first-half latch (e.g. bus_a's early-decoded phase term, or av through bus_wr) only changes the
        # decode: the enable's last gate ANDs it with the clock term, which is low in the first half. It counts as the
        # decode settling (to be done before the clock term rises), not as the enable opening early.
        e = early(v)
        if "early_open_max" in e:
            lat[p]["settle"] = max(x for x in (lat[p]["settle"], e["early_open_max"], e.get("early_close_max", 0.0))
                                   if x == x)
            lat[p]["settle_first_half"] = max(e["early_open_max"], e.get("early_close_max", 0.0))
        if opens:
            lat[p]["rise_min"] = min(opens)  # absolute, after the clk rise that starts the phase
    elif "close_clk_max" in v:          # buffered clk: a first-half latch, timed like the phase register as a flop
        gated[p] = None                 # on its opening edge (pass 2); its closing is kept for the phase-aware checks
        lat[p] = {"first_half": True, "fall_max": v["open_clk_max"], "fall_min": v["open_clk_min"],
                  "rise_min": v["open_clk_min"], "rise_max": v["open_clk_max"],
                  "close_max": v["close_clk_max"], "close_min": v["close_clk_min"]}
    elif "early_close_max" in early(v):  # only through a first-half latch (l_pc): opens early in its phases and
        gated[p] = "early"              # closes early in the next one; pass 2 times it on that closing
        e = early(v)
        lat[p] = dict(e, fall_max=e["early_close_max"], fall_min=e["early_close_min"], rise_min=e["early_open_min"])
    else:                               # not gated: closes when its decode falls after the phase change
        gated[p] = False
        lat[p] = {"fall_max": v.get("close_phase_max", 0.0), "fall_min": v.get("close_phase_min", 0.0)}
print("enable nets: closing (fall) time relative to the clk rise that ends the phase, ns [min, max]")
if has_clk_n:
    print(f"  gated enables must have settled before their clock term opens them (clk_n rises at {src['clk_n']['rise']:.1f} ns)")
for p, v in sorted(lat.items(), key=lambda kv: -kv[1]["fall_max"]):
    extra = (f"   only through a first-half latch: opens {v['early_open_min']:.1f}-{v['early_open_max']:.1f}, "
             f"closes {v['early_close_min']:.1f}-{v['early_close_max']:.1f} into the next phase" if gated[p] == "early" else
             f"   decode settles {v['settle']:7.1f}, opens {v.get('rise_min', float('nan')):6.1f}, margin "
             f"{v.get('rise_min', src['clk_n']['rise']) - v['settle']:6.1f}" +
             (f" (through a first-half latch {v['settle_first_half']:.1f})" if "settle_first_half" in v else "") if gated[p]
             else f"   buffered clk: opens {v['rise_min']:.1f}-{v['rise_max']:.1f}, closes {v['close_min']:.1f}-{v['close_max']:.1f}"
             if gated[p] is None else "   NOT gated by clk_n")
    print(f"  {p:14s} {v['fall_min']:7.1f} {v['fall_max']:7.1f}{extra}")
json.dump(lat, open(os.path.join(wd, "en_latency.json"), "w"), indent=1)

# ---------------- pass 2 ----------------
net = open(os.path.join(wd, "cpu_c.v")).read()
groups = {}
for inst, en in re.findall(r"^\s*LATCH (\S+) \(.*?\.EN\(([^)]+)\)", net, re.M):
    groups.setdefault(en, []).append(inst)

def inst_multicycles():
    """set_multicycle_path lines for the paths from the instruction register (see the docstring), and a summary"""
    from hold_phase import enable_phases, phase_reset_value, init_phase, lib_functions, FIRST_HALF
    from setup_phase import constant_nets, lib_functions_dr
    sv = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "synth", "build", "Cpu.sv")
    if not os.path.exists(sv): return [], []
    init_phase(net)
    phase_rst = phase_reset_value(sv)
    phases, latch_en = enable_phases(net, lib_functions(lib), phase_rst)
    inst_cells = sorted((i for i in latch_en if re.match(r"L_data_path_inst_\d+$", i)), key=lambda i: int(i.rsplit("_", 1)[1]))
    if not inst_cells: return [], []
    inst_en = latch_en[inst_cells[0]]
    funcs_dr = lib_functions_dr(lib)
    cells = [(t_, dict(re.findall(r"\.(\w+)\(([^)]*)\)", p_))) for t_, i_, p_ in re.findall(r"^\s*(\w+) (\S+) \((.*?)\);", net, re.M)]
    fanout = {}                                  # net -> [(cell type, pins)] of the combinational cells it feeds
    for t_, pins in cells:
        if t_ not in funcs_dr: continue
        for pn, n in pins.items():
            if pn not in funcs_dr[t_]: fanout.setdefault(n, []).append((t_, pins))
    starts = set()
    for i in inst_cells:
        pins = dict(re.findall(r"\.(\w+)\(([^)]*)\)", re.search(rf"LATCH\w* {i} \((.*?)\);", net).group(1)))
        starts |= {pins[q] for q in ("Q", "QN") if q in pins}
    reach = {}
    for k in range(6):                           # nets that depend on inst in phase k (second half)
        const, _, _ = constant_nets(net, funcs_dr, phase_rst, k, inst_cells)
        seen, todo = set(starts), list(starts)
        while todo:
            n = todo.pop()
            for t_, pins in fanout.get(n, []):
                for out in funcs_dr[t_]:
                    o = pins.get(out)
                    if o and o not in seen and o not in const:
                        seen.add(o); todo.append(o)
        reach[k] = seen
    dist = {1: 1, 2: 2, 3: 3, 4: 3, 5: 4, 0: 5}
    lines, summary = [], []
    frm = "[get_cells {" + " ".join(inst_cells) + "}]"
    for en, insts in sorted(groups.items()):
        if en == inst_en or en in FIRST_HALF_CLOCKS or en == "clk_n" or not phases.get(en): continue
        d_nets = {re.search(rf"LATCH\w* {re.escape(i)} \(.*?\.D\(([^)]*)\)", net, re.S).group(1): i for i in insts}
        ks = [k for k in sorted(phases[en]) if any(d in reach[k] for d in d_nets)]
        to = "[get_pins {" + " ".join(i + "/D" for i in insts) + "}]"
        name = re.sub(r"_\d+$", "", sorted(insts)[0])
        if not ks:
            lines.append(f"set_false_path -setup -from {frm} -to {to}")
            summary.append(f"  {name:40s} phases {sorted(phases[en])}: never depends on inst (setup false path)")
            continue
        n = min(dist[k] for k in ks)
        if n > 1:
            lines += [f"set_multicycle_path -setup {n} -from {frm} -to {to}",
                      f"set_multicycle_path -hold {n - 1} -from {frm} -to {to}"]
        summary.append(f"  {name:40s} phases {sorted(phases[en])}, depends on inst in {ks}: {n} period{'s' if n > 1 else ''}")
    return lines, summary
mc_lines, mc_summary = inst_multicycles()
bit2probe = {(b if isinstance(b, str) else f"n{b}"): p for p, b in probes.items()}
clkinfo = []
t = [f"read_liberty {lib}", f"read_verilog {wd}/cpu_c.v", "link_design Cpu"] + replace + board_loads(False) + [
     f"create_clock -name vclk -period {P}"] + loop_cuts
for k, (en, insts) in enumerate(sorted(groups.items())):
    p = bit2probe.get(en, en)
    if p in clocks:                     # EN is a clock port: closes at that clock's falling edge
        # first-half latches are timed as flops on the opening edge, like the phase register on clk
        Lmax = Lmin = src[p]["rise"] if p in FIRST_HALF_CLOCKS else src[p]["fall"] - P
    else:
        Lmax = lat.get(p, {}).get("fall_max", 0.0)
        Lmin = lat.get(p, {}).get("fall_min", 0.0)
    if p not in lat and p not in clocks:
        print(f"  note: no enable timing for {en} ({p}); using 0")
    pins = " ".join(f"{i}/EN" for i in insts)
    t.append(f"create_clock -name en_{k} -period {P} -waveform {{0 {P / 2:.2f}}} [get_pins {{{pins}}}]")
    t.append(f"set_clock_latency -source -max {Lmax:.2f} [get_clocks en_{k}]")
    t.append(f"set_clock_latency -source -min {Lmin:.2f} [get_clocks en_{k}]")
    clkinfo.append((f"en_{k}", p, len(insts), Lmin, Lmax))
t += [f"set_input_delay 0 -clock vclk [delete_from_list [all_inputs] [get_ports {{{clock_ports} rst interrupts*}}]]",
      f"set_input_delay -max {MEM_READ} -clock vclk [get_ports bus_d_in*]",       # memory read time; min stays 0
      "set_output_delay 0 -clock vclk [all_outputs]",
      "set_false_path -from [get_ports {rst interrupts*}]",
      'puts "WORST"'] + mc_lines + [         # after WORST: the phase-aware checks reuse the script up to there
      "report_checks -path_delay max -fields {fanout cap slew} -digits 1",
      'puts "ENDPOINTS"', "report_checks -path_delay max -group_path_count 400 -endpoint_path_count 1 -format end -digits 1",
      'puts "HOLD"', "report_checks -path_delay min -group_path_count 400 -endpoint_path_count 1 -format end -digits 1",
      'puts "TNS"', "report_tns", "report_wns",
      'puts "SLEW"', "report_check_types -max_slew -max_capacitance -violators"]
out = run("\n".join(t), "pass2")
json.dump(clkinfo, open(os.path.join(wd, "clocks.json"), "w"), indent=1)
if mc_summary:
    print("pass 2: paths from inst get the periods the phase-aware checks count (multicycle setup, hold unchanged):")
    print("\n".join(mc_summary))
print(out[out.find("WORST"):][:200000])
