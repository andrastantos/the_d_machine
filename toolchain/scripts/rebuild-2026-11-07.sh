#!/bin/bash
# Rebuild binutils/GDB/sim, GCC + libgcc and newlib from the current
# branches, one job at a time (no -j).  Logs in ~/tdm-build/logs/rebuild-*.
set -e
export PATH=$HOME/tdm-tools/bin:$PATH
L=$HOME/tdm-build/logs/rebuild; mkdir -p $L
cd ~/tdm-build/binutils
make > $L/binutils-make.log 2>&1 && make install > $L/binutils-install.log 2>&1
echo "binutils done: $(tdm-elf-gdb --version | head -1)"
cd ~/tdm-build/gcc
~/tdm-gcc/configure --target=tdm-elf --prefix=$HOME/tdm-tools --with-newlib \
  --disable-nls --disable-shared --disable-threads --disable-libssp \
  --disable-libquadmath --disable-libgomp --disable-libatomic --without-isl \
  --enable-newlib-nano-formatted-io --enable-languages=c,lto > $L/gcc-configure.log 2>&1
make all-gcc > $L/gcc-make.log 2>&1
make install-gcc > $L/gcc-install.log 2>&1
make clean-target-libgcc > $L/libgcc-clean.log 2>&1
make all-target-libgcc > $L/libgcc-make.log 2>&1
make install-target-libgcc > $L/libgcc-install.log 2>&1
echo "gcc done"
mv ~/tdm-build/newlib ~/tdm-build/newlib.old
mkdir -p ~/tdm-build/newlib && cd ~/tdm-build/newlib
CFLAGS_FOR_TARGET="-g -Os" ~/tdm-newlib/configure --target=tdm-elf --prefix=$HOME/tdm-tools \
  --enable-newlib-nano-formatted-io --enable-newlib-io-long-long \
  --enable-newlib-nano-malloc --enable-newlib-reent-small \
  --disable-newlib-fvwrite-in-streamio --disable-newlib-fseek-optimization \
  --disable-newlib-wide-orient --disable-newlib-unbuf-stream-opt \
  --enable-lite-exit --enable-newlib-global-atexit \
  --disable-newlib-multithread --disable-nls > $L/newlib-configure.log 2>&1
make > $L/newlib-make.log 2>&1 && make install > $L/newlib-install.log 2>&1
echo "newlib done"
