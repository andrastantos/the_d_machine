#!/usr/bin/python3
"""
Characterize the clock generator (circuit_sims/bjt/clock_gen.asc) for STA.

usage: clockgen.py OUT.json [--osc] [--reset]

The schematic is converted with asc2net.py. The crystal oscillator is replaced by an ideal 8 MHz square wave on
CLK_IN (the crystal takes ~100 us to take over from the amplifier's own ~10 MHz mode; --osc simulates that part
alone at 25, -25 and 125 C and reports its frequency over 300 us). --reset only reports the reset synchronizer: when
CPU_RST falls for RST_REQ releases across a period, at RST_LOADS on CPU_RST (writes nothing). The divider and its output stages are simulated as drawn, with the
same load on all eight outputs, for each load in LOADS.

Followers (FOLLOWERS): an NPN emitter follower with a Schottky diode back to the output (Q3/D2 of
circuit_sims/bjt/high_load_buf.asc; in the schematic Q55-Q62/D14-D21, one on every output, net <output>_ef,
else added here), as a
push-pull driver for heavy loads. It is characterized as an
extra output "<output>_ef" over LOADS, with the output itself at FOLLOWER_BASE_PF and the other outputs unloaded.

Per output and load the JSON holds, in ns: the 50 % rising and falling edge times after a rising CLK_IN edge
(the one just before sys_clk1 rises; the divider's count after reset is arbitrary), and the 20-80 % slews
(for a follower, which swings ~0.6-2.75 V, 1.5 times the 30-70 % time).
"""
import os, sys, json, subprocess
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from asc2net import convert
from boardsim import WORK, TEMP as SIM_TEMP

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
ASC = os.path.join(REPO, "circuit_sims", "bjt", "clock_gen.asc")
MODELS = os.path.join(HERE, "models.lib")
VCC, TEMP = 3.3, SIM_TEMP
F_XTAL = 8e6
LOADS = [0, 30, 100, 300]           # pF on every sys_clk output
OSC = {"Q6", "Q7", "Q8", "Q9", "D2", "D13", "R5", "R6", "R7", "R8", "R12", "R48", "R49", "R50", "R52", "R53",
       "L1", "C2", "C3", "C4", "C5", "R51"}
PHASES = [f"sys_clk{k}" for k in range(1, 9)]
FOLLOWERS = [f"sys_clk{k}" for k in range(1, 9)]   # every output has one (sys_clkN_ef, drawn in the schematic); sys_clk1_ef drives clk_sel, sys_clk5_ef clk_n
FOLLOWER_BASE_PF = 50

def netlist():
    lines, rep = convert(ASC)
    keep = [l for l in lines[1:] if not l.startswith((".tran", ".temp", ".param freq", ".param rise", ".param reps"))]
    return keep, rep

def sim(name, body, tstop, step, probes):
    os.makedirs(WORK, exist_ok=True)
    cir, dat = os.path.join(WORK, name + ".cir"), os.path.join(WORK, name + ".dat")
    lines = [f"* {name}", f".include {MODELS}"] + body + [f".temp {TEMP}", f".tran {step}n {tstop}n 0 {step}n",
             ".control", "run", f"wrdata {dat} " + " ".join(f"v({p})" for p in probes), "quit", ".endc", ".end"]
    open(cir, "w").write("\n".join(lines) + "\n")
    subprocess.run(["ngspice", "-b", cir], capture_output=True, check=True)
    rows = [list(map(float, l.split())) for l in open(dat) if l.strip()]
    t = [r[0] * 1e9 for r in rows]
    return t, {p: [r[2 * i + 1] for r in rows] for i, p in enumerate(probes)}

def crossings(t, v, lvl, edge):
    out = []
    for k in range(1, len(v)):
        if (v[k - 1] - lvl) * (v[k] - lvl) < 0 and (v[k] > v[k - 1]) == (edge == "r"):
            out.append(t[k - 1] + (t[k] - t[k - 1]) * (lvl - v[k - 1]) / (v[k] - v[k - 1]))
    return out

