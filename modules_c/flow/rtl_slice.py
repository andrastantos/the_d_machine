"""Reference model of the RTL Board_AluBitSlice (synth/build/Cpu.sv) and of the two board variants."""

def rtl_slice(v, c_carry=None):
    """v: pin values of the RTL slice. c_carry: carry in seen by the carry logic, if different from c_in."""
    n = lambda x: 1 - x
    a = (v["inv_a_in"] & n(v["a_in"])) | (v["inv_a_in_n"] & v["a_in"])
    b = (v["inv_b_in"] & n(v["b_in"])) | (v["inv_b_in_n"] & v["b_in"])
    c = v["c_in"]
    cc = c if c_carry is None else c_carry
    onand = n(a & b & c & v["nand_en"]); onor = n(a | b | c | v["nor_en_n"])
    fo = onor | (a & b & onand & v["and1_en"]) | (a & c & onand) | (b & c & onand) | (v["rol_en"] & v["a_prev_n"]) | (v["ror_en"] & v["a_next_n"])
    cor = (a & b & v["cout_0_n"]) | (a & cc & v["cout_0_n"]) | (b & cc & v["cout_0_n"]) | v["cout_1"]
    return {"o_out": n(fo), "c_out": cor, "a_n_out": n(v["a_in"])}

def slice_e(v):
    r = rtl_slice(v)
    return {**r, "o_out_n": 1 - r["o_out"], "c_out_n": 1 - r["c_out"]}

def slice_o(v):
    w = dict(v, cout_0_n=1 - v["cout_0"], cout_1=1 - v["cout_1_n"])
    r = rtl_slice(w, c_carry=1 - v["c_in_n"])
    return {**r, "o_out_n": 1 - r["o_out"], "c_out_n": 1 - r["c_out"]}

SLICE_MODEL = {"alu_slice_e": slice_e, "alu_slice_o": slice_o}
# complementary input pairs: a realistic pattern keeps them complementary
SLICE_PAIRS = {"alu_slice_e": [("inv_a_in", "inv_a_in_n"), ("inv_b_in", "inv_b_in_n")],
               "alu_slice_o": [("inv_a_in", "inv_a_in_n"), ("inv_b_in", "inv_b_in_n"), ("c_in", "c_in_n")]}

# ---- MMU boards (gen_boards.py add4, cmp7) ----
def add4(v):
    """s = a + (b AND en) + ci over 4 bits; an_i and ci_n are taken as the board sees them (the carry gates of odd
    bits use the inverted carry, the sum gates both polarities)."""
    n = lambda x: 1 - x
    r, c, cn = {}, v["ci"], v["ci_n"]
    for i in range(4):
        a, an = v[f"a{i}"], v[f"an{i}"]
        og = v[f"b{i}"] & v["en"]; ogn = n(og)
        p = (a & ogn) | (an & og); pn = n(p)
        r[f"sn{i}"] = n((p & cn) | (pn & c)); r[f"s{i}"] = n(r[f"sn{i}"])
        if i % 2 == 0:
            fast = n((a & og) | (p & c)); c, cn = n(fast), fast          # cn (fast), c (slow)
        else:
            fast = n((an & ogn) | (p & cn)); c, cn = fast, n(fast)       # c (fast), cn (slow)
    r["co"], r["co_n"] = c, cn
    return r

def cmp7(v):
    n = lambda x: 1 - x
    maj = lambda x, y, z: (x & y) | (x & z) | (y & z)
    ccn = n(v["a0"] & v["ln0"])
    cc = n(ccn)
    for i in range(1, 7):
        if i % 2:
            cc = n(maj(v[f"an{i}"], v[f"l{i}"], ccn)); ccn = n(cc)
        else:
            ccn = n(maj(v[f"a{i}"], v[f"ln{i}"], cc)); cc = n(ccn)
    return {"over": cc, "over_n": ccn}

SLICE_MODEL.update({"add4": add4, "cmp7": cmp7})
SLICE_PAIRS.update({"add4": [(f"a{i}", f"an{i}") for i in range(4)] + [("ci", "ci_n")], "cmp7": []})

# ---- mux board (gen_boards.py mux5x4) ----
def mux5x4(v):
    r = {}
    for b in range(4):
        y = 0
        for k in range(5): y |= v[f"d{k}_{b}"] & v[f"s{k}"]
        r[f"y{b}"], r[f"yn{b}"] = y, 1 - y
    return r

SLICE_MODEL["mux5x4"] = mux5x4
SLICE_PAIRS["mux5x4"] = []
