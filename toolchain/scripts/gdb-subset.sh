#!/bin/bash
# gdb-subset.sh LABEL [GDB]: run a subset of GDB's gdb.base tests on the
# TDM simulator with the build-tree GDB (or GDB), one at a time.
# Results in ~/tdm-build/verify/LABEL/gdb.{sum,log}.
set -u
L=$1; R=~/tdm-build/verify/$L; mkdir -p $R
export PATH=$HOME/tdm-tools/bin:$PATH
TESTS="pointers arrayidx assign break condbreak display finish return return2
funcargs setvar store scope recurse list step-test ptype whatis whatis-exp
printcmds arithmet exprs miscexprs bitfields bitfields2 long_long frame-args
until advance jump consecutive step-line label local-static nodebug opaque
pc-fp restore volatile cvexpr int-type all-bin"
T=""; for t in $TESTS; do T="$T gdb.base/$t.exp"; done
EXTRA=""; [ $# -ge 2 ] && EXTRA="GDB=$2"
cd ~/tdm-build/binutils/gdb
make check RUNTESTFLAGS="--target_board=tdm-gdb-sim $EXTRA $T" \
  DEJAGNU=$HOME/tcomp/toolchain/boards/site.exp > $R/check.log 2>&1
cp testsuite/gdb.sum $R/gdb.sum; gzip -c testsuite/gdb.log > $R/gdb.log.gz
grep -E '^# of' $R/gdb.sum
