#!/bin/bash
# sweep.sh LABEL: with the current environment (cc1 knobs such as
# TDM_COSTS), rebuild libgcc, install gcc+libgcc into ~/tdm-tools,
# rebuild and install newlib, then measure size as LABEL.  One job at a
# time.  Logs in ~/tdm-build/logs/sweep-LABEL-*.log.
set -u
L=$1; LOG=$HOME/tdm-build/logs/sweep-$L
export PATH=$HOME/tdm-tools/bin:$PATH
cd ~/tdm-build/gcc
make clean-target-libgcc > $LOG-libgcc.log 2>&1 &&
  find $HOME/tdm-build/gcc/tdm-elf/libgcc $HOME/tdm-build/gcc/tdm-elf/user-mode/libgcc \
    -maxdepth 1 -name '*.o' -delete >> $LOG-libgcc.log 2>&1 &&
  make all-target-libgcc >> $LOG-libgcc.log 2>&1 &&
  make install-gcc install-target-libgcc > $LOG-install.log 2>&1 ||
  { echo "$L: gcc/libgcc FAILED"; exit 1; }
cd ~/tdm-build/newlib
make clean > $LOG-newlib.log 2>&1
make >> $LOG-newlib.log 2>&1 && make install >> $LOG-newlib.log 2>&1 ||
  { echo "$L: newlib FAILED"; exit 1; }
python3 ~/tcomp/toolchain/scripts/size-baseline.py run $L > $LOG-size.log 2>&1
cat ~/tdm-build/size/$L/summary.txt | grep -v '^bench [a-z0-9]* -O'
