#!/usr/bin/python3
"""The CPU's reset release on the backplane: CPU_RST from the clock board (circuit_sims/bjt/clock_gen.asc, with R72)
straight onto the backplane's rst line, into the latch8 boards' S inputs (build/boards/latch8/, with R88) and the
gate inputs. Reports when each load releases after sys_clk1 rises, against the CPU's 20-240 ns window, and any
re-crossing of the threshold.

usage: rst_backplane.py <scenario> [load_scale]
  scenario: spread (loads spread evenly along the backplane) or far (all at the far end); clock board in slot 0.
  load_scale: multiplies the 27 latch boards and 8 gate inputs.
  Environment: LPM / CPM trace inductance and capacitance per metre (default 0.88 uH, 37 pF: 155 ohm, a 0.15 mm
  trace 1.6 mm over a ground plane); RSER extra series resistance at the driver, RSTUB at each latch board's S pin
  (default none: R72 and R88 are on the boards); LSCALE scales the line and stub inductance (0 removes it);
  CHAR_TEMP the temperature (default 25). About 4 minutes a run.
"""
import os, sys, re, subprocess, math
here = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, here)
import clockgen as cg, boardsim as bs

SLOTS, PITCH_MM = 104, 20.32
L_PER_M = float(os.environ.get("LPM", "0.88e-6"))          # default: 155 ohm, ~5.7 ns/m (a 55 ohm trace: 330n, 110p)
C_PER_M = float(os.environ.get("CPM", "37e-12"))
R_PER_M = 2.5
STUB_NH = 5.0                                               # connector pin + trace on the board
GATE_PF, N_GATE = 15.0, 8                                   # 7 gate inputs + phase_fault's clear
N_LATCH = 27
L_GND_NH = 2.0                                              # clock board's ground and VCC pins

