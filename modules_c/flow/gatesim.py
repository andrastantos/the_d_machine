"""Gate-level simulation of the mapped netlist with SDF delays, compared with the RTL model.

Usage: gatesim.py <lib> <synth dir> <out dir> [test ...]

  1. libverilog.py makes the cell models from <lib>.
  2. OpenSTA writes the SDF for <synth dir>/cpu_c.v: pass 1's clocks and input slews, the QN-load latch variants
     (replace_cell), preset/clear arcs on. The SDF is made Icarus-readable: (min::max) -> (min:max:max), the
     latches' edge qualifiers dropped, and a D -> Q path added to each latch with its EN -> Q delay (the library
     has no D -> Q arc: it times the latch as a flop). TYP=min picks the min delays instead.
  3. Each test program runs on the RTL (rtl/tb_fetch_av.py, or rtl/tb_cpu.py for tb_cpu) and on the netlist
     (tb_gate.v); the fetches and writes, with the phase each happens in, must match.

Environment: TYP=max|min (delays), INIT=rand|0|1|x (power-up state of the storage bits), SEED (for rand),
BUS=rand|x (the data bus while no valid word is on it), RST_AT (ns into the phase that reset is released in).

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
RST_AT = float(os.environ.get("RST_AT", "100"))  # ns into the phase that reset is released in (see tb_gate.v)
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
    open(f"{out}/cpu_sim.v", "w").write(v)
    for inst, conns in re.findall(r"^\s*\w+ (\S+) \((.*?)\);", v, re.M | re.S):
        nets = re.findall(r"\.(\w+)\(([^)]*)\)", conns)
        SHARED[inst] = {p for p, n in nets if sum(1 for _, x in nets if x == n) > 1}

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
    sh(f"iverilog -gspecify -s tb {defs} -DGATESIM_INIT=tb.init_bit\\(0\\) -DGATESIM_SETTLED=tb.settled -o {out}/tb_gate.vvp {HERE}/tb_gate.v {out}/cells.v {out}/cpu_sim.v", env=env)
    res = [f"Gate-level simulation: {os.path.basename(lib)}, delays {TYP}, power-up state {INIT}"
           + (f" (seed {SEED})" if INIT == "rand" else "") + f", invalid bus {BUS}, reset released {RST_AT:g} ns into the phase, netlist {synth}/cpu_c.v", ""]
    ok = True
    for t in tests:
        hexf, binf = image(t, out)
        rlog, glog = f"{out}/{t}.rtl.log", f"{out}/{t}.gate.log"
        if not os.path.exists(rlog) or os.path.getmtime(rlog) < os.path.getmtime(f"{RTL}/cpu.py"):
            cmd = f"python3 {RTL}/tb_cpu.py" if t == "tb_cpu" else f"python3 {RTL}/tb_fetch_av.py {binf}"
            r = subprocess.run(cmd, shell=True, capture_output=True, text=True, cwd=out)
            open(rlog, "w").write(r.stdout + r.stderr)
        r = subprocess.run(f"vvp -n {out}/tb_gate.vvp +hex={hexf} +sdf={out}/cpu.sdf +phases=6000 +init={INIT} +seed={SEED} +bus={BUS}", shell=True,
                           capture_output=True, text=True, cwd=out, env=env)
        open(glog, "w").write(r.stdout + r.stderr)
        re_ = rtl_events(rlog); ge = gate_events(glog)
        rx = re.search(r"EXIT CODE: (0x[0-9a-f]+)", open(rlog).read())
        gx = re.search(r"EXIT CODE: (0x[0-9a-f]+)", open(glog).read())
        warns = [l.strip() for l in open(glog) if " WARN " in l]
        # a net on two input pins of one cell keeps one path (Icarus): the other pin's delay applies; not an error
        sdf_err = [l.strip() for l in open(glog) if ("SDF ERROR" in l or "SDF WARNING" in l) and not shared(l)]
        diff = next((i for i in range(max(len(re_), len(ge))) if i >= len(re_) or i >= len(ge) or re_[i] != ge[i]), None)
        good = diff is None and rx and gx and rx.group(1) == gx.group(1) and not warns
        ok &= bool(good)
        res.append(f"{t:<11s} {'PASS' if good else 'FAIL'}  exit RTL {rx.group(1) if rx else '-'}, gate {gx.group(1) if gx else '-'};"
                   f" {len(ge)} gate events, {len(re_)} RTL; {len(warns)} warnings")
        if diff is not None:
            fmt = lambda e: f"phase {e[0]} {e[1]} {e[2] if e[2] is None else f'{e[2]:04x}'} {e[3] if e[3] is None else f'{e[3]:04x}'}"
            res.append(f"    first difference at event {diff}: RTL {fmt(re_[diff]) if diff < len(re_) else '(none)'}, "
                       f"gate {fmt(ge[diff]) if diff < len(ge) else '(none)'}")
        res += [f"    {w}" for w in warns[:5]]
        if sdf_err: res.append(f"    {len(sdf_err)} SDF messages, e.g. {sdf_err[0]}")
        print(res[-1] if diff is None and not warns else "\n".join(res[-3:]), flush=True)
    open(f"{out}/gatesim.txt", "w").write("\n".join(res) + "\n")
    print("\n".join(res))
    sys.exit(0 if ok else 1)

if __name__ == "__main__":
    main()
