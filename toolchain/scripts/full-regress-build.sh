#!/bin/bash
# full-regress-build.sh LABEL: clean builds of binutils+GDB, GCC and
# newlib from empty build directories into an empty ~/tdm-tools (the old
# ones are moved to *.prev-LABEL), then the quick checks: binutils, gas,
# ld and sim testsuites, sizes, ctest GDB checks, gdb.base subset.  One
# job at a time.  Results in ~/tdm-build/verify/LABEL.
set -u
L=$1; R=~/tdm-build/verify/$L; mkdir -p $R
export PATH=$HOME/tdm-tools/bin:$PATH
cd ~/tdm-build
mkdir prev-$L && mv binutils gcc newlib prev-$L/ && mv ~/tdm-tools ~/tdm-tools.prev-$L || { echo "move FAILED"; exit 1; }
bash ~/tcomp/toolchain/scripts/build-all.sh > $R/build.log 2>&1 || { echo "BUILD FAILED"; cat $R/build.log; exit 1; }
cat $R/build.log
cp logs/binutils-{configure,make,install}.log logs/gcc-{configure,make,install}.log logs/newlib-{configure,make,install}.log $R/
cd ~/tdm-build/binutils
make -k check-binutils check-gas check-ld check-sim > $R/binutils-check.log 2>&1
cp binutils/binutils.sum gas/testsuite/gas.sum ld/ld.sum $R/ 2>/dev/null
cp binutils/binutils.log $R/binutils.log; cp gas/testsuite/gas.log $R/gas.log; cp ld/ld.log $R/ld.log
find sim -name "*.sum" -exec cp {} $R/sim.sum \; ; find sim -name "testrun.log" -exec cp {} $R/sim.log \;
for s in binutils gas ld sim; do echo "== $s"; grep -E '^# of' $R/$s.sum; done
python3 ~/tcomp/toolchain/scripts/size-baseline.py run $L > $R/size.txt 2>&1
python3 ~/tcomp/toolchain/scripts/size-baseline.py cmp b6-br2 $L | grep -v '^bench [a-z0-9]* -O'
bash ~/tcomp/toolchain/ctest/run-all.sh > $R/ctest.log 2>&1
grep -E "pass|rc=" $R/ctest.log
bash ~/tcomp/toolchain/scripts/gdb-subset.sh $L-gdb
echo "ALL STAGES DONE"