scen = sys.argv[1]; scale = float(sys.argv[2]) if len(sys.argv) > 2 else 1.0
temp = float(os.environ.get("CHAR_TEMP", "25"))
nl, ng = round(N_LATCH * scale), round(N_GATE * scale)
n = nl + ng
if scen == "spread": slots = [round(1 + k * (SLOTS - 2) / (n - 1)) for k in range(n)]
else: slots = list(range(SLOTS - n, SLOTS))
kinds = (["latch"] * nl + ["gate"] * ng)
if scen == "spread":                                        # interleave the gate loads among the latch boards
    kinds = ["gate" if (k * ng) // n != ((k + 1) * ng) // n else "latch" for k in range(n)]
    kinds = kinds[:n]; nl = kinds.count("latch")

# the clock board, its grounds through the pins
body, _ = cg.netlist()
body = [l for l in body if l.split()[0] not in cg.OSC and not l.startswith(("R71 ", "VCC "))]
def onboard(l):
    f = l.split()
    return " ".join([f[0]] + [{"0": "gclk", "VCC": "vclk"}.get(x, x) for x in f[1:]])
body = [onboard(l) for l in body if not l.startswith(".")] + [l for l in body if l.startswith(".")]
tp = 1e9 / cg.F_XTAL; per = 4 * tp
lines = [".param VCC=3.3", "VSUP VCC 0 {VCC}", f"Lgnd gclk 0 {L_GND_NH}n", f"Lvcc VCC vclk {L_GND_NH}n", "Cdec vclk gclk 100n"]
lines += body
lines.append(f"Vxtal CLK_IN gclk PULSE(0 {cg.VCC} 0 2n 2n {tp / 2 - 2:.3f}n {tp:.3f}n)")
lines += [f"Cl_{p} {p} gclk 100p" for p in cg.PHASES]
t_rel = 6 * per + 0.3 * per
lines.append(f"Vreq RST_REQ gclk PWL(0 {cg.VCC} {t_rel:.1f}n {cg.VCC} {t_rel + 5:.1f}n 0)")
# the backplane: one LC section per slot
seg = PITCH_MM / 1000
RSER = float(os.environ.get("RSER", "0.05"))              # extra series resistance at the driver (R72 is on the board)
LSCALE = float(os.environ.get("LSCALE", "1"))
RSTUB = float(os.environ.get("RSTUB", "0.01"))             # extra series resistance at each latch board's S pin (R88 is on the board)
lines.append(f"Rcon CPU_RST bp0 {RSER}")
for k in range(SLOTS - 1):
    lines += [f"Lbp{k} bp{k} bpm{k} {max(L_PER_M * seg * 1e9 * LSCALE, 1e-3):.3f}n", f"Rbp{k} bpm{k} bp{k + 1} {R_PER_M * seg:.4f}",
              f"Cbp{k} bp{k + 1} 0 {C_PER_M * seg * 1e12:.3f}p"]
# latch8 boards on their S pin
lb = bs.spice_body(os.path.join(os.path.dirname(here), "build/boards/latch8/latch8.net.txt"))
lines.append(".subckt latch8 s vcc " + " ".join(f"d{i}" for i in range(8)) + " en")
lines += lb + [".ends"]
probes = ["sys_clk1", "CPU_RST", "gclk", "sys_clk1_ef"]
for i, (sl, kind) in enumerate(zip(slots, kinds)):
    lines.append(f"Lstub{i} bp{sl} ls{i} {max(STUB_NH * LSCALE, 1e-3)}n")
    lines.append(f"Rstub{i} ls{i} ld{i} {RSTUB if kind == 'latch' else 0.01}")
    if kind == "latch":
        lines.append(f"X{i} ld{i} VCC " + " ".join(["0"] * 8) + " 0 latch8")
        probes += [f"ld{i}", f"X{i}.n9566"]                  # the S pin, and bit 0's set node (Q10's emitter)
    else:
        lines.append(f"Cg{i} ld{i} 0 {GATE_PF}p")
        probes.append(f"ld{i}")
tstop = t_rel + 2.2 * per
name = f"rstbp_{scen}_{scale:g}_{temp:g}_r{RSER:g}_l{LSCALE:g}_s{RSTUB:g}_z{(L_PER_M / C_PER_M) ** 0.5:.0f}"
cir, dat = os.path.join(cg.WORK, name + ".cir"), os.path.join(cg.WORK, name + ".dat")
src = [f"* {name}", f".include {cg.MODELS}"] + lines + [f".temp {temp}", f".tran 0.2n {tstop:.0f}n 0 0.2n",
       ".options method=gear", ".control", "run", f"wrdata {dat} " + " ".join(f"v({p})" for p in probes), "quit", ".endc", ".end"]
open(cir, "w").write("\n".join(src) + "\n")
r = subprocess.run(["ngspice", "-b", cir], capture_output=True, text=True)
rows = [list(map(float, l.split())) for l in open(dat) if l.strip()]
t = [x[0] * 1e9 for x in rows]
w = {p: [x[2 * i + 1] for x in rows] for i, p in enumerate(probes)}
X = lambda p, lvl, e, after=t_rel: [x for x in cg.crossings(t, w[p], lvl, e) if x > after]
f0 = X("CPU_RST", 1.65, "f")[0]
ref = max(x for x in cg.crossings(t, w["sys_clk1"], 1.65, "r") if x < f0)
print(f"Z0 {(L_PER_M / C_PER_M) ** 0.5:.0f} ohm, extra series {RSER:g} ohm at the driver and {RSTUB:g} ohm at each S pin, "
      f"line L x{LSCALE:g}; {scen}, {nl} latch boards + {n - nl} gate loads, slots {slots[0]}..{slots[-1]}, {temp:g} C; "
      f"times after sys_clk1 rises on the clock board (the CPU's clk rises 1-6 ns later, so the spare is conservative)")
print(f"  CPU_RST at the clock board: 50 % at {f0 - ref:.1f} ns")
worst = (None, -1e9); first = 1e9; nonmono = []; peakmax = (0, None)
for i, (sl, kind) in enumerate(zip(slots, kinds)):
    p = f"ld{i}"
    a = X(p, 1.65, "f"); lo = X(p, 0.2 * 3.3, "f"); hi = X(p, 0.8 * 3.3, "f")
    back = [x for x in X(p, 1.65, "r") if x > a[0]] if a else []
    rows_ = [v for x, v in zip(t, w[p]) if a and x > a[0] + 5]
    peak = max(rows_) if rows_ else None
    sl_ = f"{lo[0] - hi[0]:5.1f}" if lo and hi else "  n/a"
    msg = f"  slot {sl:3d} {kind:5s}: S 50 % at {a[0] - ref:6.1f} ns, 80-20 % {sl_} ns, max after {peak:.2f} V"
    if kind == "latch":
        sn = w[f"X{i}.n9566"]
        hi_v, lo_v = max(sn[:len(sn) // 2]), min(sn[len(sn) // 2:])
        b = X(f"X{i}.n9566", (hi_v + lo_v) / 2, "f")
        msg += f"; bit 0 set node ({hi_v:.2f}->{lo_v:.2f} V) mid at {b[0] - ref:6.1f} ns"
        last = b[0] - ref
    else:
        last = a[0] - ref
    if back: nonmono.append(sl)
    if peak is not None and peak > peakmax[0]: peakmax = (peak, sl)
    worst = max(worst, (sl, last), key=lambda z: z[1]); first = min(first, a[0] - ref)
    if i in (0, n // 2, n - 1) or back: print(msg)
g = [v for x, v in zip(t, w["gclk"]) if f0 - 30 < x < f0 + 60]
print(f"  latest release {worst[1]:.1f} ns (slot {worst[0]}), earliest {first:.1f} ns; window 20-240 ns after clk: "
      f"{240 - worst[1]:.1f} ns to spare; re-crossings: {nonmono or 'none'}")
print(f"  highest S after its release: {peakmax[0]:.2f} V (slot {peakmax[1]})")
print(f"  clock board ground bounce during the release: {min(g) * 1000:.0f} to {max(g) * 1000:.0f} mV")
