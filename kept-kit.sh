#!/bin/bash
# kept-kit.sh HOST MACHINE: the machine's kit with its CPU recompiled onto HOST (native, ppc64 or riscv64), in ./kit.out
set -eu; H=$1 M=$2; export PATH=/usr/lib/llvm-23/bin:$PATH; s=$SECONDS; mkdir -p out; A=(-DCMAKE_C_COMPILER=clang -DXSPE_KIT_PARTS=8)
if [ "$H" != native ]; then
 case $H in ppc64) T=powerpc64-linux-gnu F=-mcpu=970;; riscv64) T=riscv64-linux-gnu F=-march=rv64gc;; *) echo "no host $H: native, ppc64 or riscv64"; exit 1;; esac
 cat > cross.cmake <<X
set(CMAKE_SYSTEM_NAME Linux)
set(CMAKE_SYSTEM_PROCESSOR $H)
set(CMAKE_C_COMPILER /usr/lib/llvm-23/bin/clang)
set(CMAKE_C_COMPILER_TARGET $T)
set(CMAKE_FIND_ROOT_PATH /usr/$T)
set(CMAKE_FIND_ROOT_PATH_MODE_PROGRAM NEVER)
set(CMAKE_FIND_ROOT_PATH_MODE_LIBRARY ONLY)
set(CMAKE_FIND_ROOT_PATH_MODE_INCLUDE ONLY)
set(CMAKE_FIND_ROOT_PATH_MODE_PACKAGE ONLY)
X
 # native is the building machine's CPU, which a cross build is not for
 # CTIL_CODE_EMULATED: qemu-user keeps running the old block where a new one was written over it, unless the page's rights change
 A=("-DCMAKE_TOOLCHAIN_FILE=$PWD/cross.cmake" -DXSPE_BUILD_CC=/usr/lib/llvm-23/bin/clang "-DXSPE_NATIVE_CFLAGS=$F" -DCMAKE_C_FLAGS=-DCTIL_CODE_EMULATED=1 -DXSPE_FILE_HOST=pread -DXSPE_NET_HOST=sockets -DXSPE_WAIT_HOST=epoll) # qemu-user refuses io_uring
fi
cd xspe
cmake -S . -B build -G Ninja -DCMAKE_BUILD_TYPE=Release -DXSPE_ENABLE_TESTING=OFF "-DXSPE_MACHINE=$M" -DXSPE_MACHINE_INTERP=OFF -DXSPE_ISEL_SUPEROPT=OFF -DXSPE_PLAN_SET=OFF \
 -DXSPE_KIT_CC=cc "${A[@]}" > ../out/cmake.log 2>&1 || { tail -40 ../out/cmake.log; exit 1; }
grep -i "recompil\|interpret" ../out/cmake.log | head -12
t=$(ninja -C build -t targets all | grep -oE '^kit\.[^:/ ]*: C_EXEC' | head -1 | cut -d: -f1); echo "target $t"; [ -n "$t" ]
ninja -C build "$t" > ../out/ninja.log 2>&1 || { grep -aE '^ctil: |rror:|FAILED' ../out/ninja.log | head -20 | cut -c1-600; tail -15 ../out/ninja.log | cut -c1-600; exit 1; }
cp "build/$t" ../kit.out; file ../kit.out | cut -c1-200; echo "$t after $((SECONDS - s)) s"
