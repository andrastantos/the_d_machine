#!/bin/bash
# Build vars.c at -O0 and -O2, stop at the "Break here" line and in
# callee, and compare what GDB prints with the expected values.
cd "$(dirname "$0")"
ulimit -v 3000000
G=~/tdm-build/gcc/gcc
T=~/tdm-tools/bin

for o in O0 O2; do
  timeout 60 $G/xgcc -B$G -$o -g -c vars.c -o vars-$o.o || exit 1
  $T/tdm-elf-ld -o vars-$o.elf crt0.o vars-$o.o -L$HOME/tdm-build/gcc/tdm-elf/libgcc -lgcc || exit 1
  echo "=== -$o (run exit $(timeout 10 $T/tdm-elf-run vars-$o.elf; echo $?))"
  timeout 60 $T/tdm-elf-gdb -nx -batch \
    -ex "target sim" -ex load -ex "break vars.c:23" -ex "break callee" -ex run \
    -ex 'printf "frame:  a=%d b=%d c=%ld keep=%d\n", a, b, c, keep' \
    -ex 'p loc' -ex 'p lc' -ex 'info frame' \
    -ex continue -ex 'p x' -ex up \
    -ex 'printf "up:     a=%d b=%d c=%ld keep=%d\n", a, b, c, keep' \
    -ex bt \
    vars-$o.elf 2>&1 \
    | grep -E "^(frame|up|\\\$|#|Stack|  pc at|Breakpoint [0-9],)"
done
echo "expected: a=3 b=4 c=65538 keep=25 loc={3,4,5,6,7} lc=\"pqr\"; x=5 at callee (-O0: loc[2]), -O2 may say <optimized out> for dead values"
