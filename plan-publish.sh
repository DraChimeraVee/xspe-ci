#!/bin/bash
# SPDX-License-Identifier: GPL-3.0-or-later
# plan-publish.sh COMMIT DIR [SKIPPED_DIR]: the sets in DIR (plan-set.py's .tar.xz and .list) as assets of the release plans-COMMIT, then a line of each in index.tsv
# of the release plan-sets, "commit<TAB>name<TAB>sha256<TAB>size", the last one last (xspe's cmake/planset.cmake reads it).
# Beside it reads.tsv, "name<TAB>file[<TAB>sha256]": what each set's last searches read of xspe (plan-reads.py), and "name<TAB># commit"; a kit with nothing to
# search (a .list alone) is only there. seconds.tsv, "name<TAB>seconds": the longest that a set's searches ever took, for the order of the next
# run's jobs (plan-matrix.py). Not the last time: of searches that the search cache had it says nothing about the next ones.
# skips.tsv, "name<TAB>count": consecutive runs a kit was skipped because main moved (plan-skip.py). GH_TOKEN, GH_REPO: gh's.
# A run calls this many times, and runs call it side by side: the ref $PLAN_LOCK is held while the release is read and written (a concurrency group
# keeps one job waiting and cancels the others). A set whose line index.tsv already has is left as it is.
set -eo pipefail
sha=$1 dir=$2 skipped_dir=${3:-}
[[ "$sha" =~ ^[0-9a-f]{40}$ ]] || { echo "'$sha' is no commit"; exit 2; }
shopt -s nullglob
lists=(); [ ! -d "$dir" ] || lists=("$dir"/*.list)
skips=(); [ -z "$skipped_dir" ] || [ ! -d "$skipped_dir" ] || skips=("$skipped_dir"/*.skip)
if [ ${#lists[@]} -eq 0 ] && [ ${#skips[@]} -eq 0 ]; then
  echo "no set to publish"; exit 0
fi

lock=${PLAN_LOCK:-locks/plan-sets}
# the lock is a ref to a commit that says when it was taken; one older than 10 minutes is of a job that died
take() {
  local tree mine held at i
  tree=$(gh api "repos/$GH_REPO/commits/${GITHUB_SHA:-HEAD}" --jq .commit.tree.sha)
  for ((i = 0; i < 240; i++)); do
    mine=$(gh api "repos/$GH_REPO/git/commits" -f "message=plan-publish lock $(date +%s) run ${GITHUB_RUN_ID:-by hand}" -f "tree=$tree" --jq .sha)
    ! gh api "repos/$GH_REPO/git/refs" -f "ref=refs/$lock" -f "sha=$mine" > /dev/null 2> lock-why || return 0
    grep -q 'already exists' lock-why || { cat lock-why; return 1; }
    held=$(gh api "repos/$GH_REPO/git/ref/$lock" --jq .object.sha 2> /dev/null) || continue
    at=$(gh api "repos/$GH_REPO/git/commits/$held" --jq .message | awk '{print $3}') || continue
    if (($(date +%s) - at > 600)); then
      echo "the lock $lock was taken at $at and never given back: taken away"
      gh api -X DELETE "repos/$GH_REPO/git/refs/$lock" > /dev/null || true
    else
      sleep "${PLAN_LOCK_WAIT:-5}"
    fi
  done
  echo "the lock $lock was not to be had"; return 1
}
take
trap 'gh api -X DELETE "repos/$GH_REPO/git/refs/$lock" > /dev/null || echo "the lock $lock stays for 10 minutes"' EXIT

gh release view plan-sets > /dev/null 2>&1 || gh release create plan-sets --latest=false --title "The index of the plan sets" \
  --notes "index.tsv: commit, name, sha256 and size of each set's archive, the last one last. reads.tsv: what each set was searched from, and at which commit. seconds.tsv: the longest that its searches took. skips.tsv: consecutive runs a kit was skipped."
# fetch NAME FILE: the asset NAME of plan-sets as FILE, empty only when the release has none. A failed download is an error: taken as empty it
# would write an index of this call's lines alone
fetch() {
  local has
  has=$(gh release view plan-sets --json assets --jq '.assets[].name')
  grep -qx "$1" <<< "$has" || { : > "$2"; return 0; }
  gh release download plan-sets -p "$1" -O "$2" --clobber || { sleep 5; gh release download plan-sets -p "$1" -O "$2" --clobber; }
}
fetch index.tsv was.tsv

: > new.tsv
keep=(); files=()
for l in "${lists[@]}"; do
  n=$(basename "$l" .list); a=$dir/$n.tar.xz
  grep -qx "# commit $sha" "$l" || { echo "$n is not of $sha"; exit 1; }
  if grep -qx "# searches 0" "$l"; then keep+=("$l"); files+=("$l"); continue; fi
  [ -f "$a" ] || { echo "$n has no archive"; exit 1; }
  line=$(printf '%s\t%s\t%s\t%s' "$sha" "$n" "$(sha256sum < "$a" | cut -c1-64)" "$(stat -c %s "$a")")
  ! grep -qxF "$line" was.tsv || continue
  echo "$line" >> new.tsv; keep+=("$l"); files+=("$a" "$l")
done
lists=("${keep[@]}")
if [ -s new.tsv ]; then
  gh release view "plans-$sha" > /dev/null 2>&1 || gh release create "plans-$sha" --latest=false --title "Plans of xspe ${sha:0:9}" \
    --notes "The plan searches of scarletnx/xspe at $sha. Each .list says what its set was searched for, with each file's size and sha256."
  gh release upload "plans-$sha" --clobber "${files[@]}"
fi
upload_meta=()
if [ ${#lists[@]} -gt 0 ]; then
  for l in "${lists[@]}"; do n=$(basename "$l" .list); printf '%s\t# %s\n' "$n" "$sha"; sed -n "s/^# read /$n\t/p" "$l"; done > new-reads.tsv
  fetch reads.tsv was-reads.tsv
  awk -F '\t' 'NR == FNR {new[$1] = 1; next} !($1 in new)' new-reads.tsv was-reads.tsv > reads.tsv; cat new-reads.tsv >> reads.tsv
  fetch seconds.tsv was-seconds.tsv
  for l in "${lists[@]}"; do sed -n "s/^# seconds /$(basename "$l" .list)\t/p" "$l"; done | cat was-seconds.tsv - |
    awk -F '\t' '!($1 in s) || $2 + 0 > s[$1] {s[$1] = $2 + 0} END {for (n in s) print n "\t" s[n]}' | sort > seconds.tsv
  upload_meta+=(reads.tsv seconds.tsv)
fi
fetch skips.tsv skips.tsv
python3 "$(dirname "$0")/plan-skip.py" update skips.tsv "$dir" "$skipped_dir"
upload_meta+=(skips.tsv)
gh release upload plan-sets --clobber "${upload_meta[@]}"
# the index last: whoever reads a line of it finds its set
if [ -s new.tsv ]; then
  awk -F '\t' 'NR == FNR {new[$1 FS $2] = 1; next} !(($1 FS $2) in new)' new.tsv was.tsv > index.tsv; cat new.tsv >> index.tsv
  gh release upload plan-sets --clobber index.tsv
fi
echo "$(wc -l < new.tsv) sets published, ${#lists[@]} kits searched, ${#skips[@]} kits skipped" | tee -a "${GITHUB_STEP_SUMMARY:-/dev/null}"
