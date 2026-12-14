#!/usr/bin/python3
"""Summarize pass2.log: worst setup slack per register / output, and the minimum clock period."""
import re, sys, os
from collections import defaultdict
wd, P = sys.argv[1], float(sys.argv[2])
log = open(os.path.join(wd, "pass2.log")).read()
sec = log[log.find("ENDPOINTS"):log.find("HOLD")]
worst = {}
for ep, req, act, slack in re.findall(r"^(\S+)\s+\((?:LATCH|output)\)\s+([-\d.]+)\s+([-\d.]+)\s+([-\d.]+)", sec, re.M):
    reg = re.sub(r"_\d+_?$", "", ep.replace("/D", "")).rstrip("_")
    reg = re.sub(r"\[\d+\]$", "", reg)
    s = float(slack)
    if reg not in worst or s < worst[reg][0]:
        worst[reg] = (s, ep, float(req), float(act))
print(f"trial period {P:g} ns; minimum period = trial - worst slack")
print(f"{'endpoint group':45s} {'worst slack':>11s} {'arrival':>8s} {'min period':>10s}")
for reg, (s, ep, req, act) in sorted(worst.items(), key=lambda kv: kv[1][0]):
    print(f"{reg:45s} {s:11.1f} {act:8.1f} {P - s:10.1f}   ({ep})")
