#!/bin/bash
# ool-check.sh [GCC-OPTS]: backtrace, frame variables and finish through
# out-of-line saves (ool.c).
cd "$(dirname "$0")"
G=~/tdm-build/gcc/gcc; T=~/tdm-tools/bin
$G/xgcc -B$G/ -g ${@:--O2} -c ool.c -o ool.o || exit 1
$T/tdm-elf-ld -o ool.elf crt0.o ool.o -L ~/tdm-build/gcc/tdm-elf/libgcc -lgcc || exit 1
~/tdm-build/binutils/gdb/gdb -nx --data-directory ~/tdm-build/binutils/gdb/data-directory -batch \
  -ex 'target sim' -ex load -ex 'break leaf if x == 99' -ex run -ex bt \
  -ex 'up' -ex 'p p' -ex 'p q' -ex 'p r' -ex 'up' -ex 'p u' -ex 'p v' -ex 'p w' \
  -ex 'frame 1' -ex finish -ex 'p $' -ex finish -ex 'p $' ool.elf 2>&1
