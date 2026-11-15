#!/bin/bash
# Print and assign arrays, structs and char data in vars.c (built by
# vars-check.sh) with GDB, at the "Break here" line.
cd "$(dirname "$0")"
ulimit -v 3000000
T=~/tdm-tools/bin

for o in O0 O2; do
  echo "=== -$o"
  timeout 60 $T/tdm-elf-gdb -nx -batch \
    -ex "target sim" -ex load -ex "break vars.c:23" -ex run \
    -ex 'p garr' -ex 'p garr[1]' -ex 'p garr[1]@2' \
    -ex 'p gs' -ex 'p gs[3]' -ex 'p gs[1]@3' -ex 'p sizeof (gs)' \
    -ex 'p gst' -ex 'p gst.c' -ex 'p gst.d' -ex 'p/x gst' \
    -ex 'p loc' -ex 'p lc' -ex 'p lc[2]' \
    -ex "set var gst.d = 'Q'" -ex 'p gst' -ex 'x/2xh &gst' \
    -ex "set var gs[3] = 'Z'" -ex 'p gs' -ex 'x/4xh &gs' \
    -ex "set var gs[0] = 'A'" -ex 'p gs' \
    -ex 'set var garr[2] = -5' -ex 'p garr' \
    -ex 'p gl' -ex 'p gi' -ex 'x/2xh &gl' \
    vars-$o.elf 2>&1 | grep -E '^(\$|0x)'
done
cat <<'EOF'
expected: garr={10, 20, 30, 40}, garr[1]=20, garr[1]@2={20, 30}
          gs="abcdefg", gs[3]='d', gs[1]@3="bcd", sizeof 8
          gst={c='x', d='y', i=300}; -O0 loc={3,4,5,6,7}, lc="pqr", lc[2]='r'
          after sets: gst.d='Q' (word 0x5178), gs="abcZefg" then "AbcZefg",
          garr={10, 20, -5, 40}; gl=305419896, gi=1234
EOF
