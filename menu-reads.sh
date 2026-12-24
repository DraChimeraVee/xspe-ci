#!/bin/bash
# SPDX-License-Identifier: GPL-3.0-or-later
# menu-reads.sh OUT [MACHINE...]: run in a tree of scarletnx/xspe. Can the menu still read the tree's CMake files? xspe's menu configures a kit with
# its own reader (tools/gui, no CMake), which knows only the commands that somebody taught it: a new one in a cmake file leaves every package
# without a kit, and no CMake says so. This builds the reader and lets it configure each MACHINE (subleq, the smallest, then nx and ps3, which come
# to the most of the files), 25 seconds. It fetches nothing.
# 0: it reads them. 1: the tree's fault, "FAIL menu: ...". 2: this machine's, "FAIL menu, not by the tree: ...", and nothing is known of the tree.
set -u
export LC_ALL=C  # the compiler's words are read below
out=${1:?the output folder}; shift; [ $# != 0 ] || set -- subleq nx ps3
mkdir -p "$out" || exit 2
runner() { echo "FAIL menu, not by the tree: $*. So the menu's reader was not tried to its end; start the run again or mend the runner"; exit 2; }

# what this machine must have: make, and a C compiler that makes a program
command -v make > /dev/null || runner "there is no make here"
command -v cc > /dev/null || runner "there is no C compiler (cc) here"
printf '#include <stdio.h>\n#include <math.h>\nint main(int c, char **v) { return v[0] ? (int)floor(c / 2.0) : 1; }\n' > "$out/t.c"
if ! { cc -o "$out/t" "$out/t.c" -lm && "$out/t"; } > "$out/t.log" 2>&1; then runner "cc makes no program: $(grep -m1 . "$out/t.log")"; fi

# what LOG says that a package, the network or the disk is missing, which is no fault of the tree
missing() {
    local h
    h=$(grep -A1 'fatal error: .*: No such file' "$1" | grep -oE '#include *<[^>]+>' | head -1 | sed 's/.*<//; s/>//')
    if [ -n "$h" ] && [ -z "$(find . -path ./.git -prune -o -path "*/$h" -print -quit)" ]; then echo "<$h> is missing here, a package's header"; return 0; fi
    grep -m1 -iE 'cannot find -l|No space left on device|could not resolve host|temporary failure in name resolution|connection (timed out|refused|reset)|network is unreachable' "$1"
}
say() { grep -E 'error|Error' "$1" | head -12 | cut -c1-400; }

timeout 300 make -s -C tools/gui USE_LIBGIT2=0 xmbtools > "$out/make.log" 2>&1; r=$?
if [ $r != 0 ]; then
    say "$out/make.log"
    m=$(missing "$out/make.log") && runner "$m"
    echo "FAIL menu: tools/gui does not build (make: status $r)"; exit 1
fi
# the reader comes only to the branches that this machine takes, and cmake/ccache.cmake's want ccache, which a user's machine has more often than a
# runner: one that only runs its command stands in for it. (a27bbb230's cmake_path(IS_PREFIX) is there: without it that tree is green here)
if ! command -v ccache > /dev/null; then
    mkdir -p "$out/bin" && printf '#!/bin/sh\nexec "$@"\n' > "$out/bin/ccache" && chmod +x "$out/bin/ccache" && PATH=$PATH:$out/bin
fi
bad=0
for machine; do
    XDG_DATA_HOME=$out/xdg timeout 300 tools/gui/xmbtools --build "$machine" --configure-only --src "$PWD" --out "$out/$machine" > "$out/$machine.log" 2>&1; r=$?
    if [ $r = 0 ]; then echo "menu: its reader configures $machine"; continue; fi
    say "$out/$machine.log"
    m=$(missing "$out/$machine.log") && runner "$m"
    e=$(grep -m1 '^error' "$out/$machine.log" | cut -c1-300)
    echo "FAIL menu: its reader does not configure $machine (status $r): ${e:-no error line, see the log}"; bad=1
done
exit $bad
