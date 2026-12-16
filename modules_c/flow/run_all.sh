#!/bin/bash
# Option-C board flow: KiCad boards -> SPICE characterization -> Liberty -> Yosys/ABC mapping -> OpenSTA.
#
#   run_all.sh [step ...]      steps: boards extract char clock lib synth sta   (default: extract lib synth sta)
#
#   boards   regenerate aoi32/ nand2/ latch8/ alu_slice_e/ alu_slice_o/ add4/ cmp7/ mux5x4/ clock_gen/ schematics (new UUIDs: only when the generator changed)
#   extract  netlists from the schematics (sch2net.py) into build/boards/
#   char     ngspice characterization -> lib/char.json   (about 20 minutes on one core)
#   clock    clock generator (circuit_sims/bjt/clock_gen.asc) -> lib/clock_gen.json   (about 2 minutes)
#   lib      lib/char.json -> lib/tdm_c.lib
#   synth    synth/build/Cpu.sv -> build/synth/ (mapped netlist, board count in boards.txt)
#   sta      two-pass OpenSTA run -> build/synth/sta_summary.txt, per-register summary on stdout;
#            phase-aware hold check -> build/synth/hold_phase.txt;
#            phase-aware setup check -> build/synth/setup_phase.txt (PHASES=... for a what-if, see setup_phase.py)
#            (period from lib/clock_gen.json; PERIOD=ns overrides it)
set -e
here=$(cd "$(dirname "$0")" && pwd)
mc=$(dirname "$here")
repo=$(dirname "$mc")
build=$mc/build
steps=${*:-extract lib synth sta}
for step in $steps; do
  case $step in
    boards)  python3 $here/gen_boards.py $mc && python3 $here/gen_clock.py $mc ;;
    extract)
      for b in aoi32 nand2 latch8 alu_slice_e alu_slice_o add4 cmp7 mux5x4; do
        mkdir -p $build/boards/$b
        python3 $here/sch2net.py $mc/$b/$b.kicad_sch > $build/boards/$b/$b.net.txt
        cp $mc/$b/$b.ports.json $build/boards/$b/
      done
      mkdir -p $build/boards/dec38
      python3 $here/sch2net.py $mc/demux_8/demux_8.kicad_sch > $build/boards/dec38/dec38.net.txt ;;
    char)    rm -f $build/boards/char.json
             python3 $here/charlib.py $build/boards
             cp $build/boards/char.json $mc/lib/char.json ;;
    clock)   python3 $here/clockgen.py $mc/lib/clock_gen.json ;;
    lib)     python3 $here/libgen.py $mc/lib/char.json $mc/lib/tdm_c.lib ;;
    synth)   python3 $here/synth_c.py $repo/synth/build/Cpu.sv $mc/lib/tdm_c.lib $build/synth > /dev/null
             python3 $here/post.py $build/synth/mapped.json $build/synth ;;
    sta)     python3 $here/sta_run.py $mc/lib/tdm_c.lib $build/synth $PERIOD > $build/synth/sta_summary.txt
             python3 $here/sta_report.py $build/synth | tee $build/synth/sta_report.txt
             python3 $here/hold_phase.py $mc/lib/tdm_c.lib $build/synth > /dev/null
             sed -n '/^Pass-2 hold/,$p' $build/synth/hold_phase.txt
             python3 $here/setup_phase.py $mc/lib/tdm_c.lib $build/synth > /dev/null
             sed -n '/^register/,/^(registers/p;/^Flow-through loops/,$p' $build/synth/setup_phase.txt ;;
    *) echo "unknown step $step"; exit 1 ;;
  esac
done
