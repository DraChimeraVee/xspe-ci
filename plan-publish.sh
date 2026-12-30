#!/bin/bash
# SPDX-License-Identifier: GPL-3.0-or-later
# plan-publish.sh COMMIT DIR [SKIPPED_DIR]: the sets in DIR (plan-set.py's .tar.xz and .list) as assets of the release plans-COMMIT, then a line of each in index.tsv
# of the release plan-sets, "commit<TAB>name<TAB>sha256<TAB>size", the last one last (xspe's cmake/planset.cmake reads it).
# Beside it reads.tsv, "name<TAB>file[<TAB>sha256]": what each set's last searches read of xspe (plan-reads.py), and "name<TAB># commit"; a kit with nothing to
# search (a .list alone) is only there. seconds.tsv, "name<TAB>seconds": the longest that a set's searches ever took, for the order of the next
# run's jobs (plan-matrix.py). Not the last time: of searches that the search cache had it says nothing about the next ones.
# skips.tsv, "name<TAB>count": consecutive runs a kit was skipped because main moved (plan-skip.py). GH_TOKEN, GH_REPO: gh's.
set -eo pipefail
sha=$1 dir=$2 skipped_dir=${3:-}
[[ "$sha" =~ ^[0-9a-f]{40}$ ]] || { echo "'$sha' is no commit"; exit 2; }
shopt -s nullglob
lists=(); [ ! -d "$dir" ] || lists=("$dir"/*.list)
skips=(); [ -z "$skipped_dir" ] || [ ! -d "$skipped_dir" ] || skips=("$skipped_dir"/*.skip)
if [ ${#lists[@]} -eq 0 ] && [ ${#skips[@]} -eq 0 ]; then
  echo "no set to publish"; exit 0
fi
: > new.tsv
for l in "${lists[@]}"; do
  n=$(basename "$l" .list); a=$dir/$n.tar.xz
  grep -qx "# commit $sha" "$l" || { echo "$n is not of $sha"; exit 1; }
  ! grep -qx "# searches 0" "$l" || continue
  [ -f "$a" ] || { echo "$n has no archive"; exit 1; }
  printf '%s\t%s\t%s\t%s\n' "$sha" "$n" "$(sha256sum < "$a" | cut -c1-64)" "$(stat -c %s "$a")"
done > new.tsv
if [ -s new.tsv ]; then
  gh release view "plans-$sha" > /dev/null 2>&1 || gh release create "plans-$sha" --latest=false --title "Plans of xspe ${sha:0:9}" \
    --notes "The plan searches of scarletnx/xspe at $sha. Each .list says what its set was searched for, with each file's size and sha256."
  gh release upload "plans-$sha" --clobber "$dir"/*.tar.xz "$dir"/*.list
fi
gh release view plan-sets > /dev/null 2>&1 || gh release create plan-sets --latest=false --title "The index of the plan sets" \
  --notes "index.tsv: commit, name, sha256 and size of each set's archive, the last one last. reads.tsv: what each set was searched from, and at which commit. seconds.tsv: the longest that its searches took. skips.tsv: consecutive runs a kit was skipped."
upload_meta=()
if [ ${#lists[@]} -gt 0 ]; then
  for l in "${lists[@]}"; do n=$(basename "$l" .list); printf '%s\t# %s\n' "$n" "$sha"; sed -n "s/^# read /$n\t/p" "$l"; done > new-reads.tsv
  gh release download plan-sets -p reads.tsv -O was-reads.tsv --clobber 2> /dev/null || : > was-reads.tsv
  awk -F '\t' 'NR == FNR {new[$1] = 1; next} !($1 in new)' new-reads.tsv was-reads.tsv > reads.tsv; cat new-reads.tsv >> reads.tsv
  gh release download plan-sets -p seconds.tsv -O was-seconds.tsv --clobber 2> /dev/null || : > was-seconds.tsv
  for l in "${lists[@]}"; do sed -n "s/^# seconds /$(basename "$l" .list)\t/p" "$l"; done | cat was-seconds.tsv - |
    awk -F '\t' '!($1 in s) || $2 + 0 > s[$1] {s[$1] = $2 + 0} END {for (n in s) print n "\t" s[n]}' | sort > seconds.tsv
  upload_meta+=(reads.tsv seconds.tsv)
fi
gh release download plan-sets -p skips.tsv -O skips.tsv --clobber 2> /dev/null || : > skips.tsv
python3 "$(dirname "$0")/plan-skip.py" update skips.tsv "$dir" "$skipped_dir"
upload_meta+=(skips.tsv)
gh release upload plan-sets --clobber "${upload_meta[@]}"
# the index last: whoever reads a line of it finds its set
if [ -s new.tsv ]; then
  gh release download plan-sets -p index.tsv -O was.tsv --clobber 2> /dev/null || : > was.tsv
  awk -F '\t' 'NR == FNR {new[$1 FS $2] = 1; next} !(($1 FS $2) in new)' new.tsv was.tsv > index.tsv; cat new.tsv >> index.tsv
  gh release upload plan-sets --clobber index.tsv
fi
echo "$(wc -l < new.tsv) sets published, ${#lists[@]} kits searched, ${#skips[@]} kits skipped" | tee -a "${GITHUB_STEP_SUMMARY:-/dev/null}"
