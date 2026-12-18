"""Verilog simulation models of the board cells, generated from the Liberty file.

Usage: libverilog.py <lib> <out.v>

One module per cell. Outputs with a `function` become continuous assignments. The storage cells (the latch bit
and the RS flop) are written from their `latch` group:
  - the latch is transparent while `enable` is 1; `preset` (S) forces it to 1, `clear` to 0, both together
    give `clear_preset_var1`;
  - an X on the enable (or on S/R) makes the state X unless the state can't change;
  - the power-up state is X, or the expression in the GATESIM_INIT macro (tb_gate.v: random, 0, 1 or X); until
    the GATESIM_SETTLED expression is true (tb_gate.v: the first clk rise), an X on the controls changes nothing,
    as the X is only the logic settling from its constant inputs.
Every timing arc becomes a specify path with zero delay, for the SDF to fill in. The library times the latch
as an edge-triggered flop (EN -> Q only, see libgen.py); the model adds D -> Q, which sdf_sim.py fills with
the instance's EN -> Q delay.
"""
import re, sys

def parse(text):
    """Liberty text -> nested (name, args, attrs, groups) tuples."""
    text = re.sub(r"/\*.*?\*/", "", text, flags=re.S)
    text = text.replace("\\\n", " ")
    tok = re.compile(r'"(?:[^"\\]|\\.)*"|[{}();:,]|[^\s{}();:,"]+')
    toks = tok.findall(text)
    pos = 0
    def group(name, args):
        nonlocal pos
        attrs, groups = {}, []
        while toks[pos] != "}":
            key = toks[pos]; pos += 1
            if toks[pos] == ":":
                pos += 1
                val = toks[pos]; pos += 1
                if toks[pos] == ";": pos += 1
                attrs[key] = val.strip('"')
            elif toks[pos] == "(":
                pos += 1
                a = []
                while toks[pos] != ")":
                    if toks[pos] != ",": a.append(toks[pos].strip('"'))
                    pos += 1
                pos += 1
                if toks[pos] == "{":
                    pos += 1
                    groups.append(group(key, a))
                elif toks[pos] == ";":
                    pos += 1
                    attrs.setdefault(key, a)
            else:
                pos += 1
        pos += 1
        return (name, args, attrs, groups)
    while toks[pos] != "{": pos += 1
    pos += 1
    return group("library", [])

def vexpr(f):
    """Liberty boolean function -> Verilog expression."""
    assert re.fullmatch(r"[A-Za-z0-9_!&|^() ]+", f), f
    f = f.replace("!", "~")
    f = re.sub(r"\b1\b", "1'b1", re.sub(r"\b0\b", "1'b0", f))
    return f

def cell_module(cell):
    _, (name,), attrs, groups = cell
    pins = [g for g in groups if g[0] == "pin"]
    ins = [p[1][0] for p in pins if p[2].get("direction") == "input"]
    outs = [p[1][0] for p in pins if p[2].get("direction") == "output"]
    o = [f"module {name} ({', '.join(ins + outs)});"]
    o += [f"  input {p};" for p in ins] + [f"  output {p};" for p in outs]
    store = []
    for g in groups:
        if g[0] not in ("latch", "ff"): continue
        iq, iqn = g[1]
        a = g[2]
        # the library writes the latch bit as a flop clocked by EN (STA view); simulate it as the latch it is
        en = a.get("enable") or a.get("clocked_on")
        d = a.get("data_in") or a.get("next_state")
        store.append(d)
        pre, clr = a.get("preset"), a.get("clear")
        both = {"H": "1'b1", "L": "1'b0", "X": "1'bx"}.get(a.get("clear_preset_var1", "X"), "1'bx")
        o.append(f"  reg {iq};")
        o.append(f"  wire {iqn} = ~{iq};")
        pv = vexpr(pre) if pre else "1'b0"
        cv = vexpr(clr) if clr else "1'b0"
        ev = vexpr(en) if en else "1'b0"
        dv = vexpr(d) if d else iq
        o.append("`ifdef GATESIM_INIT")
        o.append(f"  initial {iq} = `GATESIM_INIT;      // power-up state, from the testbench")
        o.append("`else")
        o.append(f"  initial {iq} = 1'bx;")
        o.append("`endif")
        o.append("  always @* begin")
        o.append(f"    if (({pv}) === 1'b1 && ({cv}) === 1'b1) {iq} = {both};")
        o.append(f"    else if (({pv}) === 1'b1) {iq} = 1'b1;")
        o.append(f"    else if (({cv}) === 1'b1) {iq} = 1'b0;")
        o.append("`ifdef GATESIM_SETTLED")
        o.append(f"    else if (!(`GATESIM_SETTLED)) ;     // power-up: X on the controls is the logic settling")
        o.append("`endif")
        o.append(f"    else if ((({pv}) !== 1'b0 && {iq} !== 1'b1) || (({cv}) !== 1'b0 && {iq} !== 1'b0)) {iq} = 1'bx;")
        if en:
            o.append(f"    else if (({ev}) === 1'b1) {iq} = {dv};")
            o.append(f"    else if (({ev}) !== 1'b0 && {iq} !== ({dv})) {iq} = 1'bx;")
        o.append("  end")
    arcs = []
    for p in pins:
        pn = p[1][0]
        if p[2].get("direction") != "output": continue
        if "function" in p[2]:
            o.append(f"  assign {pn} = {vexpr(p[2]['function'])};")
        for t in p[3]:
            if t[0] != "timing": continue
            for r in t[2].get("related_pin", "").split():
                if (r, pn) not in arcs: arcs.append((r, pn))
            if t[2].get("timing_type") == "rising_edge":
                for d in store:
                    if d and (d, pn) not in arcs: arcs.append((d, pn))
    if arcs:
        o.append("  specify")
        o += [f"    ({r} => {pn}) = (0, 0);" for r, pn in arcs]
        o.append("  endspecify")
    o.append("endmodule")
    return "\n".join(o)

def main():
    lib = parse(open(sys.argv[1]).read())
    cells = [g for g in lib[3] if g[0] == "cell"]
    out = ["// Generated by libverilog.py from " + sys.argv[1] + "; do not edit.", "`timescale 1ns/10ps", ""]
    out += [cell_module(c) + "\n" for c in cells]
    open(sys.argv[2], "w").write("\n".join(out))
    print(f"{len(cells)} cells -> {sys.argv[2]}")

if __name__ == "__main__":
    main()
