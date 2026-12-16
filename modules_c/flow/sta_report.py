#!/usr/bin/python3
"""Summarize pass2.log: worst setup slack per register / output, the minimum clock period, and hold."""
import re, sys, os
from collections import defaultdict
import json
wd = sys.argv[1]
src = json.load(open(os.path.join(wd, "clk_source.json")))
P = float(sys.argv[2]) if len(sys.argv) > 2 else src["clk"]["period"]
for name, c in src.items():
    print(f"{name} = {c['phase']} into {c['load_pf']:.0f} pF: rises {c['rise']:.1f}, falls {c['fall']:.1f} ns, "
          f"slew rise {c['rise_slew']:.1f} fall {c['fall_slew']:.1f} ns")
log = open(os.path.join(wd, "pass2.log")).read()
sec = log[log.find("ENDPOINTS"):log.find("HOLD")]
worst = {}
for ep, req, act, slack in re.findall(r"^(\S+)\s+\((?:LATCH\w*|output)\)\s+([-\d.]+)\s+([-\d.]+)\s+([-\d.]+)", sec, re.M):
    reg = re.sub(r"_\d+_?$", "", ep.replace("/D", "")).rstrip("_")
    reg = re.sub(r"\[\d+\]$", "", reg)
    s = float(slack)
    if reg not in worst or s < worst[reg][0]:
        worst[reg] = (s, ep, float(req), float(act))
print(f"period {P:g} ns; minimum period = period - worst slack")
print(f"{'endpoint group':45s} {'worst slack':>11s} {'arrival':>8s} {'min period':>10s}")
for reg, (s, ep, req, act) in sorted(worst.items(), key=lambda kv: kv[1][0]):
    print(f"{reg:45s} {s:11.1f} {act:8.1f} {P - s:10.1f}   ({ep})")

hold = log[log.find("HOLD"):log.find("TNS")]
hw = {}
for ep, slack in re.findall(r"^(\S+)\s+\((?:LATCH\w*|output)\)\s+[-\d.]+\s+[-\d.]+\s+([-\d.]+)", hold, re.M):
    reg = re.sub(r"_\d+_?$", "", ep.replace("/D", "")).rstrip("_")
    reg = re.sub(r"\[\d+\]$", "", reg)
    s_, n = hw.get(reg, (1e9, 0))
    hw[reg] = (min(s_, float(slack)), n + (float(slack) < 0))
bad = {r: v for r, v in hw.items() if v[1]}
print(f"\nhold: {sum(v[1] for v in hw.values())} failing endpoints in {len(bad)} groups")
for reg, (s_, n) in sorted(bad.items(), key=lambda kv: kv[1][0]):
    print(f"  {reg:43s} {s_:11.1f}   ({n} bits)")
