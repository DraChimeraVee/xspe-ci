#!/bin/bash
# SPDX-License-Identifier: GPL-3.0-or-later
# kit-plans.sh MACHINE MODE CPU [-D...]: in the xspe tree of this folder, a build for MACHINE in MODE (empty: its own) and the processor CPU
# (XSPE_CPU_MODEL), its ctil, and
# the plan files of its kit, in planfiles/. The seconds of that go to plan-seconds, the files that the searches read to plan-reads, the set's name as xspe's cmake/planset.cmake asks for it
# (machine, mode, processor) to $GITHUB_ENV as SET. ctil itself runs on this machine,
# whatever processor the plans are for: XSPE_NATIVE_CFLAGS is its own. No plan comes from a published set but the one that -D names.
# Optional PLAN_PAIR=<pair>: build only x86tiles.lisp and <pair>pl*.lisp from the bulk manifest (plan-reads still records the full kit).
# Optional KIT_APT_CACHE=<dir>: reuse/populate cached .deb packages to avoid repeated apt-get network latency.
set -o pipefail
machine=$1 mode=$2 cpu=$3; shift 3; [ -z "$mode" ] || set -- "-DXSPE_MODE=$mode" "$@"
case "$machine$mode$cpu" in ''|*[!a-z0-9_.-]*) echo "'$machine', '$mode' or '$cpu' is no name"; exit 2;; esac
[ -z "${PLAN_PAIR:-}" ] || [[ "$PLAN_PAIR" =~ ^[a-z0-9_]+$ ]] || { echo "PLAN_PAIR '$PLAN_PAIR' is no pair name"; exit 2; }

pkgs=()
for p in clang-18 llvm-18 lld-18 ninja-build libvulkan-dev; do
  dpkg -s "$p" > /dev/null 2>&1 || pkgs+=("$p")
