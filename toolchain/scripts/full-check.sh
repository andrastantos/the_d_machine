#!/bin/bash
# full-check.sh LABEL: install gcc + libgcc, rebuild and install newlib
# with it, measure sizes, then run the whole C testsuite.  One job at a
# time.  Results in ~/tdm-build/verify/LABEL.
set -u
L=$1; R=~/tdm-build/verify/$L; mkdir -p $R
export PATH=$HOME/tdm-tools/bin:$PATH
cd ~/tdm-build/gcc
make install-gcc install-target-libgcc > $R/install.log 2>&1 || { echo "gcc install FAILED"; exit 1; }
echo "gcc installed: $(tdm-elf-gcc --version | head -1)"
cd ~/tdm-build/newlib
make clean > $R/newlib.log 2>&1
make >> $R/newlib.log 2>&1 && make install >> $R/newlib.log 2>&1 || { echo "newlib build FAILED"; exit 1; }
echo "newlib rebuilt"
python3 ~/tcomp/toolchain/scripts/size-baseline.py run $L > $R/size.txt 2>&1
cat $R/size.txt
cd ~/tdm-build/gcc
make -k check-gcc-c RUNTESTFLAGS="--target_board=tdm-sim" \
  DEJAGNU=$HOME/tcomp/toolchain/boards/site.exp > $R/check.log 2>&1
cp gcc/testsuite/gcc/gcc.sum $R/gcc.sum; gzip -c gcc/testsuite/gcc/gcc.log > $R/gcc.log.gz
grep -E '^# of' $R/gcc.sum
