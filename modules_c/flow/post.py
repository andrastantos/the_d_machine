#!/usr/bin/python3
"""
Post-process the Yosys mapping (mapped.json) for the option-C boards:
  * ALU carry chain: every second slice (counted along the chain) becomes ALU_SLICE_O; the fast inverted
    carry c_out_n of each even slice feeds the odd slice's c_in_n (its sum logic keeps the slow true c_in), and
    the odd slice's carry controls are complemented (inverters, folded below where the driver allows);
  * fold inverters: an INV whose input comes from a gate becomes that gate's other output (a complementary
    view of the same physical gate); on a latch or ALU slice it becomes the complementary output pin;
  * group complementary views with the same inputs into one physical gate;
  * clock buffer: the latches on clk other than the phase register (the early-decoded ALU controls) get their
    enable from a separate driver, so the clock generator's own output only drives the phase register.
    CLK_BUF=ef (default): an emitter follower (+ Schottky diode) in the clock generator on the same output, a new
    clock input clk_sel; CLK_BUF=buf: a BUF board gate (emitter follower + Schottky-clamped inverter, twice);
    CLK_BUF=0: they stay on clk;
  * count boards; write the STA netlist (and a variant with probe ports on the latch enables).

usage: post.py mapped.json OUTDIR
"""
import json, sys, os, math, re
from collections import defaultdict, Counter

COMP = {"AO222": "AOI222", "AO221": "AOI221", "AO211": "AOI211", "AO22": "AOI22", "AO21": "AOI21",
        "OR3": "NOR3", "OR2": "NOR2", "AND2": "NAND2", "BUF": "INV"}
COMP.update({v: k for k, v in list(COMP.items())})
AOI_BOARD = {"AO222", "AOI222", "AO221", "AOI221", "AO211", "AOI211", "AO22", "AOI22", "AO21", "AOI21", "OR3", "NOR3", "OR2", "NOR2"}
NAND_BOARD = {"AND2", "NAND2", "BUF", "INV"}
# cells with complementary output pins
DUAL = {"LATCH": {"Q": "QN", "QN": "Q"},
        "ALU_SLICE_E": {"o_out": "o_out_n", "o_out_n": "o_out", "c_out": "c_out_n", "c_out_n": "c_out"},
        "ALU_SLICE_O": {"o_out": "o_out_n", "o_out_n": "o_out", "c_out": "c_out_n", "c_out_n": "c_out"},
        "ADD4": {"co": "co_n", "co_n": "co", **{f"{x}{i}": f"{y}{i}" for i in range(4) for x, y in (("s", "sn"), ("sn", "s"))}}, "CMP7": {"over": "over_n", "over_n": "over"},
        "MUX5X4": {f"{x}{b}": f"{y}{b}" for b in range(4) for x, y in (("y", "yn"), ("yn", "y"))}}
SLICE_OUT = ["a_n_out", "o_out", "o_out_n", "c_out", "c_out_n"]

def outpins(c):
    return [p for p, d in c["port_directions"].items() if d == "output"]

