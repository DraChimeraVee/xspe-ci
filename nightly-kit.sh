#!/bin/bash
# SPDX-License-Identifier: GPL-3.0-or-later
# nightly-kit.sh KIT OUT: configure, lower (ctil --emit), compile and link one non-PC kit of scarletnx/xspe in the
# current directory, without running it. Writes OUT/kit-KIT.json and build logs; exits non-zero if configure, ctil,
# compile, link or post-build packing check fails.
#
# Kits:
#   horizon-nx   nx targeting Horizon (AArch64 freestanding ELF + NRO, XSPE_GPU=sw; run on an ARM64 host)
#   lv2-n64      n64 targeting PS3 LV2 with recompiler (PPC64 ELFv2 ELF + lv2pack.py check)
#   android-n64  n64 targeting Android arm64-v8a app shared library (NDK clang, -Wl,--no-undefined)
set -uo pipefail

if [ $# -lt 2 ]; then
  echo "usage: nightly-kit.sh KIT OUT" >&2
  exit 2
fi
kit=$1
out=$2
case "$kit" in
  horizon-nx|lv2-n64|android-n64) ;;
  *) echo "nightly-kit.sh: unknown kit '$kit' (expected horizon-nx, lv2-n64, or android-n64)" >&2; exit 2 ;;
esac

mkdir -p "$out"
out=$(cd "$out" && pwd)
build='build-kit'
t0=$SECONDS
sha=$(git rev-parse HEAD 2>/dev/null || echo "")

case "$kit" in
  horizon-nx)  platform=horizon; machine=nx ;;
  lv2-n64)     platform=lv2;     machine=n64 ;;
  android-n64) platform=android; machine=n64 ;;
esac

write_result() {
  local ok=$1 stage=$2 artifact=$3 bytes=$4 text_bytes=$5 err=$6
  local secs=$((SECONDS - t0))
  python3 - "$out/kit-$kit.json" "$kit" "$platform" "$machine" "$sha" "$ok" "$stage" "$secs" "$artifact" "$bytes" "$text_bytes" "$err" <<'PY'
import json, sys
path, name, platform, machine, sha, ok, stage, secs, artifact, bytes_, text_bytes, err = sys.argv[1:]
data = {
    'name': name,
    'platform': platform,
    'machine': machine,
    'sha': sha,
    'ok': ok == '1',
    'stage': stage,
    'secs': int(secs),
    'artifact': artifact,
    'bytes': int(bytes_),
    'text_bytes': int(text_bytes),
    'error': err,
}
with open(path, 'w') as f:
    json.dump(data, f, indent=2)
    f.write('\n')
PY
  if [ -n "${GITHUB_STEP_SUMMARY:-}" ]; then
    if [ "$ok" = 1 ]; then
      local size_note
      size_note=$(python3 -c 'import sys; b, tb = int(sys.argv[1]), int(sys.argv[2]); s = "%s B (%.1f MiB)" % (format(b, ","), b / 1048576.0); print(s + (", .text %s B" % format(tb, ",") if tb > 0 else ""))' "$bytes" "$text_bytes")
      echo "- \`$kit\` (${platform}/${machine} at \`${sha:0:10}\`): **ok** — \`$artifact\` ($size_note, ${secs} s)" >> "$GITHUB_STEP_SUMMARY"
    else
      echo "- \`$kit\` (${platform}/${machine} at \`${sha:0:10}\`): **FAIL** at \`$stage\` (${secs} s) — \`$err\`" >> "$GITHUB_STEP_SUMMARY"
    fi
  fi
}

elf_text_bytes() {
  local bin=$1
  local sz=${XSPE_CI_SIZE:-/usr/lib/llvm-23/bin/llvm-size}
  [ -x "$sz" ] || sz=$(command -v llvm-size-23 || command -v llvm-size || command -v size || true)
  if [ -z "$sz" ] || [ ! -x "$sz" ] || [ ! -f "$bin" ]; then
    echo 0
    return
  fi
  "$sz" "$bin" 2>/dev/null | awk 'NR==2 && $1 ~ /^[0-9]+$/ { print $1; found=1 } END { if (!found) print 0 }'
}

first_error() {
  local log=$1 fallback=$2
  python3 - "$log" "$fallback" <<'PY'
import re, sys
path, fallback = sys.argv[1], sys.argv[2]
try:
    lines = open(path, errors='replace').read().splitlines()
except OSError:
    print(fallback)
    sys.exit(0)
patterns = (
    r'undefined symbol',
    r'ld\.lld: error:',
    r'^lv2pack\.py:',
    r'^ctil:',
    r'CMake Error',
    r'\berror:',
    r'^FAILED:',
)
def clean(s):
    s = re.sub(r'/home/runner/work/[^/]+/[^/]+/', '', s.strip())
    s = s.replace('`', "'").replace('|', '\\|')
    return s if len(s) <= 200 else s[:197] + '...'
names = sorted({m.group(1) for m in (re.search(r'undefined symbol: (.+)', l) for l in lines) if m})
if len(names) > 1:
    print(clean('%d undefined symbols: %s' % (len(names), ', '.join(names))))
    sys.exit(0)
for pat in patterns:
    for i, line in enumerate(lines):
        if re.search(pat, line):
            if line.strip().startswith('CMake Error') and i + 1 < len(lines) and lines[i + 1].strip():
                line = lines[i + 1]
            print(clean(line))
            sys.exit(0)
for line in reversed(lines):
    if line.strip():
        print(clean(line))
        sys.exit(0)
print(fallback)
PY
}

