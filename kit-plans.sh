#!/bin/bash
# SPDX-License-Identifier: GPL-3.0-or-later
# kit-plans.sh MACHINE MODE CPU [-D...]: in the xspe tree of this folder, a build for MACHINE in MODE (empty: its own) and the processor CPU
# (XSPE_CPU_MODEL), its ctil, and
# the plan files of its kit, in planfiles/. The seconds of that go to plan-seconds, the files that the searches read to plan-reads, the set's name as xspe's cmake/planset.cmake asks for it
# (machine, mode, processor) to $GITHUB_ENV as SET. ctil itself runs on this machine,
# whatever processor the plans are for: XSPE_NATIVE_CFLAGS is its own. No plan comes from a published set but the one that -D names.
set -o pipefail
machine=$1 mode=$2 cpu=$3; shift 3; [ -z "$mode" ] || set -- "-DXSPE_MODE=$mode" "$@"
case "$machine$mode$cpu" in ''|*[!a-z0-9_.-]*) echo "'$machine', '$mode' or '$cpu' is no name"; exit 2;; esac
sudo apt-get update -qq && sudo apt-get install -y -qq --no-install-recommends clang-18 llvm-18 lld-18 ninja-build libvulkan-dev > apt.log 2>&1 || { tail -5 apt.log; exit 1; }
cmake -S . -B build -G Ninja -DCMAKE_BUILD_TYPE=Release -DCMAKE_C_COMPILER=clang-18 -DXSPE_MACHINE="$machine" -DXSPE_CPU_MODEL="$cpu" \
  -DXSPE_VK_LIMITS=spec -DXSPE_WITH_SDL3=OFF "-DXSPE_NATIVE_CFLAGS=-march=x86-64-v3;-mtune=generic" -DXSPE_CTIL_GPU_BACKENDS=none \
  -DXSPE_CTIL_WORKERS="$(nproc)" -DXSPE_SEARCH_CACHE="$PWD/kept" -DXSPE_CTIL_CACHE=OFF -DXSPE_PLAN_SET=OFF "$@" > configure.log 2>&1 || { tail -40 configure.log; exit 1; }
grep -i 'plan set' configure.log
cmake --build build --target ctil > build.log 2>&1 || { tail -40 build.log; exit 1; }
mapfile -t plans < <(ninja -C build -t targets all | sed -nE 's#^(gen/([a-z0-9_]*pl[0-9]*|x86tiles)\.lisp): .*#\1#p' | sort -u)
[ ${#plans[@]} -gt 0 ] || { echo "no plan file in this build"; exit 1; }
echo "${plans[@]}"; t=$SECONDS
ninja -C build -j 1 "${plans[@]}" 2>&1 | grep -v '^\[' | tail -60 | tee plans.log || exit 1
for f in "${plans[@]}"; do [ -f "build/$f" ] || { echo "build/$f was not made"; exit 1; }; done
echo "$((SECONDS - t))" > plan-seconds
python3 "$(dirname "$0")/plan-reads.py" list build > plan-reads || { cat plan-reads; exit 1; }
echo "SET=$machine-$(sed -n 's/^XSPE_MODE:[A-Z]*=//p' build/CMakeCache.txt)-$cpu" >> "$GITHUB_ENV"
mkdir -p planfiles && cd build && cp "${plans[@]}" ../planfiles/
