#!/bin/bash
# Debug pools.c (literal pools in the middle of functions, pooled far
# branches) with GDB at -O0 and -O2: breakpoints, a backtrace through a
# pool before a call, finish, next over pooled lines and a far loop
# branch.  Needs crt0.o (see setup.sh).
cd "$(dirname "$0")"
ulimit -v 3000000
G=~/tdm-build/gcc/gcc
T=~/tdm-tools/bin

for o in O0 O2; do
  timeout 60 $G/xgcc -B$G/ -$o -g -c pools.c -o pools-$o.o || exit 1
  $T/tdm-elf-ld -o pools-$o.elf crt0.o pools-$o.o -L$HOME/tdm-build/gcc/tdm-elf/libgcc -lgcc || exit 1
  echo "=== -$o (run exit $(timeout 10 $T/tdm-elf-run pools-$o.elf; echo $?))"
  timeout 60 $T/tdm-elf-gdb -nx -batch -ex "target sim" -ex load \
    -ex "break callee" -ex "break loop" -ex run \
    -ex bt -ex 'p x' -ex finish -ex next -ex next -ex next -ex 'p r' \
    -ex continue -ex next -ex next -ex next -ex next -ex next -ex next \
    -ex 'p i' -ex 'p s' -ex delete -ex continue -ex 'p out' \
    pools-$o.elf 2>&1 | grep -E "^(#|\\\$|Breakpoint [0-9],|Value returned|[0-9]+\s)"
done
echo "expected: callee x=8741; bt callee <- straight (pools.c:15) <- main; returned 13110, r=13110;"
echo "          next goes 16, 17, 18; in loop after 6 nexts i=1, s=-514; out=11056"