fail_stage() {
  local stage=$1 log=$2 fallback=$3
  local err
  err=$(first_error "$log" "$fallback")
  echo "nightly-kit.sh: $kit failed at $stage: $err" >&2
  if [ -f "$log" ]; then
    local names
    names=$(grep -aoE 'undefined symbol: .+' "$log" | sort -u)
    [ -z "$names" ] || printf '%s\n' "--- every undefined symbol ---" "$names"
    grep -aE 'undefined symbol|ld\.lld:|lv2pack\.py:|ctil:|CMake Error|error:|FAILED:' "$log" | head -n 30 | cut -c1-600 || true
    echo "--- tail $log ---"
    tail -n 25 "$log" | cut -c1-600 || true
  fi
  write_result 0 "$stage" "" 0 0 "$err"
  exit 1
}

cc=${XSPE_CI_CLANG:-/usr/lib/llvm-23/bin/clang}
lld=${XSPE_CI_LLD:-/usr/lib/llvm-23/bin/ld.lld}
objcopy=${XSPE_CI_OBJCOPY:-/usr/lib/llvm-23/bin/llvm-objcopy}
[ -x "$cc" ] || cc=$(command -v clang-23 || command -v clang || true)
[ -x "$lld" ] || lld=$(command -v ld.lld-23 || command -v ld.lld || true)
[ -x "$objcopy" ] || objcopy=$(command -v llvm-objcopy-23 || command -v llvm-objcopy || true)

if [ -z "$cc" ] || [ ! -x "$cc" ]; then
  write_result 0 configure "" 0 0 "clang-23 not found"
  exit 1
fi

# ld.lld stops at 20 errors, and a kit whose system lacks a part of the host layer has more names than that: one run
# names them all. XSPE_LLD links the kit alone (ctil takes the machine's linker); Android's takes the flag below
if [ -n "$lld" ]; then
  mkdir -p "$build"
  lld_all=$(cd "$build" && pwd)/ld.lld-all-errors
  printf '#!/bin/sh\nexec "%s" --error-limit=0 "$@"\n' "$lld" > "$lld_all"
  chmod +x "$lld_all"
fi

workers=$(nproc 2>/dev/null || getconf _NPROCESSORS_ONLN 2>/dev/null || echo 1)
cmake_args=(
  -S . -B "$build" -G Ninja
  -DCMAKE_BUILD_TYPE=Release
  "-DCMAKE_C_COMPILER=$cc"
  "-DXSPE_PLATFORM=$platform"
  "-DXSPE_MACHINE=$machine"
  -DXSPE_KIT_CC=cc
  -DXSPE_ENABLE_TESTING=OFF
  -DXSPE_ISEL_SUPEROPT=OFF
  -DXSPE_PLAN_SET=OFF
  -DXSPE_CTIL_GPU_BACKENDS=none
  "-DXSPE_CTIL_WORKERS=$workers"
)

case "$kit" in
  horizon-nx)
    if [ -z "$lld" ] || [ -z "$objcopy" ]; then
      write_result 0 configure "" 0 0 "ld.lld or llvm-objcopy not found for horizon"
      exit 1
    fi
    cmake_args+=(
      -DXSPE_GPU=sw
      "-DXSPE_LLD=$lld_all"
      "-DXSPE_LLVM_OBJCOPY=$objcopy"
    )
    ;;
  lv2-n64)
    if [ -z "$lld" ]; then
      write_result 0 configure "" 0 0 "ld.lld not found for lv2"
      exit 1
    fi
    cmake_args+=(
      -DXSPE_MACHINE_INTERP=OFF
      "-DXSPE_LLD=$lld_all"
    )
    ;;
  android-n64)
    ndk=${ANDROID_NDK_LATEST_HOME:-${ANDROID_NDK_HOME:-${ANDROID_NDK_ROOT:-}}}
    if [ -z "$ndk" ] || [ ! -d "$ndk" ]; then
      ndk=$(find /usr/local/lib/android/sdk/ndk -maxdepth 1 -mindepth 1 -type d 2>/dev/null | sort -V | tail -n 1 || true)
    fi
    if [ -z "$ndk" ] || [ ! -d "$ndk" ]; then
      write_result 0 configure "" 0 0 "no Android NDK found (ANDROID_NDK_LATEST_HOME / ANDROID_NDK_HOME / ANDROID_NDK_ROOT)"
      exit 1
    fi
    echo "nightly-kit.sh: using Android NDK $ndk"
    grep -m 1 '^Pkg\.Revision' "$ndk/source.properties" 2>/dev/null || true
    cmake_args+=(
      "-DXSPE_ANDROID_NDK=$ndk"
      -DXSPE_ANDROID_API=30
      -DXSPE_ANDROID_ABI=arm64-v8a
      -DXSPE_ANDROID_ROOTED=OFF
      -DXSPE_MACHINE_INTERP=OFF
      -DXSPE_VK_LIMITS=spec
      -DCMAKE_SHARED_LINKER_FLAGS=-Wl,--error-limit=0
    )
    ;;
