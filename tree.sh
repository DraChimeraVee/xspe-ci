#!/bin/bash
# SPDX-License-Identifier: GPL-3.0-or-later
# tree.sh MACHINE [-D...]: the build tree of the xspe checkout in this folder, in build/, configured for the tests of MACHINE (XSPE_MACHINE) and
# with nothing built. What it keeps between runs is in ~/tree (the action `tree` restores it): cpm and deps (fetched sources, FFmpeg), cc (ccache),
# runs (ctil's run cache), search (the plan searches). No processor of a runner is in it: they differ from run to run.
set -o pipefail
machine=$1; shift
case "$machine" in ''|*[!a-z0-9_/.-]*) echo "'$machine' is no machine's name"; exit 2;; esac
K=$HOME/tree; mkdir -p "$K"/{cpm,deps,cc,runs,search}
t=$SECONDS
cmake -S . -B build -G Ninja -DCMAKE_BUILD_TYPE=Release -DCMAKE_C_COMPILER=/usr/lib/llvm-23/bin/clang -DXSPE_MACHINE="$machine" -DXSPE_ENABLE_TESTING=ON \
  "-DXSPE_NATIVE_CFLAGS=-march=x86-64-v3;-mtune=generic" -DXSPE_CPU_MODEL=x86-64-v3 -DXSPE_VK_LIMITS=spec -DXSPE_CTIL_GPU_BACKENDS=none \
  -DXSPE_CTIL_WORKERS="$(nproc)" -DXSPE_CTIL_CACHE="$K/runs" -DXSPE_CTIL_CACHE_MAX=4096 -DXSPE_SEARCH_CACHE="$K/search" -DXSPE_SEARCH_CACHE_MAX=2048 \
  -DXSPE_DEPS_CACHE="$K/deps" -DCPM_SOURCE_CACHE="$K/cpm" -DXSPE_CCACHE=ON -DXSPE_CCACHE_DIR="$K/cc" "$@" > configure.log 2>&1 || { tail -60 configure.log; exit 1; }
echo "configured for $machine in $((SECONDS - t)) s: $(ctest --test-dir build -N | sed -n 's/^Total Tests: //p') tests"
