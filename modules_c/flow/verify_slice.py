#!/usr/bin/python3
"""DC check of the slice boards against rtl_slice.py: verify_slice.py BOARDDIR [N_random [board ...]] (0 = all patterns)."""
import sys, os, re, json, random, itertools
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from boardsim import spice_body, run
from rtl_slice import SLICE_MODEL, SLICE_PAIRS
VCC = 3.3
bdir = sys.argv[1]; N = int(sys.argv[2]) if len(sys.argv) > 2 else 1024
for b in (sys.argv[3:] or ("alu_slice_e", "alu_slice_o")):
    ports = json.load(open(f"{bdir}/{b}/{b}.ports.json"))
    ins, outs = ports["inputs"], ports["outputs"]
    dep = {q: p for p, q in SLICE_PAIRS[b]}                 # the _n half of each pair follows its partner
    free = [i for i in ins if i not in dep]
    pats = list(itertools.product((0, 1), repeat=len(free)))
    if N: pats = random.Random(7).sample(pats, N)
    body = spice_body(f"{bdir}/{b}/{b}.net.txt")
    bad = n = 0; lo, hi = 0.0, VCC
    for c0 in range(0, len(pats), 1024):
        lines = body + [f"Vcc vcc 0 {VCC}"] + [f"V_{i} {i} 0 0" for i in ins] + [".control"]
        chunk = pats[c0:c0 + 1024]
        for pat in chunk:
            v = dict(zip(free, pat)); v.update({q: 1 - v[p] for q, p in dep.items()})
            lines += [f"alter V_{i} dc = {VCC * v[i]}" for i in ins] + ["op", "print " + " ".join(f"v({o})" for o in outs)]
        lines.append(".endc")
        vals = [float(x) for x in re.findall(r"v\(\w+\) = ([-\d.e+]+)", run(lines, name="vs"))]
        for j, pat in enumerate(chunk):
            v = dict(zip(free, pat)); v.update({q: 1 - v[p] for q, p in dep.items()})
            exp = SLICE_MODEL[b](v)
            for o, g in zip(outs, vals[len(outs) * j:len(outs) * (j + 1)]):
                n += 1
                if (g > VCC / 2) != bool(exp[o]): bad += 1
                if g > VCC / 2: hi = min(hi, g)
                else: lo = max(lo, g)
    print(f"{b}: {len(pats)} patterns, {n} outputs, {bad} wrong; worst low {lo:.2f} V, worst high {hi:.2f} V")
