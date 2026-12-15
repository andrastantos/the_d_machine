#!/usr/bin/python3
"""Minimal KiCad 7/8 schematic -> netlist extractor (single sheet): prints components with pin -> net."""
import re, sys, math
from collections import defaultdict

def parse(s):
    """s-expression parser -> nested lists"""
    tokens = re.findall(r'\(|\)|"(?:[^"\\]|\\.)*"|[^\s()]+', s)
    stack, cur = [], []
    for t in tokens:
        if t == "(":
            stack.append(cur); cur = []
        elif t == ")":
            done = cur; cur = stack.pop(); cur.append(done)
        else:
            cur.append(t[1:-1] if t.startswith('"') else t)
    return cur[0]

def find(node, key):
    return [c for c in node if isinstance(c, list) and c and c[0] == key]

def prop(node, name):
    for p in find(node, "property"):
        if p[1] == name: return p[2]
    return None

sch = parse(open(sys.argv[1]).read())
# library pins: lib name -> {pin number: (x, y)}
libpins = {}
for ls in find(sch, "lib_symbols"):
    for sym in find(ls, "symbol"):
        pins = {}
        def walk(n):
            for c in n:
                if isinstance(c, list):
                    if c and c[0] == "pin":
                        at = find(c, "at")[0]; num = find(c, "number")[0][1]
                        pins[num] = (float(at[1]), float(at[2]))
                    else:
                        walk(c)
        walk(sym)
        libpins[sym[1]] = pins

R = lambda v: (round(v[0], 2), round(v[1], 2))
points = []          # (point, item)
comps = []
for sym in find(sch, "symbol"):
    lib = find(sym, "lib_id")[0][1]
    at = find(sym, "at")[0]; x, y = float(at[1]), float(at[2]); ang = float(at[3]) if len(at) > 3 else 0
    mir = find(sym, "mirror"); mir = mir[0][1] if mir else None
    ref, val = prop(sym, "Reference"), prop(sym, "Value")
    pins = {}
    for num, (px, py) in libpins.get(lib, {}).items():
        py = -py   # lib y is up
        a = math.radians(-ang)
        rx, ry = px * math.cos(a) - py * math.sin(a), px * math.sin(a) + py * math.cos(a)
        # KiCad mirrors after rotating
        if mir == "x": ry = -ry
        if mir == "y": rx = -rx
        pins[num] = R((x + rx, y + ry))
    comps.append((ref, lib, val, pins))

parent = {}
def f(a):
    while parent.setdefault(a, a) != a:
        parent[a] = parent[parent[a]]; a = parent[a]
    return a
def u(a, b): parent[f(a)] = f(b)

wires = []
for w in find(sch, "wire"):
    pts = find(w, "pts")[0]
    a, b = [R((float(p[1]), float(p[2]))) for p in find(pts, "xy")]
    wires.append((a, b)); u(a, b)
def on_seg(p, a, b):
    (x, y), (x1, y1), (x2, y2) = p, a, b
    if abs((x2 - x1) * (y - y1) - (y2 - y1) * (x - x1)) > 0.01: return False
    return min(x1, x2) - 0.01 <= x <= max(x1, x2) + 0.01 and min(y1, y2) - 0.01 <= y <= max(y1, y2) + 0.01
allpts = [p for _, _, _, pins in comps for p in pins.values()]
named = defaultdict(list)
for kind in ("label", "global_label", "hierarchical_label"):
    for l in find(sch, kind):
        at = find(l, "at")[0]; p = R((float(at[1]), float(at[2])))
        named[l[1]].append(p); allpts.append(p)
for j in find(sch, "junction"):
    at = find(j, "at")[0]; allpts.append(R((float(at[1]), float(at[2]))))
allpts += [p for w in wires for p in w]
for p in set(allpts):
    for a, b in wires:
        if on_seg(p, a, b): u(p, a)
for ref, lib, val, pins in comps:
    if lib == "Simulation_SPICE:0":
        for p in pins.values(): named["0"].append(p)
    elif ref.startswith("#PWR") or lib.startswith("power:"):
        for p in pins.values(): named[val].append(p)
for name, ps in named.items():
    for p in ps[1:]: u(p, ps[0])
netname = {}
for name, ps in named.items():
    netname[f(ps[0])] = name
cnt = defaultdict(int)
for ref, lib, val, pins in comps:
    for p in pins.values(): cnt[f(p)] += 1
# unnamed nets: a hash of the root point names them, which stays stable as the schematic is edited elsewhere;
# on a collision (two nets, one name) the later one gets the next free number
anon = {}
for r in sorted({f(p) for _, _, _, pins in comps for p in pins.values()}):
    if r in netname or cnt[r] < 2: continue
    k = abs(hash(r)) % 10000
    while f"N{k}" in anon.values(): k += 1
    anon[r] = f"N{k}"
for ref, lib, val, pins in sorted(comps, key=lambda c: c[0]):
    if ref.startswith("#"): continue
    def nn(p):
        r = f(p)
        return netname.get(r) or anon.get(r, "NC")
    print(ref, lib, val, " ".join(f"{k}:{nn(p)}" for k, p in sorted(pins.items())))