done
if [ ${#pkgs[@]} -gt 0 ]; then
  installed=0
  if [ -n "${KIT_APT_CACHE:-}" ] && ls "$KIT_APT_CACHE"/debs/*.deb > /dev/null 2>&1; then
    if sudo DEBIAN_FRONTEND=noninteractive dpkg -i --force-confnew "$KIT_APT_CACHE"/debs/*.deb > apt.log 2>&1; then
      still=()
      for p in "${pkgs[@]}"; do dpkg -s "$p" > /dev/null 2>&1 || still+=("$p"); done
      if [ ${#still[@]} -eq 0 ]; then
        installed=1
        echo "kit-apt cache hit: installed $(ls "$KIT_APT_CACHE"/debs/*.deb | wc -l) cached .debs"
      fi
    fi
    if [ "$installed" -eq 0 ]; then
      sudo DEBIAN_FRONTEND=noninteractive apt-get -f install -y -qq >> apt.log 2>&1 || true
    fi
  fi
  if [ "$installed" -eq 0 ]; then
    if [ -n "${KIT_APT_CACHE:-}" ]; then
      debs="$KIT_APT_CACHE/debs"
      mkdir -p "$debs/partial"
      sudo apt-get update -qq > apt.log 2>&1 &&
        sudo apt-get install -y -qq --no-install-recommends --download-only -o "Dir::Cache::archives=$debs" "${pkgs[@]}" >> apt.log 2>&1 &&
        sudo apt-get install -y -qq --no-install-recommends -o "Dir::Cache::archives=$debs" "${pkgs[@]}" >> apt.log 2>&1 || { tail -10 apt.log; exit 1; }
      sudo chown -R "$(id -u):$(id -g)" "$KIT_APT_CACHE" || true
      rm -rf "$debs/partial" "$debs/lock"
    else
      sudo apt-get update -qq && sudo apt-get install -y -qq --no-install-recommends "${pkgs[@]}" > apt.log 2>&1 || { tail -5 apt.log; exit 1; }
    fi
  fi
fi

case "$(uname -m)" in
  aarch64|arm64) native_cflags="-march=armv8.2-a;-mtune=generic" ;;
  *) native_cflags="-march=x86-64-v3;-mtune=generic" ;;
esac
extra_cpu_args=()
if [ "$cpu" = "armv8.2-a" ]; then
  extra_cpu_args+=("-DXSPE_A64_FEATURES=crc32;lse;rdm;fp16")
fi
cmake -S . -B build -G Ninja -DCMAKE_BUILD_TYPE=Release -DCMAKE_C_COMPILER=clang-18 -DXSPE_MACHINE="$machine" -DXSPE_CPU_MODEL="$cpu" \
  -DXSPE_VK_LIMITS=spec -DXSPE_WITH_SDL3=OFF "-DXSPE_NATIVE_CFLAGS=${native_cflags}" -DXSPE_CTIL_GPU_BACKENDS=none \
  -DXSPE_CTIL_WORKERS="$(nproc)" -DXSPE_SEARCH_CACHE="$PWD/kept" -DXSPE_CTIL_CACHE=OFF -DXSPE_PLAN_SET=OFF "${extra_cpu_args[@]}" "$@" > configure.log 2>&1 || { tail -40 configure.log; exit 1; }
grep -i 'plan set' configure.log
if [ -x ctil-bin/ctil ]; then
  # Reuse cached ctil binary without rebuilding ctil1/2/3/4, while keeping build/tools/ctil/ctilid.h rules intact for plan-reads.py.
  python3 - build/build.ninja <<'PY' || exit 1
import re, sys
p = sys.argv[1]
t = open(p).read()
t, n = re.subn(r'^build tools/ctil/ctil:[^\n]*(?:\n  [^\n]*)*\n', '', t, flags=re.M)
if n != 1:
  sys.exit('kit-plans.sh: expected 1 build tools/ctil/ctil edge in %s, found %d' % (p, n))
def strip(m):
  pre, oo = m.group(1), m.group(2)
  if pre.startswith('build tools/ctil/'):
    return m.group(0)
  oo = re.sub(r' tools/ctil/(?:ctil[0-9]+|ctil_engines[0-9]+|ctil_objs)\b', '', oo)
  return pre if oo.strip() == '||' else pre + oo
t = re.sub(r'^(build [^\n]*?)( \|\|[^\n]*)', strip, t, flags=re.M)
open(p, 'w').write(t)
PY
  mkdir -p build/tools/ctil && cp ctil-bin/ctil build/tools/ctil/ctil && chmod +x build/tools/ctil/ctil || exit 1
  echo "using cached ctil-bin/ctil"
else
  cmake --build build --target ctil > build.log 2>&1 || { tail -40 build.log; exit 1; }
fi

# Capture the full kit read list before optional per-pair bulk filtering so reads.tsv is identical to an unsplit run.
python3 "$(dirname "$0")/plan-reads.py" list build > plan-reads || { cat plan-reads; exit 1; }

mapfile -t plans < <(ninja -C build -t targets all | sed -nE 's#^(gen/([a-z0-9_]*pl[0-9]*|[a-z0-9_]*tiles)\.lisp): .*#\1#p' | sort -u)
[ ${#plans[@]} -gt 0 ] || { echo "no plan file in this build"; exit 1; }
printf '%s\n' "${plans[@]}" > plan-targets-all

if [ -n "${PLAN_PAIR:-}" ]; then
  # Filter the bulk manifest to keep host tiles + the requested pair alone so multi-pair kits run pairs in parallel.
  # Record plan-targets-all and plan-targets-built from kit-plans.bulk (excluding hosthw/texdec targets outside the kit plan set).
  python3 - build/gen/kit-plans.bulk "$PLAN_PAIR" plan-targets-all plan-targets-built <<'PY' || exit 1
import os, re, sys
bulk_path, want, all_out, built_out = sys.argv[1], sys.argv[2], sys.argv[3], sys.argv[4]
if not os.path.isfile(bulk_path):
  sys.exit('kit-plans.sh: %s not found for PLAN_PAIR=%s' % (bulk_path, want))
lines = open(bulk_path).read().splitlines()
sections, cur = [], []
for ln in lines:
  if not ln:
    continue
  cur.append(ln)
  if ln == 'END':
    sections.append(cur)
    cur = []
if cur:
  sys.exit('kit-plans.sh: unterminated section in %s' % bulk_path)
kept, found_want, found_pairs, all_targets, built_targets = [], False, [], [], []
pair_re = re.compile(r'/gen/([a-z0-9_]+)pl[0-9]*\.lisp$')
plan_re = re.compile(r'/gen/((?:[a-z0-9_]*pl[0-9]*|[a-z0-9_]*tiles)\.lisp)$')
for sec in sections:
  if not sec[0].startswith('OUT|'):
    sys.exit('kit-plans.sh: malformed section start %r in %s' % (sec[0], bulk_path))
  out = sec[0][4:]
  pm = plan_re.search(out)
  rel = ('gen/' + pm.group(1)) if pm else None
  if rel:
    all_targets.append(rel)
  m = pair_re.search(out)
  if m:
    found_pairs.append(m.group(1))
    if m.group(1) == want:
      kept.append(sec)
      found_want = True
      if rel:
        built_targets.append(rel)
  elif out.endswith('tiles.lisp'):
    kept.append(sec)
    if rel:
      built_targets.append(rel)
if not found_want:
  sys.exit('kit-plans.sh: PLAN_PAIR=%s not found in %s (have pairs: %s)' % (want, bulk_path, ', '.join(sorted(set(found_pairs)))))
with open(bulk_path, 'w') as fp:
  for sec in kept:
    fp.write('\n'.join(sec) + '\n')
with open(all_out, 'w') as fp:
  for t in sorted(set(all_targets)):
    fp.write(t + '\n')
with open(built_out, 'w') as fp:
  for t in sorted(set(built_targets)):
    fp.write(t + '\n')
PY
  mapfile -t plans < <(printf '%s\n' "${plans[@]}" | grep -E "^gen/([a-z0-9_]*tiles|${PLAN_PAIR}pl[0-9]*)\.lisp$")
  [ ${#plans[@]} -gt 0 ] || { echo "PLAN_PAIR=$PLAN_PAIR matched no plan target"; exit 1; }
else
  printf '%s\n' "${plans[@]}" > plan-targets-built
fi

echo "${plans[@]}"; t=$SECONDS
ninja -C build -j 1 "${plans[@]}" 2>&1 | grep -v '^\[' | tail -60 | tee plans.log || exit 1
for f in "${plans[@]}"; do [ -f "build/$f" ] || { echo "build/$f was not made"; exit 1; }; done
echo "$((SECONDS - t))" > plan-seconds
set_name="$machine-$(sed -n 's/^XSPE_MODE:[A-Z]*=//p' build/CMakeCache.txt)-$cpu"
[ -z "${GITHUB_ENV:-}" ] || echo "SET=$set_name" >> "$GITHUB_ENV"
echo "$set_name" > plan-set-name
mkdir -p planfiles && cd build && cp "${plans[@]}" ../planfiles/
