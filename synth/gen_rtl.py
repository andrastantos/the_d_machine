#!/usr/bin/env python3
"""
Generate SystemVerilog for the CPU (or one of its modules) from rtl/cpu.py and check that the tools downstream accept it.

    synth/gen_rtl.py [--top Cpu] [--no-check]

Outputs go into synth/build/ (gitignored):
    <top>.sv            the generated RTL
    <top>.elab.log      Silicon's elaboration output
    <top>.iverilog.log  Icarus Verilog compile (-g2012)
    <top>.yosys.log     Yosys: read, flatten, loop check, generic synthesis
    <top>.check.log     the output of Yosys' 'check' alone
    <top>.stat.json     cell statistics after synthesis

The check fails if either tool reports an error, or if Yosys finds a combinational loop that doesn't pass through a latch.
Loops through latches are expected in this design (e.g. PC -> ALU -> l_alu_result -> PC) and are only counted.
"""

import argparse
import contextlib
import json
import re
import subprocess
import sys
from pathlib import Path

SYNTH_DIR = Path(__file__).resolve().parent
RTL_DIR = SYNTH_DIR.parent / "rtl"
BUILD_DIR = SYNTH_DIR / "build"


def generate(top_name: str, sv_file: Path, log_file: Path) -> None:
    sys.path.insert(0, str(RTL_DIR))
    import cpu  # rtl/cpu.py, it also re-exports silicon
    top = getattr(cpu, top_name, None)
    if top is None or not (isinstance(top, type) and issubclass(top, cpu.Module)):
        sys.exit(f"error: '{top_name}' is not a Module in {RTL_DIR / 'cpu.py'}")
    # Elaboration is chatty: keep it out of the console.
    # Silicon writes next to the module's source file unless given a file name, so always pass an absolute one.
    with open(log_file, "w") as log, contextlib.redirect_stdout(log), contextlib.redirect_stderr(log):
        with cpu.Netlist().elaborate() as netlist:
            top()
        netlist.generate(cpu.SystemVerilog(), file_names=str(sv_file))


def run(cmd: list, log_file: Path) -> int:
    with open(log_file, "w") as log:
        return subprocess.run(cmd, stdout=log, stderr=subprocess.STDOUT, cwd=BUILD_DIR).returncode


def check_iverilog(top_name: str, sv_file: Path) -> bool:
    log_file = BUILD_DIR / f"{top_name}.iverilog.log"
    rc = run(["iverilog", "-g2012", "-s", top_name, "-o", str(BUILD_DIR / f"{top_name}.vvp"), str(sv_file)], log_file)
    lines = log_file.read_text().splitlines()
    # 'sorry: constant selects in always_* processes...' only means a wider sensitivity list: simulation speed, not correctness
    sorry = [l for l in lines if ": sorry:" in l]
    problems = [l for l in lines if l not in sorry and l.strip()]
    ok = rc == 0 and not any("error" in l.lower() for l in problems)
    print(f"iverilog: {'ok' if ok else 'FAILED'} ({len(sorry)} 'sorry' notes, {len(problems)} other messages; see {log_file.name})")
    for l in problems[:10]:
        print(f"    {l}")
    return ok


def parse_loops(check_log: str) -> tuple:
    """Returns (loops through a latch, loops without one) from the output of Yosys' 'check'"""
    through_latch, combinational = 0, []
    for block in re.split(r"(?m)^Warning: found logic loop", check_log)[1:]:
        # The block runs until the next message that isn't part of the loop listing
        block = re.split(r"(?m)^\S", block, maxsplit=1)[0]
        if re.search(r"\(\$_?D?LATCH|\(\$dlatch|\(\$adlatch", block, re.IGNORECASE):
            through_latch += 1
        else:
            combinational.append(block.strip())
    return through_latch, combinational


def check_yosys(top_name: str, sv_file: Path) -> bool:
    log_file = BUILD_DIR / f"{top_name}.yosys.log"
    check_file = BUILD_DIR / f"{top_name}.check.log"
    stat_file = BUILD_DIR / f"{top_name}.stat.json"
    script = "; ".join((
        f"read_verilog -sv {sv_file}",
        f"hierarchy -check -top {top_name}",
        "proc",
        "flatten",
        "opt_clean",
        f"tee -q -o {check_file} check",
        f"synth -top {top_name} -flatten",
        f"tee -q -o {stat_file} stat -json",
    ))
    rc = run(["yosys", "-p", script], log_file)
    log = log_file.read_text()
    errors = [l for l in log.splitlines() if re.match(r"\s*ERROR", l)]
    if rc != 0 or errors:
        print(f"yosys: FAILED (exit code {rc}; see {log_file.name})")
        for l in errors[:10]:
            print(f"    {l}")
        return False

    through_latch, combinational = parse_loops(check_file.read_text())
    # Loop warnings are accounted for above; anything else is reported, but isn't fatal
    other_warnings = sorted({
        l for l in log.splitlines()
        if l.startswith("Warning:") and "found logic loop" not in l
    })

    cells = json.loads(stat_file.read_text())["design"]["num_cells_by_type"]
    total = sum(cells.values())
    latch_bits = sum(cnt for cell, cnt in cells.items() if "LATCH" in cell.upper())

    ok = not combinational
    print(f"yosys: {'ok' if ok else 'FAILED'} ({total} cells, {latch_bits} latch bits; "
          f"{through_latch} loops through latches, {len(combinational)} combinational loops; see {log_file.name})")
    for block in combinational[:3]:
        print("    combinational loop:")
        for l in block.splitlines()[:12]:
            print(f"      {l.strip()}")
    for l in other_warnings[:10]:
        print(f"    {l}")
    if len(other_warnings) > 10:
        print(f"    ... and {len(other_warnings) - 10} more warnings")
    return ok


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.strip().splitlines()[0])
    parser.add_argument("--top", default="Cpu", help="module class in rtl/cpu.py to generate (default: Cpu)")
    parser.add_argument("--no-check", action="store_true", help="only generate the RTL")
    args = parser.parse_args()

    BUILD_DIR.mkdir(exist_ok=True)
    sv_file = BUILD_DIR / f"{args.top}.sv"
    generate(args.top, sv_file, BUILD_DIR / f"{args.top}.elab.log")
    print(f"generated: {sv_file.relative_to(SYNTH_DIR.parent)}")
    if args.no_check:
        return 0

    ok = check_iverilog(args.top, sv_file)
    ok = check_yosys(args.top, sv_file) and ok
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
