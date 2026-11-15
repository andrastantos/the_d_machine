#!/bin/bash
set -e
export PATH=$HOME/tdm-tools/bin:$PATH
L=$HOME/tdm-build/logs
mkdir -p ~/tdm-build/binutils && cd ~/tdm-build/binutils
~/tdm-binutils-gdb/configure --target=tdm-elf --prefix=$HOME/tdm-tools \
  --disable-nls --disable-gdbserver --disable-gprofng > $L/binutils-configure.log 2>&1
make > $L/binutils-make.log 2>&1 && make install > $L/binutils-install.log 2>&1
echo "binutils done"
mkdir -p ~/tdm-build/gcc && cd ~/tdm-build/gcc
~/tdm-gcc/configure --target=tdm-elf --prefix=$HOME/tdm-tools --with-newlib \
  --disable-nls --disable-shared --disable-threads --disable-libssp \
  --disable-libquadmath --disable-libgomp --disable-libatomic --without-isl \
  --enable-newlib-nano-formatted-io --enable-languages=c,lto > $L/gcc-configure.log 2>&1
make all-gcc all-target-libgcc > $L/gcc-make.log 2>&1
make install-gcc install-target-libgcc > $L/gcc-install.log 2>&1
echo "gcc done"
mkdir -p ~/tdm-build/newlib && cd ~/tdm-build/newlib
# newlib's configure.host asks for -Os for TDM, but in CPPFLAGS, which the
# default CFLAGS (-g -O2) follow and override: set CFLAGS to -Os too.
CFLAGS_FOR_TARGET="-g -Os" ~/tdm-newlib/configure --target=tdm-elf --prefix=$HOME/tdm-tools \
  --enable-newlib-nano-formatted-io --enable-newlib-io-long-long \
  --enable-newlib-nano-malloc --enable-newlib-reent-small \
  --disable-newlib-fvwrite-in-streamio --disable-newlib-fseek-optimization \
  --disable-newlib-wide-orient --disable-newlib-unbuf-stream-opt \
  --enable-lite-exit --enable-newlib-global-atexit \
  --disable-newlib-multithread --disable-nls > $L/newlib-configure.log 2>&1
make > $L/newlib-make.log 2>&1 && make install > $L/newlib-install.log 2>&1
echo "newlib done"
