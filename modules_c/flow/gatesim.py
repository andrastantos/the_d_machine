"""Gate-level simulation of the mapped netlist with SDF delays, compared with the RTL model.

Usage: gatesim.py <lib> <synth dir> <out dir> [test ...]

  1. libverilog.py makes the cell models from <lib>.
  2. OpenSTA writes the SDF for <synth dir>/cpu_c.v: pass 1's clocks and input slews, the QN-load latch variants
     (replace_cell), the latch boards' unused EN load (set_load), preset/clear arcs on. The SDF is made Icarus-readable: (min::max) -> (min:max:max), the
     latches' edge qualifiers dropped, and a D -> Q path added to each latch with its EN -> Q delay (the library
     has no D -> Q arc: it times the latch as a flop). TYP=min picks the min delays instead.
  3. Each test program runs on the RTL (rtl/tb_fetch_av.py, or rtl/tb_cpu.py for tb_cpu) and on the netlist
     (tb_gate.v); the fetches and writes, with the phase each happens in, must match.

Environment: TYP=max|min (delays), INIT=rand|0|1|x (power-up state of the storage bits), SEED (for rand),
BUS=rand|x (the data bus while no valid word is on it).

Reset: the testbench's rst is CPU_RST at the clock board, released RST_AT ns after clk rises (default 85: the
synchronizer releases it 76-89 ns after sys_clk1, and clk rises 1-6 ns after sys_clk1). Each load on the CPU's rst
then releases after a delay of its own, the backplane's: a latch8 board (the latches on rst grouped by enable, 8 to a
board) shares one, every gate input and the phase_fault flop has its own. RST_SKEW=lo:hi gives the range (default
14:96, so the loads release 99-181 ns after clk, as flow/rst_backplane.py finds with the loads spread out);
RST_SPREAD=rand (default: uniform in the range, seeded by RST_SEED, default SEED), min or max (every load at that
end), or none (one rst, no delays). RST_SKEW_GATE=lo:hi gives the gate inputs and the phase_fault flop a range of
their own (default RST_SKEW's). With rand, RST_ORDERS more release orders (default 8, seeds RST_SEED+1 on) each
run RST_ORDER_TEST (default tb_cpu): the order only matters while the CPU comes out of reset. The delays are listed in <out dir>/rst_release.txt.

Tests: tb_cpu, av1..av4, memdest, intpend, istat, av_noclear (sources in ../rtl). Default: all.
Results in <out dir>/gatesim.txt; per test: <test>.rtl.log, <test>.gate.log.
"""
import os, re, subprocess, sys

HERE = os.path.dirname(os.path.abspath(__file__))
RTL = os.path.normpath(os.path.join(HERE, "..", "..", "rtl"))
STA = "/opt/asic_tools/opensta/bin/sta"
TOOLS = os.path.expanduser("~/tdm-tools/bin")
OSS = "/opt/asic_tools/oss-cad-suite/bin"
TYP = os.environ.get("TYP", "max")
INIT = os.environ.get("INIT", "rand")          # power-up state of the storage bits: rand, 0, 1 or x
SEED = int(os.environ.get("SEED", "1"))
RST_AT = float(os.environ.get("RST_AT", "85"))   # ns after clk rises that CPU_RST is released, at the clock board
RST_SKEW = [float(x) for x in os.environ.get("RST_SKEW", "14:96").split(":")]   # each load's further delay, ns
RST_SPREAD = os.environ.get("RST_SPREAD", "rand")   # rand, min, max or none
RST_SEED = int(os.environ.get("RST_SEED", str(SEED)))
RST_ORDERS = int(os.environ.get("RST_ORDERS", "8"))   # more random release orders, RST_SEED+1 on
RST_ORDER_TEST = os.environ.get("RST_ORDER_TEST", "tb_cpu")   # the program each of them runs
RST_SKEW_GATE = [float(x) for x in os.environ.get("RST_SKEW_GATE", "%g:%g" % tuple(RST_SKEW)).split(":")]  # the gate loads' range
BUS = os.environ.get("BUS", "rand")            # data bus while not valid: rand (garbage, 0xffff when idle) or x

