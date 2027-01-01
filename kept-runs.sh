#!/bin/bash
# kept-runs.sh HOST MACHINE: off, fill, take, check; each a new process in a new folder that gets only the shader cache of the run before. Ends well when the
# four reports are the same, each has its END line, blocks were taken and none differs. Without END four runs in which the guest's program falls over at
# once are four equal reports. END is the program's last line where it gets there; the 3DS, GBA, NDS and Switch runs stop at a limit, and need a case.
# A block that remembers an address shows itself only when addresses move between the runs. The kernel moves them on a native host. qemu-user gives a program
# the same ones each time (and -B moves qemu's side alone), so each run gets another size of the address space, -R; ppc64's image stays at 0x100000000 even
# then, unless the loader starts it.
set -u; H=$1 M=$2; V=nightly-2026-12-31-6199e88 N=1.32.0-6199e88; B=https://github.com/scarletnx/amberlith/releases/download/$V; X=; mkdir -p out img
get() { curl -sSfL --retry 8 --retry-all-errors -o "img/$1" "$B/$1" || exit 1; I=("img/$1"); }; REPORT='"type"' END='"type":"case"'
case $M in
ps1) get "amberlith-ps1-disc-$N.zip"; (cd img && unzip -q ./*.zip); I=("$(find img -name '*.cue' | head -1)"); X="--cards --frames 36000"; END='"type":"summary"';;
ps2) get "amberlith-ps2-$N.iso"; X="--cards --frames 360000"; END='"type":"summary"';;
ctr) get "amberlith-$N.3dsx"; X="--frames 1000000 --insns 20000000000";;
gba) get "amberlith-$N.gba"; X="--frames 20000";;
nds) get "amberlith-$N.nds"; X="--frames 20000";;
nx) get "amberlith-$N.nro"; X="--frames 20000";;
n64) I=(); X="--frames 300 --frame-hash 1"; REPORT='^frame.*hash' END='^frame 300 hash' # free programs (Unlicense): packed pictures and fractals
 for f in Compress/LZ77/LZ77ROMGFX/LZ77ROMGFX Compress/HUFFMAN/HUFFMANROMGFX/HUFFMANROMGFX Compress/DCT/FastQuantizationMultiBlockGFX16BIT/FastQuantizationMultiBlockGFX16BIT \
  CP1/Fractal/32BPP/320X240/Mandelbrot/Double/Mandelbrot32BPP320X240; do n=img/$(basename $f).n64; I+=("$n")
  curl -sSfL --retry 8 --retry-all-errors -o "$n" "https://raw.githubusercontent.com/PeterLemon/N64/7085543e4a19d8c539fc9e0a4d2869e788b4ed4b/$f.N64" || exit 1; done;;
*) echo "no program of ours for $M"; exit 1;;
esac
case $H in
ppc64) Q=(qemu-ppc64-static -cpu power9 -L /usr/powerpc64-linux-gnu) P=(/usr/powerpc64-linux-gnu/lib64/ld64.so.1);;
riscv64) Q=(qemu-riscv64-static -L /usr/riscv64-linux-gnu) P=();;
*) Q=() P=(); readelf -h kit.out | grep "Type:"; cat /proc/sys/kernel/randomize_va_space;; # DYN and 2: the image moves
esac
# the four runs of one image; its report is the test program's own lines, or the hash of every picture for a program that has none
series() {
 local I=$1 C= first= bad=0 r w k a F L R s e m; echo "== $I"; rm -rf fs-*
 for r in "off 0 0x3000000000" "fill 1 0x2000000000" "take 1 0x3800000000" "check 2 0x2800000000"; do read -r w k a <<< "$r"; F=fs-$w; mkdir -p "$F"; [ -n "$C" ] && cp -r "$C" "$F/shader-cache"
  R=(); [ ${#Q[@]} = 0 ] || R=(-R "$a"); s=$SECONDS; L=out/$(basename "$I" | cut -d. -f1)-$w.log
  timeout 4800 "${Q[@]}" "${R[@]}" "${P[@]}" ./kit.out "$I" --headless --deterministic --input-dev none --no-gpu $X --fs-root "$F" --kept-translations "$k" > "$L" 2>&1; e=$?
  [ -d "$F/shader-cache" ] && C=$F/shader-cache
  m=$(grep -aE "$REPORT" "$L" | md5sum | cut -c1-12); [ -z "$first" ] && first=$m; [ "$m" = "$first" ] || bad=1; grep -aqE "$END" "$L" || { bad=1; echo "$w: no line with $END"; }
  echo "$w: exit $e, $((SECONDS - s)) s, $(grep -acE "$REPORT" "$L") lines, report $m"
  grep -a "^kept trans\|^run: blocks\|^run: instructions [0-9]" "$L" | cut -c1-320; [ $e = 0 ] || { bad=1; tail -5 "$L" | cut -c1-300; }
  case $w in take) grep -aqE "disk, [1-9][0-9]* taken" "$L" || bad=1;; check) grep -aqE "^kept trans.* differ 0$" "$L" || bad=1;; esac; done
 [ $bad = 0 ] && echo "verdict: the same" || echo "verdict: LOOK"; return $bad
}
all=0; for i in "${I[@]}"; do series "$i" || all=1; done; exit $all
