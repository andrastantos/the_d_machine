#!/bin/bash
# Option-C board flow: KiCad boards -> SPICE characterization -> Liberty -> Yosys/ABC mapping -> OpenSTA.
#
#   run_all.sh [step ...]      steps: boards extract char lib synth sta   (default: extract lib synth sta)
#
#   boards   regenerate aoi32/ nand2/ latch8/ alu_slice/ schematics (new UUIDs: only when the generator changed)
#   extract  netlists from the schematics (sch2net.py) into build/boards/
#   char     ngspice characterization -> lib/char.json   (about 20 minutes on one core)
#   lib      lib/char.json -> lib/tdm_c.lib
#   synth    synth/build/Cpu.sv -> build/synth/ (mapped netlist, board count in boards.txt)
#   sta      two-pass OpenSTA run -> build/synth/sta_summary.txt, per-register summary on stdout
set -e
here=$(cd "$(dirname "$0")" && pwd)
mc=$(dirname "$here")
repo=$(dirname "$mc")
build=$mc/build
PERIOD=${PERIOD:-1000}
steps=${*:-extract lib synth sta}
for step in $steps; do
  case $step in
    boards)  python3 $here/gen_boards.py $mc ;;
    extract)
      for b in aoi32 nand2 latch8 alu_slice; do
        mkdir -p $build/boards/$b
        python3 $here/sch2net.py $mc/$b/$b.kicad_sch > $build/boards/$b/$b.net.txt
        cp $mc/$b/$b.ports.json $build/boards/$b/
      done
      mkdir -p $build/boards/dec38
      python3 $here/sch2net.py $mc/demux_8/demux_8.kicad_sch > $build/boards/dec38/dec38.net.txt ;;
    char)    rm -f $build/boards/char.json
             python3 $here/charlib.py $build/boards
             cp $build/boards/char.json $mc/lib/char.json ;;
    lib)     python3 $here/libgen.py $mc/lib/char.json $mc/lib/tdm_c.lib ;;
    synth)   python3 $here/synth_c.py $repo/synth/build/Cpu.sv $mc/lib/tdm_c.lib $build/synth > /dev/null
             python3 $here/post.py $build/synth/mapped.json $build/synth ;;
    sta)     python3 $here/sta_run.py $mc/lib/tdm_c.lib $build/synth $PERIOD > $build/synth/sta_summary.txt
             python3 $here/sta_report.py $build/synth $PERIOD | tee $build/synth/sta_report.txt ;;
    *) echo "unknown step $step"; exit 1 ;;
  esac
done
