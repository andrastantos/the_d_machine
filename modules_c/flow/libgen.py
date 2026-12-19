#!/usr/bin/python3
"""
Write the option-C Liberty library from char.json (charlib.py).

usage: libgen.py char.json out.lib

Units: ns, pF, area in boards. Every input pin's capacitance includes WIRE_PF for the board trace, edge
connector and backplane share.

Storage cells are written as an STA view: the latch bit (LATCH) is a rising-edge flip-flop clocked by its EN
pin. The STA script puts an ideal clock on every EN pin whose rising edge stands for the end of the latch's
phase; the enable's real delay from clk is added as clock latency. That is pessimistic (no time borrowing): a
latch must have its data settled when its phase ends, and its output only counts as launched then.
"""
import os
TEMP = float(os.environ.get("CHAR_TEMP", "25"))   # only labels the library
import json, sys, math

WIRE_PF = 3.0

AOI_SHAPES = {   # name: products (pin names); Y = OR of products (AO..), YN its complement (AOI..)
    "222": [["A1", "A2"], ["B1", "B2"], ["C1", "C2"]],
    "221": [["A1", "A2"], ["B1", "B2"], ["C"]],
    "211": [["A1", "A2"], ["B"], ["C"]],
    "22": [["A1", "A2"], ["B1", "B2"]],
    "21": [["A1", "A2"], ["B"]],
}
OR_SHAPES = {"3": [["A"], ["B"], ["C"]], "2": [["A"], ["B"]]}

def fmt_list(xs):
    return '"' + ", ".join(f"{x:g}" for x in xs) + '"'

def fix_nan(tab):
    """Replace missing entries (an edge that never happened at that point) by the neighbour in the same row."""
    out = []
    for row in tab:
        r = list(row)
        for i, v in enumerate(r):
            if v is None or (isinstance(v, float) and math.isnan(v)):
                good = [x for x in r if not (x is None or (isinstance(x, float) and math.isnan(x)))]
                r[i] = max(good) if good else 0.0
        out.append(r)
    return out

