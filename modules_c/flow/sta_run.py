#!/usr/bin/python3
"""
Two-pass OpenSTA run on the option-C netlist.

usage: sta_run.py LIB WORKDIR [PERIOD_NS]
  WORKDIR has cpu_c.v, cpu_c_probe.v, en_probes.json (post.py).

Pass 1: clock clk on the clk port (propagated). The phase latches (EN on clk or ~clk) launch; report the
        arrival of the falling edge of every latch enable net (probe ports) = when that latch closes.
Pass 2: one ideal clock per enable net, on its LATCH EN pins, rising at the pass-1 closing time (max).
        A latch counts as capturing and launching at that edge (see libgen.py). Inputs arrive and outputs
        are required at the clk rising edge (virtual clock vclk). rst and interrupts are asynchronous.
"""
import sys, os, re, json, subprocess

STA = "/opt/asic_tools/opensta/bin/sta"
lib, wd = sys.argv[1], sys.argv[2]
P = float(sys.argv[3]) if len(sys.argv) > 3 else 1000.0

def run(tcl, name):
    fn = os.path.join(wd, name + ".tcl")
    open(fn, "w").write(tcl + "\nexit\n")
    r = subprocess.run([STA, "-no_init", "-exit", fn], capture_output=True, text=True)
    open(os.path.join(wd, name + ".log"), "w").write(r.stdout + r.stderr)
    return r.stdout + r.stderr

probes = json.load(open(os.path.join(wd, "en_probes.json")))      # port name -> bit id
# ---------------- pass 1 ----------------
t = [f"read_liberty {lib}", f"read_verilog {wd}/cpu_c_probe.v", "link_design Cpu",
     f"create_clock -name clk -period {P} [get_ports clk]", "set_propagated_clock [all_clocks]",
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
