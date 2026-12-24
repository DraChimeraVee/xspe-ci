#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""plan-reads.py list BUILD: the files of xspe's checkout that the plan searches of the build BUILD are named by, one a line: what each search reads
(gen/*.bulk, and the BASE of its step) and ctil's own identity (what tools/ctil/ctilid.h is made from). When none of them changes, no plan does. Nothing for a build that searches nothing.
plan-reads.py reached READS SET OLD NEW, in a checkout with both commits: those of SET's files that changed from OLD to NEW, by READS, the lines
"set<TAB>file" of plan-publish.sh's reads.tsv. SET may be a pattern (gba-*-znver5). Exit 0: none, 10: some, 3: READS has no such set."""
import fnmatch, glob, re, subprocess, sys


def out(*a):
    return subprocess.run(a, check=True, capture_output=True, text=True).stdout


def lines(build):
    src = re.search(r'^CMAKE_HOME_DIRECTORY:\w+=(.*)$', open(build + '/CMakeCache.txt').read(), re.M)[1] + '/'
    text = ''.join(open(x).read() for x in glob.glob(build + '/gen/*.bulk')) + ' '.join(re.findall(r'-DBASE=[^"]*', open(build + '/build.ninja').read()))
    if not text:
        return []
    search = re.findall(re.escape(src) + r'([^;"\s|\\$]*\.lisp)', text)
    ctil = [x[len(src):] for x in out('ninja', '-C', build, '-t', 'inputs', 'tools/ctil/ctilid.h').splitlines() if x.startswith(src)]
    here = set(out('git', '-C', src, 'ls-files').splitlines())  # not what the build made
    search, ctil = here & set(search), here & set(ctil)
    if not search or len(ctil) < 25:
        sys.exit('plan-reads.py: %s names %d files of its searches and %d of ctil: it is written in another way than this script reads' % (build, len(search), len(ctil)))
    return sorted(search | ctil)


if sys.argv[1:2] == ['list'] and len(sys.argv) == 3:
    sys.stdout.writelines(x + '\n' for x in lines(sys.argv[2]))
elif sys.argv[1:2] == ['reached'] and len(sys.argv) == 6:
    reads, name, old, new = sys.argv[2:]
    mine = {f for s, f in (x.rstrip('\n').split('\t') for x in open(reads)) if fnmatch.fnmatchcase(s, name)}
    if not mine:
        print('%s has no %s' % (reads, name))
        sys.exit(3)
    changed = sorted(mine & set(out('git', 'diff', '--name-only', '--no-renames', old, new).splitlines()))
    print('\n'.join(changed) or 'none of the %d files' % len(mine))
    sys.exit(10 if changed else 0)
else:
    sys.exit(__doc__)