class Lib:
    def __init__(self, char):
        self.c = char
        self.out = []
        self.templates = {}

    def tmpl(self, slews, loads):
        key = (tuple(slews), tuple(loads))
        if key not in self.templates:
            self.templates[key] = f"tbl_{len(self.templates)}"
        return self.templates[key]

    def timing(self, arc, related, sense=None, ttype=None, only=None, indent="      "):
        """only: 'rise' / 'fall' to write one output edge (preset/clear arcs)."""
        t = self.tmpl(arc["slews"], arc["loads"])
        s = [f"{indent}timing () {{", f'{indent}  related_pin : "{related}";']
        if ttype: s.append(f"{indent}  timing_type : {ttype};")
        if sense: s.append(f"{indent}  timing_sense : {sense};")
        for k in ("cell_rise", "rise_transition", "cell_fall", "fall_transition"):
            if only and not k.startswith(("cell_" + only, only)): continue
            tab = fix_nan(arc[k])
            s.append(f"{indent}  {k} ({t}) {{")
            s.append(f"{indent}    index_1 ({fmt_list(arc['slews'])});")
            s.append(f"{indent}    index_2 ({fmt_list(arc['loads'])});")
            s.append(f"{indent}    values ( " + ", \\\n".join(f"{indent}      " * (j > 0) + fmt_list(r) for j, r in enumerate(tab)) + " );")
            s.append(f"{indent}  }}")
        s.append(f"{indent}}}")
        return s

    def pin_in(self, name, cap, extra=()):
        return [f"    pin ({name}) {{", "      direction : input;", f"      capacitance : {cap + WIRE_PF:.3f};", *extra, "    }"]

    def comb_cell(self, name, area, pins, func, arc, sense, cap, comment):
        s = [f"  /* {comment} */", f"  cell ({name}) {{", f"    area : {area:g};"]
        for p in pins: s += self.pin_in(p, cap)
        s += ["    pin (Y) {", "      direction : output;", f'      function : "{func}";']
        for p in pins: s += self.timing(arc, p, sense)
        s += ["    }", "  }"]
        self.out += s

    def gates(self):
        g, n = self.c["aoi32"], self.c["nand2"]
        cap_g = max(v[0] for v in g["caps"].values())
        cap_n = max(v[0] for v in n["caps"].values())
        for shp, prods in AOI_SHAPES.items():
            pins = [p for pr in prods for p in pr]
            f = " | ".join("(" + " & ".join(pr) + ")" if len(pr) > 1 else pr[0] for pr in prods)
            self.comb_cell(f"AO{shp}", 0.2, pins, f, g["Y"], "positive_unate", cap_g,
                           f"AOI 3x2 board gate, OUT output, products {shp}")
            self.comb_cell(f"AOI{shp}", 0.2, pins, f"!({f})", g["YN"], "negative_unate", cap_g,
                           f"AOI 3x2 board gate, ~OUT output, products {shp}")
        for shp, prods in OR_SHAPES.items():
            pins = [pr[0] for pr in prods]
            f = " | ".join(pins)
            self.comb_cell(f"OR{shp}", 0.2, pins, f, g["Y"], "positive_unate", cap_g, "AOI 3x2 board gate, OUT output")
            self.comb_cell(f"NOR{shp}", 0.2, pins, f"!({f})", g["YN"], "negative_unate", cap_g, "AOI 3x2 board gate, ~OUT output")
        self.comb_cell("AND2", 0.1, ["A", "B"], "A & B", n["Y"], "positive_unate", cap_n, "2-input board gate, OUT output")
        self.comb_cell("NAND2", 0.1, ["A", "B"], "!(A & B)", n["YN"], "negative_unate", cap_n, "2-input board gate, ~OUT output")
        self.comb_cell("BUF", 0.1, ["A"], "A", n["Y"], "positive_unate", cap_n, "2-input board gate, B tied high, OUT output")
        self.comb_cell("INV", 0.1, ["A"], "!A", n["YN"], "negative_unate", cap_n, "2-input board gate, B tied high, ~OUT output")

    def latch(self):
        L = self.c["latch8"]
        caps = {k: v[0] for k, v in L["caps"].items()}
        sh = L["constraints"]
        en_share = caps["en"] / 8      # one bit's share of the board's EN load (8 PNP bases + the EN inverter)
        # EN and S are common to the board: each bit carries an eighth of the board's load. A board with unused bits
        # still has all eight on its EN and S; sta_run.py adds their share to the net (the board loads in the header).
        # Q is driven from QN inside the board, so EN->Q depends on QN's load too. LATCH is timed with QN at the middle
        # bucket; LATCH_QN<b> with QN at bucket b (sta_run.py swaps each instance to the cell for its QN load).
        variants = [("LATCH", L["en_q"]["Q"])]
        mid = str(L.get("q_nominal", 100))
        for b, arc in L.get("en_q_by_qn", {}).items():
            if b != mid: variants.append((f"LATCH_QN{b}", arc))
        for cell, q_arc in variants:
            self.latch_cell(L, caps, sh, en_share, cell, q_arc)

    def latch_cell(self, L, caps, sh, en_share, cell, q_arc):
        s = ["  /* One bit of the 8-bit latch board, as a flip-flop for STA (see the file header).",
             "     Board: Q = D EN + Q /EN + D Q + S; QN = NOT Q. EN and S are common to the 8 bits of a board.",
             f"     EN->Q timed with QN loaded {cell[8:] or L.get('q_nominal', 'like Q')} pF.",
             f"     Board loads: EN {caps['en']:.3f} pF, S {caps['s']:.3f} pF; each bit's pin has an eighth. */",
             f"  cell ({cell}) {{", "    area : 0.125;",
             '    ff (IQ, IQN) {', '      clocked_on : "EN";', '      next_state : "D";', '      preset : "S";', "    }"]
        s += self.pin_in("D", caps["d0"], [
            "      timing () {", '        related_pin : "EN";', "        timing_type : setup_rising;",
            f"        rise_constraint (scalar) {{ values (\"{sh['setup_rise']:g}\"); }}",
            f"        fall_constraint (scalar) {{ values (\"{sh['setup_fall']:g}\"); }}", "      }",
            "      timing () {", '        related_pin : "EN";', "        timing_type : hold_rising;",
            f"        rise_constraint (scalar) {{ values (\"{sh['hold_rise']:g}\"); }}",
            f"        fall_constraint (scalar) {{ values (\"{sh['hold_fall']:g}\"); }}", "      }"])
        s += self.pin_in("EN", en_share, ["      clock : true;"])
        s += self.pin_in("S", caps["s"] / 8)
        for o, f, pre in (("Q", "IQ", "rise"), ("QN", "IQN", "fall")):
            s += [f"    pin ({o}) {{", "      direction : output;", f'      function : "{f}";']
            s += self.timing(q_arc if o == "Q" else L["en_q"][o], "EN", None, "rising_edge")
            s += self.timing(L["s_" + o], "S", "positive_unate" if o == "Q" else "negative_unate", "preset", only=pre)
            s += ["    }"]
        s += ["  }"]
        self.out += s

    def rs(self):
        """RS flip-flop built from one AOI 3x2 gate with feedback: Q = S + Q R_N (R_N from R's driver)."""
        g = self.c["aoi32"]
        cap_g = max(v[0] for v in g["caps"].values())
        s = ["  /* RS flop: one AOI 3x2 board gate with feedback, Q = S + Q /R (set wins). */",
             "  cell (RSL) {", "    area : 0.2;",
             '    latch (IQ, IQN) {', '      preset : "S";', '      clear : "R";', "      clear_preset_var1 : H;", "    }"]
        s += self.pin_in("S", cap_g) + self.pin_in("R", cap_g)
        s += ["    pin (Q) {", "      direction : output;", '      function : "IQ";']
        s += self.timing(g["Y"], "S", "positive_unate", "preset", only="rise")
        s += self.timing(g["Y"], "R", "negative_unate", "clear", only="fall")
        s += ["    }", "  }"]
        self.out += s

    def dec(self):
        D = self.c["dec38"]
        caps = {k: v[0] for k, v in D["caps"].items()}
        names = {"a": "A", "b": "B", "c": "C", "en2": "EN2", "en3": "EN3", "n_en0": "EN0N", "n_en1": "EN1N"}
        s = ["  /* 3-to-8 decoder board (modules/demux_8). Output k is selected by address 7-k (inverted address). */",
             "  cell (DEC38) {", "    area : 1;"]
        for k, n in names.items():
            s += self.pin_in(n, caps.get(k, caps["en2"]))
        for k in range(8):
            addr = 7 - k
            lits = [("A" if addr & 1 else "!A"), ("B" if addr & 2 else "!B"), ("C" if addr & 4 else "!C")]
            f = " & ".join(["EN2", "EN3", "!EN0N", "!EN1N"] + lits)
            s += [f"    pin (O{k}) {{", "      direction : output;", f'      function : "{f}";']
            for j, pn in enumerate("ABC"):
                pos = bool(addr >> j & 1)
                arc = D["arcs"][pn.lower() + (">pos" if pos else ">neg")]
                s += self.timing(arc, pn, "positive_unate" if pos else "negative_unate")
            for pn in ("EN2", "EN3"): s += self.timing(D["arcs"]["en2"], pn, "positive_unate")
            for pn in ("EN0N", "EN1N"): s += self.timing(D["arcs"]["n_en0"], pn, "negative_unate")
            s += ["    }"]
        s += ["  }"]
        self.out += s

    def slice(self, board, cell):
        """ALU slice board (alu_slice_e / alu_slice_o): carry alternates polarity from bit to bit."""
        A = self.c[board]
        caps = {k: v[0] for k, v in A["caps"].items()}
        a = "((inv_a_in & !a_in) | (inv_a_in_n & a_in))"
        b = "((inv_b_in & !b_in) | (inv_b_in_n & b_in))"
        if board == "alu_slice_e":
            cc, c0n, c1 = "c_in", "cout_0_n", "cout_1"
        else:
            cc, c0n, c1 = "!c_in_n", "!cout_0", "!cout_1_n"
        onand = f"!({a} & {b} & c_in & nand_en)"
        onor = f"!({a} | {b} | c_in | nor_en_n)"
        o = (f"!(({onor}) | ({a} & {b} & ({onand}) & and1_en) | ({a} & c_in & ({onand})) | ({b} & c_in & ({onand}))"
             f" | (rol_en & a_prev_n) | (ror_en & a_next_n))")
        c = f"({a} & {b} & {c0n}) | ({a} & {cc} & {c0n}) | ({b} & {cc} & {c0n}) | {c1}"
        funcs = {"o_out": o, "o_out_n": f"!({o})", "c_out": c, "c_out_n": f"!({c})", "a_n_out": "!a_in"}
        s = [f"  /* ALU bit-slice board {board} (RTL Board_AluBitSlice; carry polarity alternates, see gen_boards.py). */",
             f"  cell ({cell}) {{", "    area : 1;"]
        for p, cp in caps.items(): s += self.pin_in(p, cp)
        for o_, f in funcs.items():
            s += [f"    pin ({o_}) {{", "      direction : output;", f'      function : "{f}";']
            for key, arc in A["arcs"].items():
                i_, oo = key.split(">")
                if oo == o_: s += self.timing(arc, i_, arc["sense"])
            s += ["    }"]
        s += ["  }"]
        self.out += s

    def mmu(self, board, cell):
        """MMU boards (gen_boards.py add4, cmp7): functions as the boards compute them, from their pins."""
        if board not in self.c:
            return
        A = self.c[board]
        caps = {k: v[0] for k, v in A["caps"].items()}
        x = lambda u, v: f"(({u} & !{v}) | (!{u} & {v}))"            # XOR without ^ (the flow's parsers)
        funcs = {}
        if board == "add4":
            c, cn = "ci", "ci_n"
            for i in range(4):
                og = f"(b{i} & en)"
                p = f"((a{i} & !{og}) | (an{i} & {og}))"
                funcs[f"sn{i}"] = f"!(({p} & {cn}) | (!{p} & {c}))"
                funcs[f"s{i}"] = f"!({funcs[f'sn{i}']})"
                if i % 2 == 0:
                    fast = f"!((a{i} & {og}) | ({p} & {c}))"; c, cn = f"!({fast})", fast
                else:
                    fast = f"!((an{i} & !{og}) | ({p} & {cn}))"; c, cn = fast, f"!({fast})"
            funcs["co"], funcs["co_n"] = c, cn
            comment = "MMU offset adder board add4: s = a + (b AND en) + ci, 4 bits (sn = NOT s); an = NOT a, ci_n = NOT ci"
        else:
            maj = lambda u, v, w: f"(({u} & {v}) | ({u} & {w}) | ({v} & {w}))"
            cc = "(a0 & ln0)"
            for i in range(1, 7):
                cc = f"!{maj(f'an{i}', f'l{i}', '!(' + cc + ')')}" if i % 2 else maj(f"a{i}", f"ln{i}", cc)
            funcs["over"], funcs["over_n"] = cc, f"!({cc})"
            comment = "MMU limit compare board cmp7: over = a > l over 7 bits; inputs alternate polarity (an, ln = complements)"
        s = [f"  /* {comment} */", f"  cell ({cell}) {{", "    area : 1;"]
        for p_, cp in caps.items(): s += self.pin_in(p_, cp)
        for o_, f in funcs.items():
            s += [f"    pin ({o_}) {{", "      direction : output;", f'      function : "{f}";']
            for key, arc in A["arcs"].items():
                i_, oo = key.split(">")
                if oo == o_: s += self.timing(arc, i_, arc["sense"])
            s += ["    }"]
        s += ["  }"]
        self.out += s

    def mux(self):
        """Mux board (gen_boards.py mux5x4): y_b = OR over k of (dk_b & sk), yn_b its complement. Every data input
        has bit 0's d0 arc, every select bit 0's s0 arc (the same gate)."""
        if "mux5x4" not in self.c:
            return
        M = self.c["mux5x4"]
        s = ["  /* Mux board mux5x4: four one-hot 5-way muxes, y_b = d0_b s0 | ... | d4_b s4, yn_b = NOT y_b;",
             "     the selects s0..s4 are shared by the four bits (their capacitance is the board's). */",
             "  cell (MUX5X4) {", "    area : 1;"]
        for k in range(5): s += self.pin_in(f"s{k}", M["caps"]["s"][0])
        for b in range(4):
            for k in range(5): s += self.pin_in(f"d{k}_{b}", M["caps"]["d"][0])
        for b in range(4):
            f = " | ".join(f"(d{k}_{b} & s{k})" for k in range(5))
            for o, func, key in ((f"y{b}", f, "y0"), (f"yn{b}", f"!({f})", "yn0")):
                s += [f"    pin ({o}) {{", "      direction : output;", f'      function : "{func}";']
                for k in range(5):
                    a = M["arcs"][f"d0_0>{key}"]; s += self.timing(a, f"d{k}_{b}", a["sense"])
                    a = M["arcs"][f"s0>{key}"]; s += self.timing(a, f"s{k}", a["sense"])
                s += ["    }"]
        s += ["  }"]
        self.out += s

    def write(self, fn):
        self.gates(); self.latch(); self.rs(); self.dec()
        self.slice("alu_slice_e", "ALU_SLICE_E"); self.slice("alu_slice_o", "ALU_SLICE_O")
        self.mmu("add4", "ADD4"); self.mmu("cmp7", "CMP7"); self.mux()
        head = ["/* Option-C board library for the TDM CPU (fake cells built from the KiCad boards, characterized",
                "   with ngspice at 3.3 V, 25 C). Generated by libgen.py; see its header for the storage-cell model. */",
                "library (tdm_c) {",
                "  delay_model : table_lookup;", '  time_unit : "1ns";', '  voltage_unit : "1V";', '  current_unit : "1mA";',
                '  pulling_resistance_unit : "1kohm";', '  leakage_power_unit : "1mW";', "  capacitive_load_unit (1, pf);",
                "  nom_process : 1;", "  nom_voltage : 3.3;", f"  nom_temperature : {TEMP:g};",
                f"  operating_conditions (typ) {{ process : 1; voltage : 3.3; temperature : {TEMP:g}; }}",
                "  default_operating_conditions : typ;",
                "  input_threshold_pct_rise : 50;", "  input_threshold_pct_fall : 50;",
                "  output_threshold_pct_rise : 50;", "  output_threshold_pct_fall : 50;",
                "  slew_lower_threshold_pct_rise : 20;", "  slew_upper_threshold_pct_rise : 80;",
                "  slew_lower_threshold_pct_fall : 20;", "  slew_upper_threshold_pct_fall : 80;",
                "  slew_derate_from_library : 1;",
                "  default_max_transition : 400;", "  default_fanout_load : 1;", "  default_inout_pin_cap : 3;",
                "  default_input_pin_cap : 3;", "  default_output_pin_cap : 0;", "  default_cell_leakage_power : 0;"]
        for (sl, ld), name in self.templates.items():
            head += [f"  lu_table_template ({name}) {{", "    variable_1 : input_net_transition;",
                     "    variable_2 : total_output_net_capacitance;", f"    index_1 ({fmt_list(sl)});",
                     f"    index_2 ({fmt_list(ld)});", "  }"]
        open(fn, "w").write("\n".join(head + self.out + ["}"]) + "\n")

if __name__ == "__main__":
    Lib(json.load(open(sys.argv[1]))).write(sys.argv[2])