esac

echo "nightly-kit.sh: configuring $kit (${platform}/${machine} at ${sha:0:12})"
if ! cmake --fresh "${cmake_args[@]}" > "$out/configure.log" 2>&1; then
  fail_stage configure "$out/configure.log" "cmake configure failed"
fi
grep -iE 'recompil|interpret|android:|gpu host:|build cpu:' "$out/configure.log" | head -n 12 || true

# Reuse cached ctil-bin/ctil when available so we skip rebuilding ctil1/2/3/4 on every nightly kit job.
used_cached_ctil=0
if [ -x ctil-bin/ctil ]; then
  if python3 - "$build/build.ninja" <<'PY'
import re, sys
p = sys.argv[1]
t = open(p).read()
t, n = re.subn(r'^build tools/ctil/ctil:[^\n]*(?:\n  [^\n]*)*\n', '', t, flags=re.M)
if n != 1:
    sys.exit('expected 1 build tools/ctil/ctil edge in %s, found %d' % (p, n))
def strip(m):
    pre, oo = m.group(1), m.group(2)
    if pre.startswith('build tools/ctil/'):
        return m.group(0)
    oo = re.sub(r' tools/ctil/(?:btil|btil_core|ctil[0-9]+|ctil_engines[0-9]+|ctil_objs)\b', '', oo)
    return pre if oo.strip() == '||' else pre + oo
t = re.sub(r'^(build [^\n]*?)( \|\|[^\n]*)', strip, t, flags=re.M)
open(p, 'w').write(t)
PY
  then
    mkdir -p "$build/tools/ctil"
    cp ctil-bin/ctil "$build/tools/ctil/ctil"
    chmod +x "$build/tools/ctil/ctil"
    used_cached_ctil=1
    echo "nightly-kit.sh: using cached ctil-bin/ctil"
  fi
fi

if [ "$used_cached_ctil" -eq 0 ]; then
  echo "nightly-kit.sh: building ctil"
  if ! cmake --build "$build" --target ctil > "$out/ctil.log" 2>&1; then
    fail_stage ctil "$out/ctil.log" "ctil build failed"
  fi
fi

echo "nightly-kit.sh: building and linking kit target for $kit"
if ! cmake --build "$build" --target kit > "$out/kit.log" 2>&1; then
  fail_stage link "$out/kit.log" "kit build/link failed"
fi

artifact=""
size_elf=""
case "$kit" in
  horizon-nx)
    elf=$(find "$build" -maxdepth 1 -type f -name 'kit.nx.*.elf' | head -n 1)
    nro=$(find "$build" -maxdepth 1 -type f -name 'kit.nx.*.nro' | head -n 1)
    if [ -z "$elf" ] || [ ! -s "$elf" ] || [ -z "$nro" ] || [ ! -s "$nro" ]; then
      fail_stage link "$out/kit.log" "missing or empty horizon kit ELF/NRO output"
    fi
    artifact=$(basename "$nro")
    bytes=$(wc -c < "$nro")
    size_elf=$elf
    ;;
  lv2-n64)
    elf=$(find "$build" -maxdepth 1 -type f -name 'kit.n64.*.elf' | head -n 1)
    if [ -z "$elf" ] || [ ! -s "$elf" ]; then
      fail_stage link "$out/kit.log" "missing or empty lv2 kit ELF output"
    fi
    grep -m 1 '^lv2pack\.py:' "$out/kit.log" || true
    artifact=$(basename "$elf")
    bytes=$(wc -c < "$elf")
    size_elf=$elf
    ;;
  android-n64)
    so=$(find "$build" -maxdepth 1 -type f -name 'libkit.n64.*.so' | head -n 1)
    if [ -z "$so" ] || [ ! -s "$so" ]; then
      fail_stage link "$out/kit.log" "missing or empty android kit shared library output"
    fi
    artifact=$(basename "$so")
    bytes=$(wc -c < "$so")
    size_elf=$so
    ;;
esac

text_bytes=$(elf_text_bytes "$size_elf")
file "$build/$artifact" 2>/dev/null | cut -c1-200 || true
echo "nightly-kit.sh: $kit linked $artifact ($bytes bytes, .text $text_bytes bytes) in $((SECONDS - t0)) s"
write_result 1 link "$artifact" "$bytes" "$text_bytes" ""
