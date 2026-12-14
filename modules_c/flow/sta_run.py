#!/usr/bin/python3
"""
Two-pass OpenSTA run on the option-C netlist.

usage: sta_run.py LIB WORKDIR [PERIOD_NS]
  WORKDIR has cpu_c.v, cpu_c_probe.v, en_probes.json (post.py).
  CLOCK_GEN (default LIB's folder/clock_gen.json, from clockgen.py) describes the clock generator; CLK_PHASE
  (default sys_clk1) names the output that drives clk. The generator sets the period (unless PERIOD_NS is
  given), the high time and the rise/fall slews on clk, all at the load the clk net puts on it. Without the
  file, clk is an ideal 50 % clock with zero slew.

Pass 1: clock clk on the clk port (propagated). The phase latches (EN on clk or ~clk) launch; report the
        arrival of the falling edge of every latch enable net (probe ports) = when that latch closes.
Pass 2: one ideal clock per enable net, on its LATCH EN pins, rising at the pass-1 closing time (max).
        A latch counts as capturing and launching at that edge (see libgen.py). Inputs arrive and outputs
        are required at the clk rising edge (virtual clock vclk). rst and interrupts are asynchronous.
"""
import sys, os, re, json, subprocess

STA = "/opt/asic_tools/opensta/bin/sta"
lib, wd = sys.argv[1], sys.argv[2]
cg_file = os.environ.get("CLOCK_GEN", os.path.join(os.path.dirname(os.path.abspath(lib)), "clock_gen.json"))
cg = json.load(open(cg_file)) if os.path.exists(cg_file) else None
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
# ---------------- clock source ----------------
clk_sdc = [f"create_clock -name clk -period {P} [get_ports clk]"]
src = {"phase": "ideal", "load_pf": 0.0, "period": P, "high": P / 2, "rise_slew": 0.0, "fall_slew": 0.0}
if cg:
    out = run(f"read_liberty {lib}\nread_verilog {wd}/cpu_c.v\nlink_design Cpu\nreport_net -digits 2 clk", "clknet")
    load = float(re.search(r"Total capacitance:\s*([\d.]+)", out).group(1))
    ph = os.environ.get("CLK_PHASE", "sys_clk1")
    d = {k: interp(cg["loads_pf"], v, load) for k, v in cg["phases"][ph].items()}
    high = (d["fall"] - d["rise"]) * P / cg["period"]          # scales with the crystal if PERIOD_NS is given
    clk_sdc = [f"create_clock -name clk -period {P} -waveform {{0 {high:.2f}}} [get_ports clk]",
               f"set_input_transition -rise {d['rise_slew']:.2f} [get_ports clk]",
               f"set_input_transition -fall {d['fall_slew']:.2f} [get_ports clk]"]
    print(f"clk = {ph} of {cg['source']} into {load:.1f} pF: period {P:.1f} ns, high {high:.1f} ns, "
          f"slew rise {d['rise_slew']:.1f} fall {d['fall_slew']:.1f} ns")
    src = {"phase": ph, "load_pf": load, "period": P, "high": high, "rise_slew": d["rise_slew"],
           "fall_slew": d["fall_slew"]}
json.dump(src, open(os.path.join(wd, "clk_source.json"), "w"), indent=1)
# ---------------- pass 1 ----------------
t = [f"read_liberty {lib}", f"read_verilog {wd}/cpu_c_probe.v", "link_design Cpu"] + clk_sdc + [
     "set_propagated_clock [all_clocks]",
     "set_input_delay 0 -clock clk [delete_from_list [all_inputs] [get_ports clk]]",
     "set_output_delay 0 -clock clk [all_outputs]",
     "set_false_path -from [get_ports {rst interrupts*}]"]
for p in probes:
    for edge in ("fall", "rise"):
        for mm in ("max", "min"):
            t.append(f'puts "PROBE {p} {edge} {mm}"')
            t.append(f"report_checks -{edge}_to [get_ports {p}] -path_delay {mm} -format end")
out = run("\n".join(t), "pass1")
lat = {}
for blk in out.split("PROBE ")[1:]:
    head, body = blk.split("\n", 1)
    p, edge, mm = head.split()
    m = re.search(r"^\S+ \(output\)\s+([-\d.]+)\s+([-\d.]+)\s+([-\d.]+)", body, re.M)
    if not m:
        m = re.search(rf"^{re.escape(p)}\s+([-\d.]+)\s+([-\d.]+)\s+([-\d.]+)", body, re.M)
    if m:
        req, arr, slack = map(float, m.groups())
        lat.setdefault(p, {})[f"{edge}_{mm}"] = arr
# clk itself (phase slave latches) closes / launches at 0
print("enable nets: closing (fall) delay after clk rise, ns [min, max]")
for p, v in sorted(lat.items(), key=lambda kv: -kv[1].get("fall_max", 0)):
    print(f"  {p:14s} fall {v.get('fall_min', float('nan')):7.1f} {v.get('fall_max', float('nan')):7.1f}   "
          f"rise {v.get('rise_min', float('nan')):7.1f} {v.get('rise_max', float('nan')):7.1f}")
json.dump(lat, open(os.path.join(wd, "en_latency.json"), "w"), indent=1)

# ---------------- pass 2 ----------------
net = open(os.path.join(wd, "cpu_c.v")).read()
groups = {}
for inst, en in re.findall(r"^\s*LATCH (\S+) \(.*?\.EN\(([^)]+)\)", net, re.M):
    groups.setdefault(en, []).append(inst)
bit2probe = {f"n{b}": p for p, b in probes.items()}
clkinfo = []
t = [f"read_liberty {lib}", f"read_verilog {wd}/cpu_c.v", "link_design Cpu",
     f"create_clock -name vclk -period {P}"]
for k, (en, insts) in enumerate(sorted(groups.items())):
    p = bit2probe.get(en, en)
    Lmax = lat.get(p, {}).get("fall_max", 0.0) if p != "clk" else 0.0
    Lmin = lat.get(p, {}).get("fall_min", 0.0) if p != "clk" else 0.0
    if p not in lat and p != "clk":
        print(f"  note: no enable timing for {en} ({p}); using 0")
    pins = " ".join(f"{i}/EN" for i in insts)
    t.append(f"create_clock -name en_{k} -period {P} -waveform {{0 {P / 2:.2f}}} [get_pins {{{pins}}}]")
    t.append(f"set_clock_latency -source -max {Lmax:.2f} [get_clocks en_{k}]")
    t.append(f"set_clock_latency -source -min {Lmin:.2f} [get_clocks en_{k}]")
    clkinfo.append((f"en_{k}", p, len(insts), Lmin, Lmax))
t += ["set_input_delay 0 -clock vclk [delete_from_list [all_inputs] [get_ports {clk rst interrupts*}]]",
      "set_output_delay 0 -clock vclk [all_outputs]",
      "set_false_path -from [get_ports {rst interrupts*}]",
      'puts "WORST"', "report_checks -path_delay max -fields {fanout cap slew} -digits 1",
      'puts "ENDPOINTS"', "report_checks -path_delay max -group_path_count 400 -endpoint_path_count 1 -format end -digits 1",
      'puts "HOLD"', "report_checks -path_delay min -group_path_count 400 -endpoint_path_count 1 -format end -digits 1",
      'puts "TNS"', "report_tns", "report_wns",
      'puts "SLEW"', "report_check_types -max_slew -max_capacitance -violators"]
out = run("\n".join(t), "pass2")
json.dump(clkinfo, open(os.path.join(wd, "clocks.json"), "w"), indent=1)
print(out[out.find("WORST"):][:200000])
