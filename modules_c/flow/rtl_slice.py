"""Reference model of the RTL AluBitSlice (synth/build/Cpu.sv) and of the two board variants."""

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