AV = {"av1": "--defsym EXPECT_PC=0x1201", "av2": "--defsym EXPECT_PC=0x1103 --defsym DATA_AV=1",
      "av3": "--defsym EXPECT_PC=0x1201 --defsym OFFSET=3",
      "av4": "--defsym EXPECT_PC=0x1103 --defsym DATA_AV=1 --defsym OFFSET=3"}
TESTS = ["tb_cpu", "av1", "av2", "av3", "av4", "memdest", "intpend", "istat", "av_noclear"]

def sh(cmd, **kw):
    r = subprocess.run(cmd, shell=True, capture_output=True, text=True, **kw)
    if r.returncode: sys.exit(f"failed: {cmd}\n{r.stdout}\n{r.stderr}")
    return r.stdout

def image(test, out):
    """test program -> (hex file for $readmemh, binary for tb_fetch_av.py or None)"""
    words = {}
    binf = None
    if test == "tb_cpu":
        sys.path.insert(0, RTL)
        import tb_cpu
        base, ws = tb_cpu.assemble(tb_cpu.bct_code)
        words = {base + i: w for i, w in enumerate(ws)}
        words[0] = 0x1000
    else:
        src = "av.s" if test in AV else test + ".s"
        o = os.path.join(out, test)
        sh(f"{TOOLS}/tdm-elf-as {AV.get(test, '')} -o {o}.o {RTL}/{src} && {TOOLS}/tdm-elf-ld -Ttext=0 -e 0 -o {o}.elf {o}.o"
           f" && {TOOLS}/tdm-elf-objcopy -O binary {o}.elf {o}.bin")
        binf = o + ".bin"
        data = open(binf, "rb").read()
        words = {i // 2: data[i] | data[i + 1] << 8 for i in range(0, len(data) - 1, 2)}
    hexf = os.path.join(out, test + ".hex")
    with open(hexf, "w") as f:
        for a in sorted(words):
            f.write(f"@{a:04x} {words[a] & 0xffff:04x}\n")
    return hexf, binf

def rtl_events(log):
    """RTL log -> [(phase, kind, addr, data)]; the RTL phase is 10 time units, starting at clk's rise."""
    ev, last_rd = [], None
    for l in open(log):
        m = re.match(r"(\d+): Reading MEM\[0x([0-9a-f]+)\] -> (0x[0-9a-f]+|NONE)", l)
        if m: last_rd = (int(m.group(1)), int(m.group(2), 16), m.group(3)); continue
        m = re.match(r"(\d+): FETCHING INSTRUCTION", l)
        if m and last_rd:
            e = (int(m.group(1)) // 10, "FETCH", last_rd[1], last_rd[2])
        else:
            m = re.match(r"(\d+): Writing MEM\[0x([0-9a-f]+)\] = (0x[0-9a-f]+|NONE)", l)
            if not m: continue
            e = (int(m.group(1)) // 10, "WRITE", int(m.group(2), 16), m.group(3))
        d = e[3]
        e = (e[0], e[1], e[2], int(d, 16) if d != "NONE" else None)
        if e not in ev: ev.append(e)
    return ev

def gate_events(log):
    ev = []
    for l in open(log):
        m = re.match(r"(\d+) (FETCH|WRITE) ([0-9a-fx]{4}) ([0-9a-fxz]{4})$", l.strip())
        if not m: continue
        a = int(m.group(3), 16) if "x" not in m.group(3) else None
        d = int(m.group(4), 16) if re.fullmatch(r"[0-9a-f]{4}", m.group(4)) else None
        ev.append((int(m.group(1)), m.group(2), a, d))
    return ev

def sdf(lib, synth, out):
    p1 = open(os.path.join(synth, "pass1.tcl")).read()
    tcl = [f"read_liberty {lib}", f"read_verilog {synth}/cpu_c.v", "link_design Cpu",
           "set sta_preset_clear_arcs_enabled 1"]
    tcl += re.findall(r"^replace_cell (?!en_probe)\S+ \S+$", p1, re.M)
    tcl += re.findall(r"^(?:create_clock|set_input_transition|set_propagated_clock) .*$", p1, re.M)
    # the latch boards' unused bits on the enable nets (pass 2 names the nets as cpu_c.v does)
    tcl += re.findall(r"^set_load .*$", open(os.path.join(synth, "pass2.tcl")).read(), re.M)
    tcl += [f"write_sdf -digits 3 -divider / {out}/cpu.sta.sdf", "exit"]
    open(f"{out}/sdf.tcl", "w").write("\n".join(tcl) + "\n")
    sh(f"{STA} -no_init -exit {out}/sdf.tcl")
    s = open(f"{out}/cpu.sta.sdf").read()
    s = re.sub(r"^\s*\(INTERCONNECT [^\n]*\(0\.000::0\.000\)\)\n", "", s, flags=re.M)
    s = re.sub(r"^ \((?:VOLTAGE|PROCESS|TEMPERATURE) .*\n", "", s, flags=re.M)
    s = re.sub(r"\n  \(TIMINGCHECK\n.*?\n  \)", "", s, flags=re.S)     # no timing checks in the models
    s = re.sub(r" \(CELL\n  \(CELLTYPE \"\w+\"\)\n  \(INSTANCE\)\n  \(DELAY\n   \(ABSOLUTE\n   \)\n  \)\n \)\n", "", s)
    s = re.sub(r"\((?:posedge|negedge) (\w+)\)", r"\1", s)
    pick = (lambda a, b: a) if TYP == "min" else (lambda a, b: b)
    s = re.sub(r"\(([-\d.]+)::([-\d.]+)\)", lambda m: f"({m.group(1)}:{pick(m.group(1), m.group(2))}:{m.group(2)})", s)
    # latches: D -> Q/QN with the EN -> Q/QN delays
    def add_d(m):
        blk = m.group(0)
        adds = "".join(f"    (IOPATH D {o} {d})\n" for o, d in re.findall(r"\(IOPATH EN (QN?) (.*)\)\n", blk))
        return blk.replace("   )\n  )", adds + "   )\n  )", 1)
    s = re.sub(r'\(CELLTYPE "LATCH\w*"\).*?\n  \)\n', add_d, s, flags=re.S)
    open(f"{out}/cpu.sdf", "w").write(s)
    # the netlist with the replaced latch types
    v = open(f"{synth}/cpu_c.v").read()
    for inst, cell in re.findall(r"^replace_cell (\S+) (\S+)$", "\n".join(tcl), re.M):
        v, n = re.subn(rf"^(\s*)\w+ {re.escape(inst)} \(", rf"\1{cell} {inst} (", v, count=1, flags=re.M)
        assert n == 1, inst
    BASE[0] = v
    for inst, conns in re.findall(r"^\s*\w+ (\S+) \((.*?)\);", v, re.M | re.S):
        nets = re.findall(r"\.(\w+)\(([^)]*)\)", conns)
        SHARED[inst] = {p for p, n in nets if sum(1 for _, x in nets if x == n) > 1}

def rst_delays(v, out, seed, tag=""):
    """Give each load on rst its own copy, released after the backplane delay of its board (see the docstring).
    Returns the netlist and (loads, earliest, latest release), or None if every load releases at once."""
    if RST_SPREAD == "none":
        return v, None
    loads = re.findall(r"^\s*(\w+) (\S+) \(([^;]*?\(rst\)[^;]*?)\);", v, re.M | re.S)
    groups = {}
    for cell, inst, conns in loads:
        en = re.search(r"\.EN\(([^)]*)\)", conns) if cell.startswith("LATCH") else None
        groups.setdefault(f"latch EN {en.group(1)}" if en else f"{cell} {inst}", []).append(inst)
    boards = []
    for key in sorted(groups):
        members = sorted(groups[key])
        boards += [(key, members[i:i + 8]) for i in range(0, len(members), 8)]
    import random
    rnd = random.Random(seed)
    def pick(key):
        lo, hi = RST_SKEW if key.startswith("latch") else RST_SKEW_GATE
        return {"min": lo, "max": hi}[RST_SPREAD] if RST_SPREAD in ("min", "max") else round(rnd.uniform(lo, hi), 1)
    delay = [pick(key) for key, _ in boards]
    which = {inst: k for k, (_, members) in enumerate(boards) for inst in members}
    def conn(m):
        k = which[m.group(2)]
        return re.sub(r"\(rst\)", f"(rst_b{k})", m.group(0))
    v = re.sub(r"^(\s*)\w+ (\S+) \([^;]*?\(rst\)[^;]*?\);", conn, v, flags=re.M | re.S)
    decl = "".join(f"  wire rst_b{k};\n  assign #(0, {d}) rst_b{k} = rst;\n" for k, d in enumerate(delay))
    v, n = re.subn(r"^(\s*input rst;\n)", lambda m: m.group(1) + decl, v, count=1, flags=re.M)
    assert n == 1 and "(rst)" not in v
    rel = [RST_AT + d for d in delay]
    open(f"{out}/rst_release{tag}.txt", "w").write(
        f"rst at the clock board released {RST_AT:g} ns after clk; each load's release, ns after clk:\n" +
        "".join(f"{RST_AT + d:6.1f}  {key}: {' '.join(m)}\n" for (key, m), d in zip(boards, delay)))
    return v, (len(boards), min(rel), max(rel))

BASE = [None]

def rst_text(info, seed):
    if info is None:
        return "every load at once"
    return (f"{info[0]} loads release {info[1]:g}-{info[2]:g} ns after clk (RST_SKEW {RST_SKEW[0]:g}:{RST_SKEW[1]:g}"
            + (f", gates {RST_SKEW_GATE[0]:g}:{RST_SKEW_GATE[1]:g}" if RST_SKEW_GATE != RST_SKEW else "")
            + f", {RST_SPREAD}" + (f", seed {seed}" if RST_SPREAD == "rand" else "") + ")")

def shared(line):
    """an SDF 'Unable to match ModPath' for an input whose net also drives another pin of the instance"""
    m = re.search(r"Unable to match ModPath (\w+) -> \w+ in tb\.dut\.(\S+)", line)
    if not m: return False
    pins = SHARED.get(m.group(2), {})
    return m.group(1) in pins

SHARED = {}

def main():
    lib, synth, out = (os.path.abspath(a) for a in sys.argv[1:4])
    tests = sys.argv[4:] or TESTS
    os.makedirs(out, exist_ok=True)
    env = dict(os.environ, PATH=os.environ["PATH"] + ":" + OSS)
    sh(f"python3 {HERE}/libverilog.py {lib} {out}/cells.v")
    sdf(lib, synth, out)
    p1 = open(os.path.join(synth, "pass1.tcl")).read()
    wf = {c: [float(x) for x in w.split()] for c, w in
          re.findall(r"create_clock -name (\w+) -period [\d.]+ -waveform \{([\d. ]+)\}", p1)}
    per = float(re.search(r"create_clock -name clk -period ([\d.]+)", p1).group(1))
    defs = (f"-Ptb.PERIOD={per} -Ptb.CLK_FALL={wf['clk'][1]} -Ptb.CLKN_RISE={wf['clk_n'][0]} "
            f"-Ptb.CLKN_FALL={wf['clk_n'][1]} -Ptb.CLK2_RISE={wf['clk_2'][0]} -Ptb.CLK2_FALL={wf['clk_2'][1]}"
            f" -Ptb.RST_AT={RST_AT}")
    def build(seed, tag):
        v, info = rst_delays(BASE[0], out, seed, tag)
        open(f"{out}/cpu_sim{tag}.v", "w").write(v)
        sh(f"iverilog -gspecify -s tb {defs} -DGATESIM_INIT=tb.init_bit\\(0\\) -DGATESIM_SETTLED=tb.settled -o {out}/tb_gate{tag}.vvp {HERE}/tb_gate.v {out}/cells.v {out}/cpu_sim{tag}.v", env=env)
        return info
    info = build(RST_SEED, "")
    res = [f"Gate-level simulation: {os.path.basename(lib)}, delays {TYP}, power-up state {INIT}"
           + (f" (seed {SEED})" if INIT == "rand" else "") + f", invalid bus {BUS}, netlist {synth}/cpu_c.v",
           f"Reset: CPU_RST released {RST_AT:g} ns after clk; {rst_text(info, RST_SEED)}", ""]
    ok = True
    def run(t, tag, label):
        hexf, binf = image(t, out)
        rlog, glog = f"{out}/{t}.rtl.log", f"{out}/{t}{tag}.gate.log"
        if not os.path.exists(rlog) or os.path.getmtime(rlog) < os.path.getmtime(f"{RTL}/cpu.py"):
            cmd = f"python3 {RTL}/tb_cpu.py" if t == "tb_cpu" else f"python3 {RTL}/tb_fetch_av.py {binf}"
            r = subprocess.run(cmd, shell=True, capture_output=True, text=True, cwd=out)
            open(rlog, "w").write(r.stdout + r.stderr)
        r = subprocess.run(f"vvp -n {out}/tb_gate{tag}.vvp +hex={hexf} +sdf={out}/cpu.sdf +phases=6000 +init={INIT} +seed={SEED} +bus={BUS}", shell=True,
                           capture_output=True, text=True, cwd=out, env=env)
        open(glog, "w").write(r.stdout + r.stderr)
        re_ = rtl_events(rlog); ge = gate_events(glog)
        rx = re.search(r"EXIT CODE: (0x[0-9a-f]+)", open(rlog).read())
        gx = re.search(r"EXIT CODE: (0x[0-9a-f]+)", open(glog).read())
        warns = [l.strip() for l in open(glog) if " WARN " in l]
        # a net on two input pins of one cell keeps one path (Icarus): the other pin's delay applies; not an error
        sdf_err = [l.strip() for l in open(glog) if ("SDF ERROR" in l or "SDF WARNING" in l) and not shared(l)]
        diff = next((i for i in range(max(len(re_), len(ge))) if i >= len(re_) or i >= len(ge) or re_[i] != ge[i]), None)
        good = bool(diff is None and rx and gx and rx.group(1) == gx.group(1) and not warns)
        out_l = [f"{label:<11s} {'PASS' if good else 'FAIL'}  exit RTL {rx.group(1) if rx else '-'}, gate {gx.group(1) if gx else '-'};"
                 f" {len(ge)} gate events, {len(re_)} RTL; {len(warns)} warnings"]
        if diff is not None:
            fmt = lambda e: f"phase {e[0]} {e[1]} {e[2] if e[2] is None else f'{e[2]:04x}'} {e[3] if e[3] is None else f'{e[3]:04x}'}"
            out_l.append(f"    first difference at event {diff}: RTL {fmt(re_[diff]) if diff < len(re_) else '(none)'}, "
                         f"gate {fmt(ge[diff]) if diff < len(ge) else '(none)'}")
        out_l += [f"    {w}" for w in warns[:5]]
        if sdf_err: out_l.append(f"    {len(sdf_err)} SDF messages, e.g. {sdf_err[0]}")
        print("\n".join(out_l), flush=True)
        return good, out_l
    for t in tests:
        good, lines = run(t, "", t)
        ok &= good; res += lines
    # more release orders, each with one program: the order only matters while the CPU comes out of reset
    if RST_SPREAD == "rand" and RST_ORDERS:
        res += ["", f"Other reset release orders ({RST_ORDER_TEST} each):"]
        for k in range(1, RST_ORDERS + 1):
            seed = RST_SEED + k
            info = build(seed, f"_r{seed}")
            good, lines = run(RST_ORDER_TEST, f"_r{seed}", f"seed {seed}")
            ok &= good
            res += [lines[0] + f"; {rst_text(info, seed).split(' (')[0]}"] + lines[1:]
    open(f"{out}/gatesim.txt", "w").write("\n".join(res) + "\n")
    print("\n".join(res))
    sys.exit(0 if ok else 1)

if __name__ == "__main__":
    main()
