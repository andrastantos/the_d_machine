#!/usr/bin/python3
"""
LTspice .asc schematic -> SPICE netlist (built-in symbols only: res, cap, ind, voltage, npn, pnp, diode/schottky).

usage: asc2net.py FILE.asc > FILE.cir     (prints a connectivity report on stderr)

Pins connect where they meet a wire end, a wire's interior, a flag or another pin. Nets take flag names
("0" is ground); the rest are named N<x>_<y> after a point on them.
"""
import sys, re
from collections import defaultdict

# pin offsets of the LTspice built-in symbols, in SPICE node order
PINS = {
    "res": [(16, 16), (16, 96)], "cap": [(16, 0), (16, 64)], "ind": [(16, 16), (16, 96)],
    "voltage": [(0, 16), (0, 96)],
    "npn": [(64, 0), (0, 48), (64, 96)],            # C B E
    "pnp": [(64, 0), (0, 48), (64, 96)],            # C B E
    "diode": [(16, 0), (16, 64)], "schottky": [(16, 0), (16, 64)],   # A K
}

def xform(x, y, rot):
    m = rot.startswith("M")
    a = int(rot[1:])
    if m: x = -x
    for _ in range(a // 90):
        x, y = -y, x
    return x, y

def convert(fn):
    """Return (netlist lines, report string)."""
    txt = open(fn, encoding="latin-1").read().splitlines()
    wires, flags, syms, params, directives = [], [], [], [], []
    cur = None
    for l in txt:
        f = l.split()
        if not f: continue
        if f[0] == "WIRE": wires.append(tuple(map(int, f[1:5])))
        elif f[0] == "FLAG": flags.append((int(f[1]), int(f[2]), f[3]))
        elif f[0] == "SYMBOL":
            cur = {"kind": f[1].split("\\")[-1].lower(), "x": int(f[2]), "y": int(f[3]), "rot": f[4], "attr": {}}
            syms.append(cur)
        elif f[0] == "SYMATTR" and cur is not None:
            cur["attr"][f[1]] = l.split(None, 2)[2] if len(f) > 2 else ""
        elif f[0] == "TEXT" and "!" in l:
            d = l[l.index("!") + 1:].strip()
            directives.append(d)
    # union-find over points
    parent = {}
    def find(p):
        parent.setdefault(p, p)
        while parent[p] != p:
            parent[p] = parent[parent[p]]; p = parent[p]
        return p
    def union(a, b): parent[find(a)] = find(b)
    segs = [((x1, y1), (x2, y2)) for x1, y1, x2, y2 in wires]
    for a, b in segs: union(a, b)
    pts = set(p for s in segs for p in s)
    pinpts = []
    for s in syms:
        if s["kind"] not in PINS: raise SystemExit(f"unknown symbol {s['kind']}")
        s["pins"] = [(s["x"] + dx, s["y"] + dy) for dx, dy in (xform(px, py, s["rot"]) for px, py in PINS[s["kind"]])]
        pinpts += s["pins"]
    for x, y, n in flags: pts.add((x, y))
    allpts = pts | set(pinpts)
    def on(p, a, b):
        (x, y), (x1, y1), (x2, y2) = p, a, b
        if x1 == x2 == x: return min(y1, y2) <= y <= max(y1, y2)
        if y1 == y2 == y: return min(x1, x2) <= x <= max(x1, x2)
        return False
    for p in allpts:
        find(p)
        for a, b in segs:
            if on(p, a, b): union(p, a)
    names = {}
    for x, y, n in flags:
        r = find((x, y))
        if r in names and names[r] != n:
            print(f"warning: net has two names {names[r]} and {n}", file=sys.stderr)
        names[r] = n
    def net(p):
        r = find(p)
        if r not in names: names[r] = f"N{r[0]}_{r[1]}"
        return names[r]
    # connectivity check: a pin must touch a wire, flag or another pin
    count = defaultdict(int)
    for p in pinpts: count[find(p)] += 1
    wired = set(find(p) for p in pts)
    out = [f"* {fn} (converted by asc2net.py)"]
    dangling = []
    for s in syms:
        ref = s["attr"].get("InstName", "?")
        nodes = [net(p) for p in s["pins"]]
        for p, n in zip(s["pins"], nodes):
            if find(p) not in wired and count[find(p)] < 2: dangling.append(f"{ref}:{p}")
        val = s["attr"].get("Value", "")
        out.append(f"{ref} {' '.join(nodes)} {val}")
    for d in directives:
        out.append(d)
    return out, f"{len(syms)} parts, {len(set(names.values()))} nets, dangling pins: {dangling or 'none'}"

if __name__ == "__main__":
    lines, rep = convert(sys.argv[1])
    print("\n".join(lines))
    print(rep, file=sys.stderr)
