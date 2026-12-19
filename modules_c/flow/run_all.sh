#!/bin/bash
# Option-C board flow: KiCad boards -> SPICE characterization -> Liberty -> Yosys/ABC mapping -> OpenSTA.
#
#   run_all.sh [step ...]      steps: boards extract char clock lib synth sta corners gatesim   (default: extract lib synth sta)
#
# Temperature: CHAR_TEMP=C (default 25) selects the corner for char, clock, lib and sta. 25 C uses lib/ and
# build/synth/; any other temperature keeps its own lib/<C>C/ (char.json, clock_gen.json, tdm_c.lib) and times a copy of
# build/synth/'s mapped netlist in build/synth_<C>C/. Synthesis always maps with the 25 C library.
#
#   boards   regenerate aoi32/ nand2/ latch8/ alu_slice_e/ alu_slice_o/ add4/ cmp7/ mux5x4/ clock_gen/ schematics (new UUIDs: only when the generator changed)
#   extract  netlists from the schematics (sch2net.py) into build/boards/
#   char     ngspice characterization -> lib/char.json   (about 20 minutes on one core)
#   clock    clock generator (circuit_sims/bjt/clock_gen.asc) -> lib/clock_gen.json   (about 2 minutes)
#   lib      lib/char.json -> lib/tdm_c.lib
#   synth    synth/build/Cpu.sv -> build/synth/ (mapped netlist, with lib/tdm_c.lib, board count in boards.txt)
#   sta      two-pass OpenSTA run -> build/synth/sta_summary.txt, per-register summary on stdout;
#            phase-aware hold check -> build/synth/hold_phase.txt;
#            phase-aware setup check -> build/synth/setup_phase.txt (PHASES=... for a what-if, see setup_phase.py);
#            glitch check of the latch enables and RS inputs -> build/synth/glitch_phase.txt
#            (period from lib/clock_gen.json; PERIOD=ns overrides it)
#   corners  sta at every temperature in CORNERS (default "0 70"), building a corner's library first only if
#            lib/<C>C/tdm_c.lib is missing; one summary line per corner, reports in build/synth_<C>C/
#   gatesim  gate-level simulation of the mapped netlist with SDF delays from the CHAR_TEMP library, the rtl/ test
#            programs compared with the RTL model, then tb_cpu with 8 more reset release orders (gatesim.py;
#            TESTS="..." picks programs, TYP/INIT/SEED/BUS/RST_AT/RST_SKEW/RST_ORDERS vary it) -> build/gatesim/ (25 C)
#            or build/gatesim_<C>C/
set -e
here=$(cd "$(dirname "$0")" && pwd)
mc=$(dirname "$here")
repo=$(dirname "$mc")
temp=${CHAR_TEMP:-25}
if [ "$temp" = 25 ]; then lib=$mc/lib; syn=$mc/build/synth
else lib=$mc/lib/${temp}C; syn=$mc/build/synth_${temp}C; fi
mkdir -p $lib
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
             cp $build/boards/char.json $lib/char.json ;;
    clock)   python3 $here/clockgen.py $lib/clock_gen.json ;;
    lib)     python3 $here/libgen.py $lib/char.json $lib/tdm_c.lib ;;
    synth)   python3 $here/synth_c.py $repo/synth/build/Cpu.sv $mc/lib/tdm_c.lib $build/synth > /dev/null
             python3 $here/post.py $build/synth/mapped.json $build/synth ;;
    sta)     if [ "$syn" != "$build/synth" ]; then rm -rf $syn; cp -r $build/synth $syn; fi   # the 25 C mapping
             python3 $here/sta_run.py $lib/tdm_c.lib $syn $PERIOD > $syn/sta_summary.txt
             python3 $here/sta_report.py $syn | tee $syn/sta_report.txt
             python3 $here/hold_phase.py $lib/tdm_c.lib $syn > /dev/null
             sed -n '/^Pass-2 hold/,$p' $syn/hold_phase.txt
             python3 $here/setup_phase.py $lib/tdm_c.lib $syn > /dev/null
             sed -n '/^register/,/^(registers/p;/^Flow-through loops/,$p' $syn/setup_phase.txt
             python3 $here/glitch_phase.py $lib/tdm_c.lib $syn > /dev/null
             tail -1 $syn/glitch_phase.txt ;;
    corners) for t in ${CORNERS:-0 70}; do
               if [ "$t" = 25 ]; then l=$mc/lib; d=$mc/build/synth; else l=$mc/lib/${t}C; d=$mc/build/synth_${t}C; fi
               if [ ! -f $l/tdm_c.lib ]; then CHAR_TEMP=$t $0 char clock lib; fi
               CHAR_TEMP=$t $0 sta > /dev/null
               echo "$t C: setup $(grep -o 'Worst phase-aware setup slack: [-0-9.]* ns' $d/setup_phase.txt | grep -o '[-0-9.]* ns'),"\
                    "hold $(grep -o 'Worst phase-aware hold slack: [-0-9.]* ns' $d/hold_phase.txt | grep -o '[-0-9.]* ns'),"\
                    "enable settle $(grep -o 'Worst decode settle margin: [-0-9.]* ns' $d/glitch_phase.txt | grep -o '[-0-9.]* ns'),"\
                    "closing $(grep -o 'worst closing margin: [-0-9.]* ns' $d/glitch_phase.txt | grep -o '[-0-9.]* ns'),"\
                    "RS out $(grep -o 'worst RS output margin: [-0-9.]* ns' $d/glitch_phase.txt | grep -o '[-0-9.]* ns')  ($d)"
             done ;;
    gatesim) if [ "$temp" = 25 ]; then g=$mc/build/gatesim; else g=$mc/build/gatesim_${temp}C; fi
             python3 $here/gatesim.py $lib/tdm_c.lib $build/synth $g $TESTS | sed -n '/^Gate-level/,$p' ;;
    *) echo "unknown step $step"; exit 1 ;;
  esac
done
