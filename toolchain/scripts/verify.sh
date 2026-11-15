#!/bin/bash
# verify.sh LABEL: rebuild libgcc, run tdm.exp and execute.exp on the sim,
# measure code size.  One job at a time.  Results in ~/tdm-build/verify/LABEL.
set -u
L=$1; R=~/tdm-build/verify/$L; mkdir -p $R
export PATH=$HOME/tdm-tools/bin:$PATH
cd ~/tdm-build/gcc
# clean-target-libgcc leaves the objects of LIB2ADD sources (lib2-*.o)
# and enable-execute-stack.o behind: remove them too.
make clean-target-libgcc > $R/libgcc.log 2>&1 &&
  find $HOME/tdm-build/gcc/tdm-elf/libgcc $HOME/tdm-build/gcc/tdm-elf/user-mode/libgcc \
    -maxdepth 1 -name '*.o' -delete >> $R/libgcc.log 2>&1 &&
  make all-target-libgcc >> $R/libgcc.log 2>&1 || { echo "libgcc build FAILED"; exit 1; }
echo "libgcc ok"
for t in tdm.exp execute.exp; do
  make -k check-gcc RUNTESTFLAGS="--target_board=tdm-sim $t" \
    DEJAGNU=$HOME/tcomp/toolchain/boards/site.exp > $R/check-$t.log 2>&1
  cp gcc/testsuite/gcc/gcc.sum $R/$t.sum; cp gcc/testsuite/gcc/gcc.log $R/$t.log
  echo "$t: $(grep -E '^# of (expected passes|unexpected failures|unresolved)' $R/$t.sum | tr '\n' ' ')"
done
python3 ~/tcomp/toolchain/scripts/size-baseline.py run $L > $R/size.txt 2>&1
cat $R/size.txt
