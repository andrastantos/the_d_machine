#!/bin/bash
# Run all the GDB/DWARF checks in this directory against the build trees
# in ~/tdm-build.  crt0.o, the objects and the programs are build
# products (not version controlled).
cd "$(dirname "$0")"
~/tdm-tools/bin/tdm-elf-as -o crt0.o crt0.s || exit 1
python3 ptr-check.py | tail -1; python3 dw-check.py | tail -1; python3 dw-check.py -O2 | tail -1
python3 dw-check.py -Os | tail -1; bash ool-check.sh; echo "ool rc=$?"; bash vars-check.sh; echo "vars rc=$?"
bash agg-check.sh; echo "agg rc=$?"