def divider(load, follower=None):
    body, _ = netlist()
    body = [l for l in body if l.split()[0] not in OSC]
    tp = 1e9 / F_XTAL
    body.append(f"Vxtal CLK_IN 0 PULSE(0 {VCC} 0 2n 2n {tp / 2 - 2:.3f}n {tp:.3f}n)")
    outs = list(PHASES)
    if follower:
        ef = follower + "_ef"
        if not any(ef in l.split()[1:] for l in body):   # not drawn in the schematic: add it
            body += [f"Qef_{follower} VCC {follower} {ef} 2N3904", f"Def_{follower} {ef} {follower} BAT54"]
        body += [f"Cl_{follower} {follower} 0 {FOLLOWER_BASE_PF}p"] + ([f"Cl_{ef} {ef} 0 {load}p"] if load else [])
        outs.append(ef)
    elif load:
        body += [f"Cl_{p} {p} 0 {load}p" for p in PHASES]
    t, w = sim(f"clockgen_{load}{'_' + follower if follower else ''}", body, 8 * 8 * tp, 0.1, ["CLK_IN"] + outs)
    t0 = [x for x in crossings(t, w["CLK_IN"], VCC / 2, "r") if x > 4 * 8 * tp][0]     # settled
    res = {}
    for p in outs:
        v = w[p]
        r = [x for x in crossings(t, v, VCC / 2, "r") if x > t0][0]
        f = [x for x in crossings(t, v, VCC / 2, "f") if x > r][0]
        lo, hi, k = (0.3, 0.7, 1.5) if p.endswith("_ef") else (0.2, 0.8, 1.0)   # a follower swings ~0.6-2.75 V:
        def slew(edge, at):                                                       # 20-80 % equivalent from 30-70 %
            a = crossings(t, v, lo * VCC, edge); b = crossings(t, v, hi * VCC, edge)
            a = min(a, key=lambda x: abs(x - at)); b = min(b, key=lambda x: abs(x - at))
            return abs(b - a) * k
        res[p] = {"rise": r - t0, "fall": f - t0, "rise_slew": slew("r", r), "fall_slew": slew("f", f)}
    # the divider's count after reset is arbitrary: refer every edge to the 8 MHz rising edge just before sys_clk1 rises
    per = 8 * tp / 2
    shift = (res["sys_clk1"]["rise"] // tp) * tp
    for p in outs:
        d = res[p]
        r = (d["rise"] - shift) % per
        d["fall"], d["rise"] = r + (d["fall"] - d["rise"]), r
    return res

RST_LOADS = [30, 100]               # pF on CPU_RST
RST_STEPS = 20                      # RST_REQ release times across one period

def reset_sync(load):
    """CPU_RST's release by the reset synchronizer: RST_REQ held high and released at RST_STEPS points across one
    2 MHz period; for each, when CPU_RST falls (50 %), in ns after the sys_clk1 rise before it, and its fall slew."""
    body, _ = netlist()
    body = [l for l in body if l.split()[0] not in OSC]
    tp = 1e9 / F_XTAL
    per = 8 * tp / 2
    body.append(f"Vxtal CLK_IN 0 PULSE(0 {VCC} 0 2n 2n {tp / 2 - 2:.3f}n {tp:.3f}n)")
    body = [l for l in body if not l.startswith("R71 ")]                 # RST_REQ's pull-down: driven here
    body += [f"Cl_rst CPU_RST 0 {load}p"] + [f"Cl_{p} {p} 0 100p" for p in PHASES]
    res = []
    t_rel0 = 6 * per                                                    # the divider has settled by then
    for k in range(RST_STEPS):
        tr = t_rel0 + k * per / RST_STEPS
        b = body + [f"Vreq RST_REQ 0 PWL(0 {VCC} {tr:.2f}n {VCC} {tr + 5:.2f}n 0)"]
        t, w = sim(f"clockgen_rst_{load}_{k}", b, tr + 3 * per, 0.2, ["sys_clk1", "CPU_RST", "rs_q1"])
        f = [x for x in crossings(t, w["CPU_RST"], VCC / 2, "f") if x > tr]
        r1 = [x for x in crossings(t, w["sys_clk1"], VCC / 2, "r")]
        if not f:
            res.append((tr, None, None)); continue
        ref = max(x for x in r1 if x < f[0])
        lo = [x for x in crossings(t, w["CPU_RST"], 0.8 * VCC, "f") if x > tr][0]
        hi = [x for x in crossings(t, w["CPU_RST"], 0.2 * VCC, "f") if x > tr][0]
        res.append((tr - max(x for x in r1 if x < tr), f[0] - ref, hi - lo))
    return res

def oscillator(temp=TEMP):
    body, _ = netlist()
    body = [".param VCC=3.3", "VCC VCC 0 {VCC}"] + [l for l in body if l.split()[0] in OSC]
    global TEMP
    TEMP, saved = temp, TEMP
    t, w = sim(f"clockgen_osc_{temp}", body, 300e3, 1.0, ["CLK_IN"])
    TEMP = saved
    xs = crossings(t, w["CLK_IN"], VCC / 2, "r")
    for a in range(0, 300, 25):
        sel = [x for x in xs if a * 1e3 <= x < (a + 25) * 1e3]
        f = (len(sel) - 1) / (sel[-1] - sel[0]) * 1e3 if len(sel) > 2 else 0
        print(f"  {a:3d}-{a + 25:3d} us: {f:7.3f} MHz")

def main():
    out = sys.argv[1]
    _, rep = netlist()
    print(f"{ASC}: {rep}")
    if "--reset" in sys.argv:
        for load in RST_LOADS:
            r = reset_sync(load)
            print(f"reset synchronizer, CPU_RST at {load} pF, {TEMP} C: RST_REQ released (ns after sys_clk1 rises)"
                  " -> CPU_RST falls (ns after the sys_clk1 rise before it), fall slew")
            for a, b, c in r:
                print(f"  {a:6.1f} -> " + (f"{b:6.1f}  slew {c:5.1f}" if b is not None else "no release"))
            ok = [b for _, b, _ in r if b is not None]
            print(f"  release {min(ok):.1f} to {max(ok):.1f} ns after sys_clk1 rises")
        return
    if "--osc" in sys.argv:
        for temp in (TEMP, -25, 125):
            print(f"crystal oscillator alone, {temp} C:")
            oscillator(temp)
    data = {"source": os.path.relpath(ASC, REPO), "f_xtal_hz": F_XTAL, "period": 8e9 / F_XTAL / 2, "temp": TEMP,
            "loads_pf": LOADS, "phases": {p: {k: [] for k in ("rise", "fall", "rise_slew", "fall_slew")} for p in PHASES}}
    for load in LOADS:
        r = divider(load)
        for p in PHASES:
            for k, v in r[p].items():
                data["phases"][p][k].append(round(v, 2))
    for f in FOLLOWERS:
        data["phases"][f + "_ef"] = {k: [] for k in ("rise", "fall", "rise_slew", "fall_slew")}
        data["follower_base_pf"] = FOLLOWER_BASE_PF
        for load in LOADS:
            r = divider(load, f)
            for k, v in r[f + "_ef"].items():
                data["phases"][f + "_ef"][k].append(round(v, 2))
    json.dump(data, open(out, "w"), indent=1)
    print(f"period {data['period']:.1f} ns; edges after a rising 8 MHz edge (ns), per load {LOADS} pF")
    for p in data["phases"]:
        d = data["phases"][p]
        print(f"  {p}: rise {d['rise']}  high {[round(f - r, 1) for r, f in zip(d['rise'], d['fall'])]}"
              f"  slew r {d['rise_slew']} f {d['fall_slew']}")

if __name__ == "__main__":
    main()
