def rtl_slice(v):
    n = lambda x: 1 - x
    a = (v["inv_a_in"] & n(v["a_in"])) | (v["inv_a_in_n"] & v["a_in"])
    b = (v["inv_b_in"] & n(v["b_in"])) | (v["inv_b_in_n"] & v["b_in"])
    c = v["c_in"]
    onand = n(a & b & c & v["nand_en"]); onor = n(a | b | c | v["nor_en_n"])
    fo = onor | (a & b & onand & v["and1_en"]) | (a & c & onand) | (b & c & onand) | (v["rol_en"] & v["a_prev_n"]) | (v["ror_en"] & v["a_next_n"])
    cor = (a & b & v["cout_0_n"]) | (a & c & v["cout_0_n"]) | (b & c & v["cout_0_n"]) | v["cout_1"]
    return {"o_out": n(fo), "c_out": cor, "a_n_out": n(v["a_in"])}
