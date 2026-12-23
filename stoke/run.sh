#!/bin/bash
# run.sh PAIR ARM: in an xspe tree with build/tools/ctil/ctil, one cold plan search of PAIR with its engines counted (probe.lisp); ARM: full, chains256 (STOKE's 8 chains 256, as an unpinned build picks them), or
# off-ARM.lisp's change. The plans go to res/PAIR-ARM.plans, the counts to res/PAIR-ARM.counts.
D=$(cd "$(dirname "$0")" && pwd); P=$1 A=$2 F=$1
case $P in
ppcx86)  G="'isa.ppc::ppu (isel-host :x86) :strategy :best :narrow-scalar t";;
spux86)  G="'isa.spu::spu (isel-host :x86) :strategy :best :limit 3600";;
ppca64)  F=a64; G="'isa.ppc::ppu (isel-host :a64) :narrow-scalar t :limit 3600";;
spua64)  F=a64; G="'isa.spu::spu (isel-host :a64) :limit 3600";;
mipsx86) G="'isa.mips::r5900 (isel-host :x86) :limit 3600";;
vux86)   G="'isa.vu::vu-upper (isel-host :x86) :limit 3600";;
*) echo "no pair '$P'"; exit 2;;
esac
[ "$A" != best ] || G="$G :strategy :best" # a pair that declares the cover alone, with the e-graph and the enumeration too
mkdir -p res; O=res/$P-$A
{ echo "(in-package :isel)"; [ "$A" = full ] || [ "$A" = chains256 ] || [ "$A" = best ] || cat "$D/off-$A.lisp" || exit 2
echo "(let ((r (multiple-value-list (guest-plans $G))) (*print-pretty* nil)) (dolist (p (first r)) (format t \"~S~%\" p)) (dolist (p (second r)) (format t \"(:refused ~S ~S)~%\" (first p) (second p))))
(probe-report)"; } > $O.form.lisp
t=$SECONDS
build/tools/ctil/ctil --workers "$(nproc)" --set isel-stoke-chains=$([ "$A" = chains256 ] && echo 256 || echo 8) --eval $(cat "$D/$F.files") "$D/probe.lisp" $O.form.lisp > $O.plans 2> $O.err; rc=$?
sed -n 's/^.*warning: PROBE /PROBE /p' $O.err > $O.counts; grep -v 'warning: PROBE ' $O.err | tail -20
echo "$P $A rc=$rc $((SECONDS - t)) s, $(nproc) workers, $(grep -vc '^(:refused' $O.plans) instructions with plans" | tee -a res/log.txt "$GITHUB_STEP_SUMMARY"
exit $rc
