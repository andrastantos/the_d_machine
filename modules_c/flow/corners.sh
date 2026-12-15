#!/bin/bash
# Timing at other temperatures, on the same mapped netlist (build/synth, from run_all.sh synth).
#
#   corners.sh TEMP ...        e.g. corners.sh -25 0 85 125
#
# Per temperature, in build/corners/<TEMP>/: the boards are characterized again (about 20 minutes on one core), the
# clock generator is simulated again, a Liberty file is written, and the two-pass STA, its report and the
# phase-aware hold check run with them.
set -e
here=$(cd "$(dirname "$0")" && pwd)
mc=$(dirname "$here")
build=$mc/build
for t in "$@"; do
  d=$build/corners/$t
  mkdir -p $d/boards $d/synth
  for b in $build/boards/*/; do
    mkdir -p $d/boards/$(basename $b)
    cp $b/*.net.txt $b/*.ports.json $d/boards/$(basename $b)/ 2>/dev/null || true
  done
  rm -f $d/boards/char.json
  echo "=== $t C: characterization"
  CHAR_TEMP=$t python3 $here/charlib.py $d/boards > $d/char.log
  echo "=== $t C: clock generator"
  CHAR_TEMP=$t python3 $here/clockgen.py $d/clock_gen.json > $d/clockgen.log
  CHAR_TEMP=$t python3 $here/libgen.py $d/boards/char.json $d/tdm_c.lib
  cp $build/synth/cpu_c.v $build/synth/cpu_c_probe.v $build/synth/en_probes.json $d/synth/
  echo "=== $t C: STA"
  python3 $here/sta_run.py $d/tdm_c.lib $d/synth > $d/synth/sta_summary.txt
  python3 $here/sta_report.py $d/synth > $d/synth/sta_report.txt
  python3 $here/hold_phase.py $d/tdm_c.lib $d/synth > /dev/null
  head -12 $d/synth/sta_report.txt
  sed -n '/^Pass-2 hold/,$p' $d/synth/hold_phase.txt
done
