#!/bin/bash
# asm-snapshot.sh DIR [EXTRA-FLAGS...]: compile every gcc.c-torture/execute
# test to assembly at -O0, -O2 and -Os with the build-tree compiler, into
# DIR/<opt>/<test>.s.  One job at a time.  Compare two snapshots with
# diff -r.
set -u
out=$1; shift
G=~/tdm-build/gcc/gcc; T=~/tdm-tools
S=~/tdm-gcc/gcc/testsuite/gcc.c-torture/execute
for o in -O0 -O2 -Os; do
  mkdir -p "$out/$o"
  for f in "$S"/*.c; do
    b=$(basename "$f" .c)
    opts=$(grep -ho '{ *dg-\(additional-\)\?options *"[^"]*" *}' "$f" |
           sed 's/.*"\(.*\)".*/\1/' | tr '\n' ' ')
    $G/xgcc -B$G/ -isystem $T/tdm-elf/include -w $o $opts "$@" \
      -S "$f" -o "$out/$o/$b.s" 2>/dev/null || rm -f "$out/$o/$b.s"
  done
done
