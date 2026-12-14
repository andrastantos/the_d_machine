#!/usr/bin/python3
"""Summarize pass2.log: worst setup slack per register / output, and the minimum clock period."""
import re, sys, os
from collections import defaultdict
import json
wd = sys.argv[1]
src = os.path.join(wd, "clk_source.json")
P = float(sys.argv[2]) if len(sys.argv) > 2 else json.load(open(src))["period"]
if os.path.exists(src):
    c = json.load(open(src))
    print(f"clk = {c['phase']} into {c['load_pf']:.0f} pF: high {c['high']:.1f} ns, slew rise {c['rise_slew']:.1f} fall {c['fall_slew']:.1f} ns")
log = open(os.path.join(wd, "pass2.log")).read()
sec = log[log.find("ENDPOINTS"):log.find("HOLD")]
worst = {}
for ep, req, act, slack in re.findall(r"^(\S+)\s+\((?:LATCH|output)\)\s+([-\d.]+)\s+([-\d.]+)\s+([-\d.]+)", sec, re.M):
    reg = re.sub(r"_\d+_?$", "", ep.replace("/D", "")).rstrip("_")
    reg = re.sub(r"\[\d+\]$", "", reg)
    s = float(slack)
    if reg not in worst or s < worst[reg][0]:
        worst[reg] = (s, ep, float(req), float(act))
print(f"period {P:g} ns; minimum period = period - worst slack")
print(f"{'endpoint group':45s} {'worst slack':>11s} {'arrival':>8s} {'min period':>10s}")
for reg, (s, ep, req, act) in sorted(worst.items(), key=lambda kv: kv[1][0]):
    print(f"{reg:45s} {s:11.1f} {act:8.1f} {P - s:10.1f}   ({ep})")
