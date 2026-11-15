#!/bin/bash
# run1.sh TESTPATH OPTS... : compile a testsuite file and run it on the sim
G=~/tdm-build/gcc/gcc; T=~/tdm-tools; f=$1; shift
$G/xgcc -B$G/ -isystem $T/tdm-elf/include -B$T/tdm-elf/lib/ -L$T/tdm-elf/lib -w "$@" $f -o t1.elf -lm 2>c.err || { echo "COMPILE FAIL: $(grep -m2 -E 'error|ICE' c.err)"; exit; }
timeout 30 $T/bin/tdm-elf-run t1.elf > r.out 2>&1; rc=$?; echo "rc=$rc $(head -c 300 r.out)"