def main(fn, out):
    d = json.load(open(fn))
    m = d["modules"]["Cpu"]
    cells = m["cells"]
    for n in [n for n, c in cells.items() if c["type"].startswith("$scopeinfo")]: del cells[n]
    # public names of bits (kept across the rewiring below, for readable instance names)
    bitnames = {}
    for nn, nv in m["netnames"].items():
        if nv.get("hide_name"): continue
        for i, b in enumerate(nv["bits"]):
            if isinstance(b, int):
                nm = f"{nn}[{i}]" if len(nv["bits"]) > 1 else nn
                if b not in bitnames or len(nm) < len(bitnames[b]): bitnames[b] = nm
    m["_bitnames"] = bitnames
    def carry_name(old, new):
        if old in bitnames and (new not in bitnames or len(bitnames[old]) < len(bitnames[new])):
            bitnames[new] = bitnames[old]
    # ---------------- fold inverters ----------------
    def drivers():
        drv = {}
        for n, c in cells.items():
            for p in outpins(c):
                for b in c["connections"].get(p, []):
                    drv[b] = (n, p)
        return drv
    def inputs_key(c):
        return tuple(sorted((p, tuple(map(str, v))) for p, v in c["connections"].items() if c["port_directions"][p] == "input"))
    def rename_bit(old, new):
        for c in cells.values():
            for p, v in c["connections"].items():
                if c["port_directions"][p] == "input":
                    c["connections"][p] = [new if b == old else b for b in v]
        for pn, pv in m["ports"].items():
            if pv["direction"] == "output":
                pv["bits"] = [new if b == old else b for b in pv["bits"]]
    stats = Counter()
    # buffers ABC leaves for plain wires: connect around them
    for n in [n for n, c in cells.items() if c["type"] == "BUF"]:
        a, y = cells[n]["connections"]["A"][0], cells[n]["connections"]["Y"][0]
        del cells[n]
        carry_name(y, a)
        rename_bit(y, a)
        stats["buffers removed"] += 1
    # ---------------- ALU carry chain: alternate slice polarity ----------------
    nextbit = [max([b for c in cells.values() for v in c["connections"].values() for b in v if isinstance(b, int)]
                   + [b for pv in m["ports"].values() for b in pv["bits"] if isinstance(b, int)]) + 1]
    def newbit():
        nextbit[0] += 1; return nextbit[0]
    slices = {n: c for n, c in cells.items() if c["type"] == "ALU_SLICE_E"}
    by_cin = {c["connections"]["c_in"][0]: n for n, c in slices.items()}
    cout = {c["connections"]["c_out"][0]: n for n, c in slices.items()}
    heads = [n for n, c in slices.items() if c["connections"]["c_in"][0] not in cout]
    chains = []
    for h in heads:
        ch = [h]
        while cells[ch[-1]]["connections"]["c_out"][0] in by_cin:
            ch.append(by_cin[cells[ch[-1]]["connections"]["c_out"][0]])
        chains.append(ch)
    for ch in chains:
        for k in range(1, len(ch), 2):
            ev, od = cells[ch[k - 1]], cells[ch[k]]
            x = newbit()
            ev["connections"]["c_out_n"] = [x]; ev["port_directions"]["c_out_n"] = "output"
            od["type"] = "ALU_SLICE_O"
            od["connections"]["c_in_n"] = [x]; od["port_directions"]["c_in_n"] = "input"
            for old, new in (("cout_0_n", "cout_0"), ("cout_1", "cout_1_n")):
                b = od["connections"].pop(old)[0]; del od["port_directions"][old]
                if isinstance(b, str):
                    nb = {"0": "1", "1": "0"}.get(b, b)
                else:
                    nb = newbit()
                    cells[f"{ch[k]}_{new}_inv"] = {"type": "INV", "port_directions": {"A": "input", "Y": "output"},
                                                   "connections": {"A": [b], "Y": [nb]}}
                od["connections"][new] = [nb]; od["port_directions"][new] = "input"
            stats["odd ALU slices"] += 1
    group = {}          # cell -> physical gate id
    gid = [0]
    def new_group(*names):
        g = None
        for n in names:
            if n in group: g = group[n]
        if g is None:
            gid[0] += 1; g = gid[0]
        for n in names: group[n] = g
    # ---------------- mux selects from QN ----------------
    # A latch's QN (first stage) is much faster than its Q under load (falling edge ~16 vs ~63 ns at 200 pF), and a
    # mux board's select loads 48 pF per board. So every MUX5X4 select driven by a latch is taken from QN: a latch that
    # drives one from Q and has no set term stores the complement instead (an inverter on D, folded below into its
    # driver's other output, and Q and QN swapped). With a set term (reset to 1) that would change the reset value,
    # so it is only reported.
    drv = drivers()
    sel_bits = {c["connections"][f"s{k}"][0] for c in cells.values() if c["type"] == "MUX5X4" for k in range(5)}
    for b in sorted(x for x in sel_bits if isinstance(x, int)):
        if b not in drv: continue
        n, pin = drv[b]
        if cells[n]["type"] == "INV":                 # folded below into the latch's other output
            x = cells[n]["connections"]["A"][0]
            if x not in drv: continue
            n, pin = drv[x]
            pin = {"Q": "QN", "QN": "Q"}.get(pin, pin)
        c = cells[n]
        if c["type"] != "LATCH": continue
        if pin == "QN":
            stats["mux selects already from a latch's QN"] += 1; continue
        if c["connections"]["S"][0] not in ("0", 0):
            stats["mux selects from a latch's Q with a set term (left on Q)"] += 1
            print(f"note: mux select {bitnames.get(b, b)} comes from Q of {n}, which has a set term")
            continue
        nd = newbit()
        cells[f"{n}_d_inv"] = {"type": "INV", "port_directions": {"A": "input", "Y": "output"},
                               "connections": {"A": [c["connections"]["D"][0]], "Y": [nd]}}
        c["connections"]["D"] = [nd]
        q, qn = c["connections"].get("Q"), c["connections"].get("QN")
        c["connections"]["QN"] = q; c["port_directions"]["QN"] = "output"
        if qn: c["connections"]["Q"] = qn
        else: del c["connections"]["Q"]; del c["port_directions"]["Q"]
        stats["mux selects moved to a latch's QN"] += 1
    changed = True
    while changed:
        changed = False
        drv = drivers()
        sig = {}
        for n, c in cells.items():
            if c["type"] in COMP: sig.setdefault((c["type"], inputs_key(c)), n)
        for n in list(cells):
            c = cells.get(n)
            if not c or c["type"] != "INV": continue
            x = c["connections"]["A"][0]
            y = c["connections"]["Y"][0]
            if x not in drv: continue
            dn, dp = drv[x]
            dc = cells[dn]
            if dc["type"] in COMP and dc["type"] != "INV":
                ct = COMP[dc["type"]]
                sib = sig.get((ct, inputs_key(dc)))
                if sib and sib != n:
                    rename_bit(y, cells[sib]["connections"]["Y"][0]); del cells[n]; new_group(dn, sib)
                    stats["inv folded into an existing complementary view"] += 1
                else:
                    nc = {"type": ct, "port_directions": dict(dc["port_directions"]),
                          "connections": {p: (list(v) if p != "Y" else [y]) for p, v in dc["connections"].items()}}
                    name = f"{dn}_c"
                    cells[name] = nc; del cells[n]; new_group(dn, name)
                    sig[(ct, inputs_key(nc))] = name
                    stats["inv turned into the driver's other output"] += 1
                changed = True; break
            if dp in DUAL.get(dc["type"], {}):
                other = DUAL[dc["type"]][dp]
                ob = dc["connections"].get(other)
                if ob and ob[0] not in ("x", "z"):
                    carry_name(y, ob[0])
                    rename_bit(y, ob[0])
                else:
                    dc["connections"][other] = [y]; dc["port_directions"][other] = "output"
                del cells[n]
                stats[f"inv folded into a {dc['type']} complementary output"] += 1
                changed = True; break
    drv = drivers()
    inv_src = Counter()
    for c in cells.values():
        if c["type"] == "INV":
            x = c["connections"]["A"][0]
            inv_src[cells[drv[x][0]]["type"] + "." + drv[x][1] if x in drv else "input port"] += 1
    stats_inv = ", ".join(f"{k} {v}" for k, v in inv_src.most_common())
    # ---------------- clock buffer ----------------
    clk_buf = os.environ.get("CLK_BUF", "ef")
    if clk_buf != "0" and "clk" in m["ports"]:
        clkbit = m["ports"]["clk"]["bits"][0]
        sel = [n for n, c in cells.items() if c["type"] == "LATCH" and c["connections"]["EN"][0] == clkbit
               and not n.startswith("sequencer.phase[")]
        if sel:
            nb = newbit()
            bitnames[nb] = "clk_sel"
            if clk_buf == "buf":
                cells["clkbuf_sel"] = {"type": "BUF", "connections": {"A": [clkbit], "Y": [nb]},
                                       "port_directions": {"A": "input", "Y": "output"}}
            else:                       # a second output of the clock generator
                m["ports"]["clk_sel"] = {"direction": "input", "bits": [nb]}
            for n in sel:
                cells[n]["connections"]["EN"] = [nb]
            stats[f"latch enables moved behind the clock buffer"] += len(sel)
    # group remaining complementary pairs
    sig = defaultdict(list)
    for n, c in cells.items():
        if c["type"] in COMP:
            base = min(c["type"], COMP[c["type"]])
            sig[(base, inputs_key(c))].append(n)
    for k, ns in sig.items():
        types = set(cells[n]["type"] for n in ns)
        if len(ns) > 1: new_group(*ns)
    for n, c in cells.items():
        if c["type"] in COMP and n not in group: new_group(n)
    # ---------------- count ----------------
    phys = defaultdict(set)
    for n, g in group.items():
        phys["aoi32" if cells[n]["type"] in AOI_BOARD else "nand2"].add(g)
    types = Counter(c["type"] for c in cells.values())
    latch_groups = Counter()
    for c in cells.values():
        if c["type"] == "LATCH":
            latch_groups[(str(c["connections"]["EN"][0]), str(c["connections"]["S"][0]))] += 1
    n_aoi = len(phys["aoi32"]) + types["RSL"]
    n_nand = len(phys["nand2"])
    boards = {
        "aoi32 (5 gates)": math.ceil(n_aoi / 5),
        "nand2 (10 gates)": math.ceil(n_nand / 10),
        "latch8": sum(math.ceil(v / 8) for v in latch_groups.values()),
        "dec38": types["DEC38"],
        "alu_slice_e": types["ALU_SLICE_E"],
        "alu_slice_o": types["ALU_SLICE_O"],
        "add4": types["ADD4"],
        "cmp7": types["CMP7"],
        "mux5x4": types["MUX5X4"],
    }
    rep = []
    rep.append("cell views after folding: " + ", ".join(f"{k} {v}" for k, v in sorted(types.items())))
    rep.append("folding: " + ", ".join(f"{v} {k}" for k, v in stats.items()))
    rep.append("remaining inverters are fed by: " + stats_inv)
    rep.append(f"physical gates: AOI 3x2 {len(phys['aoi32'])} (+{types['RSL']} RS flops) -> {n_aoi}; 2-input {n_nand}")
    rep.append(f"latch bits {types['LATCH']} in {len(latch_groups)} (enable, set) groups: "
               + " ".join(str(v) for v in sorted(latch_groups.values(), reverse=True)))
    rep.append("boards: " + ", ".join(f"{k} {v}" for k, v in boards.items()) + f"; total {sum(boards.values())}")
    print("\n".join(rep))
    open(os.path.join(out, "boards.txt"), "w").write("\n".join(rep) + "\n")
    # ---------------- netlist ----------------
    write_netlist(m, cells, os.path.join(out, "cpu_c.v"), probes=False)
    en_nets = write_netlist(m, cells, os.path.join(out, "cpu_c_probe.v"), probes=True)
    en_nets = {p: (bitnames[b] if bitnames.get(b) == "clk_sel" else b) for p, b in en_nets.items()}   # named nets by name
    json.dump(en_nets, open(os.path.join(out, "en_probes.json"), "w"), indent=1)

