#!/bin/bash
# kept-runs.sh HOST MACHINE: off, fill, take, check; each a new process in a new folder that gets only the shader cache of the run before. Ends well when the
# four reports are the same, blocks were taken and none differs.
# A block that remembers an address shows itself only when addresses move between the runs. The kernel moves them on a native host. qemu-user gives a program
# the same ones each time (and -B moves qemu's side alone), so each run gets another size of the address space, -R; ppc64's image stays at 0x100000000 even
# then, unless the loader starts it.
set -u; H=$1 M=$2; V=nightly-2026-12-31-6199e88 N=1.32.0-6199e88; B=https://github.com/scarletnx/amberlith/releases/download/$V; X=; mkdir -p out img
get() { curl -sSfL --retry 8 --retry-all-errors -o "img/$1" "$B/$1" || exit 1; I=img/$1; }
case $M in
ps1) get "amberlith-ps1-disc-$N.zip"; (cd img && unzip -q ./*.zip); I=$(find img -name '*.cue' | head -1); X="--cards --frames 36000";;
ps2) get "amberlith-ps2-$N.iso"; X="--cards --frames 360000";;
ctr) get "amberlith-$N.3dsx"; X="--frames 1000000 --insns 20000000000";;
gba) get "amberlith-$N.gba"; X="--frames 20000";;
nds) get "amberlith-$N.nds"; X="--frames 20000";;
nx) get "amberlith-$N.nro"; X="--frames 20000";;
*) echo "no program of ours for $M"; exit 1;;
esac
case $H in
ppc64) Q=(qemu-ppc64-static -cpu 970 -L /usr/powerpc64-linux-gnu) P=(/usr/powerpc64-linux-gnu/lib64/ld64.so.1);;
riscv64) Q=(qemu-riscv64-static -L /usr/riscv64-linux-gnu) P=();;
*) Q=() P=(); readelf -h kit.out | grep "Type:"; cat /proc/sys/kernel/randomize_va_space;; # DYN and 2: the image moves
esac
C=; bad=0; first=
for r in "off 0 0x3000000000" "fill 1 0x2000000000" "take 1 0x3800000000" "check 2 0x2800000000"; do read -r w k a <<< "$r"; F=fs-$w; mkdir -p "$F"; [ -n "$C" ] && cp -r "$C" "$F/shader-cache"
 R=(); [ ${#Q[@]} = 0 ] || R=(-R "$a"); s=$SECONDS; L=out/$w.log
 timeout 4800 "${Q[@]}" "${R[@]}" "${P[@]}" ./kit.out "$I" --headless --deterministic --input-dev none --no-gpu $X --fs-root "$F" --kept-translations "$k" > "$L" 2>&1; e=$?
 [ -d "$F/shader-cache" ] && C=$F/shader-cache
 m=$(grep -a '"type"' "$L" | md5sum | cut -c1-12); [ -z "$first" ] && first=$m; [ "$m" = "$first" ] || bad=1
 echo "$w: exit $e, $((SECONDS - s)) s, $(grep -ac '"type":"case"' "$L") cases, report $m"
 grep -a "^kept trans\|^run: blocks\|^run: instructions [0-9]" "$L" | cut -c1-320; [ $e = 0 ] || tail -5 "$L" | cut -c1-300; done
grep -aqE "^kept trans.* differ 0$" out/check.log && grep -aqE "disk, [1-9][0-9]* taken" out/take.log || bad=1
[ $bad = 0 ] && echo "verdict: the same" || { echo "verdict: LOOK"; exit 1; }