def write_netlist(m, cells, fn, probes):
    name = {}
    port_bits = []
    for pn, pv in m["ports"].items():
        for i, b in enumerate(pv["bits"]):
            ref = f"{pn}[{i}]" if len(pv["bits"]) > 1 else pn
            port_bits.append((pn, pv["direction"], ref, b))
    assigns = []
    for pn, dirn, ref, b in port_bits:
        if dirn == "input" and b not in name: name[b] = ref
    for pn, dirn, ref, b in port_bits:
        if dirn == "output":
            if isinstance(b, str): assigns.append(f"  assign {ref} = 1'b{b if b in '01' else '0'};")
            elif b not in name: name[b] = ref
            else: assigns.append(f"  assign {ref} = {name[b]};")
    probe_ports = {}
    if probes:
        for n, c in sorted(cells.items()):
            if c["type"] == "LATCH":
                b = c["connections"]["EN"][0]
                if isinstance(b, int) and b not in probe_ports:
                    if b in name:      # already a port (clk)
                        probe_ports[b] = name[b]
                    else:
                        probe_ports[b] = f"en_probe_{len(probe_ports)}"; name[b] = probe_ports[b]
    def bitname(b):
        if isinstance(b, str): return "1'b" + (b if b in "01" else "0")
        if b not in name: name[b] = "clk_sel" if m["_bitnames"].get(b) == "clk_sel" else f"n{b}"
        return name[b]
    # readable instance names for latches / RS flops: the register bit they drive
    bitnames = m["_bitnames"]
    used = set()
    def inst_name(n, c):
        if c["type"] == "LATCH" and not n.startswith("$"):
            base = "L_" + re.sub(r"\$_DLATCH\w*$", "", n.lstrip("\\"))
        elif c["type"] in ("LATCH", "RSL"):
            for pin in ("Q", "QN"):
                b = c["connections"].get(pin, [None])[0]
                if b in bitnames:
                    base = ("L_" if c["type"] == "LATCH" else "RS_") + bitnames[b] + ("_n" if pin == "QN" else "")
                    break
            else:
                base = n
        else:
            base = "u_" + n.lstrip("\\$")
        safe = "".join(ch if ch.isalnum() or ch == "_" else "_" for ch in base).strip("_")
        while safe in used: safe += "_"
        used.add(safe)
        return safe
    inst = []
    for n, c in sorted(cells.items()):
        conns = []
        for p, v in c["connections"].items():
            if not v: continue
            conns.append(f".{p}({bitname(v[0])})")
        safe = inst_name(n, c)
        inst.append(f"  {c['type']} {safe} ({', '.join(conns)});")
    ports = []
    decl = []
    for pn, pv in m["ports"].items():
        w = len(pv["bits"])
        decl.append(f"  {pv['direction']} {'[' + str(w - 1) + ':0] ' if w > 1 else ''}{pn};")
        ports.append(pn)
    extra = [p for p in probe_ports.values() if p.startswith("en_probe_")]
    for p in extra:
        decl.append(f"  output {p};"); ports.append(p)
    portset = set(v for v in name.values() if "[" in v or v in m["ports"] or v in extra)
    wires = sorted(set(v for v in name.values() if v not in portset and not v.split("[")[0] in m["ports"]))
    txt = [f"module Cpu ({', '.join(ports)});"] + decl + [f"  wire {w};" for w in wires] + assigns + inst + ["endmodule"]
    open(fn, "w").write("\n".join(txt) + "\n")
    return {v: k for k, v in probe_ports.items()}

if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
