#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""plan-reads.py list BUILD: the files of xspe's checkout that the plan searches of the build BUILD are named by, one a line: what each search reads
(gen/*.bulk, and the BASE of its step) and ctil's own identity (what tools/ctil/ctilid.h is made from). When none of them changes, no plan does. And the two that say what a kit searches (src/isel/files.cmake, the machine's
own machine.cmake), which are all of a build that searches nothing.
plan-reads.py reached READS SET OLD NEW, in a checkout with both commits: those of SET's files that changed from OLD to NEW, by READS, the lines
"set<TAB>file" of plan-publish.sh's reads.tsv. SET may be a pattern (gba-*-znver5). Exit 0: none, 10: some, 3: READS has no such set.
plan-reads.py jobs READS NEW < MATRIX: plan-matrix.py's jobs less those that would find what they found: since the commit that the set was searched at
("set<TAB># commit" in READS) no file of it has changed, and none has come into a folder of src/isa that it reads. An option of ctil that cmake changes
is not seen."""
import fnmatch, functools, glob, json, os, re, subprocess, sys


def out(*a):
    return subprocess.run(a, check=True, capture_output=True, text=True).stdout


def lines(build):
    src, machine = (re.search(r'^%s:\w+=(.*)$' % k, open(build + '/CMakeCache.txt').read(), re.M)[1] for k in ('CMAKE_HOME_DIRECTORY', 'XSPE_MACHINE'))
    src += '/'
    text = ''.join(open(x).read() for x in glob.glob(build + '/gen/*.bulk')) + ' '.join(re.findall(r'-DBASE=[^"]*', open(build + '/build.ninja').read()))
    says = ['src/isel/files.cmake', 'src/sys/%s/machine.cmake' % machine]
    if not text:
        return says
    search = re.findall(re.escape(src) + r'([^;"\s|\\$]*\.lisp)', text)
    ctil = [x[len(src):] for x in out('ninja', '-C', build, '-t', 'inputs', 'tools/ctil/ctilid.h').splitlines() if x.startswith(src)]
    here = set(out('git', '-C', src, 'ls-files').splitlines())  # not what the build made
    search, ctil = here & set(search), here & set(ctil)
    if not search or len(ctil) < 25:
        sys.exit('plan-reads.py: %s names %d files of its searches and %d of ctil: it is written in another way than this script reads' % (build, len(search), len(ctil)))
    return sorted(search | ctil | set(says))


@functools.cache
def table(reads):
    t = {}
    for x in open(reads):
        s, f = x.rstrip('\n').split('\t')
        t.setdefault(s, set()).add(f)
    return t


@functools.cache
def changed(old, new):
    """the files that differ, and the folders of src/isa with a new one"""
    d = [x.split('\t') for x in out('git', 'diff', '--name-status', '--no-renames', old, new).splitlines()]
    return {f for _, f in d}, {os.path.dirname(f) for s, f in d if s == 'A' and f.startswith('src/isa/')}


@functools.cache
def here(commit):
    """whether the checkout has COMMIT or can fetch it: that of a set may have been a branch's, which is gone"""
    ask = ['git', 'cat-file', '-e', commit + '^{commit}']
    if subprocess.run(ask, capture_output=True).returncode == 0:
        return True
    subprocess.run(['git', 'fetch', '-q', '--depth', '1', 'origin', commit], capture_output=True)
    if subprocess.run(ask, capture_output=True).returncode == 0:
        return True
    print('%s, which sets were searched at, is nowhere now: their kits are searched' % commit[:9], file=sys.stderr)
    return False


def stays(reads, name, new):
    mine = [f for s, f in table(reads).items() if fnmatch.fnmatchcase(s, name)]
    for files in mine:
        at = [f[2:] for f in files if f.startswith('# ')]
        if len(at) != 1:
            return False
        if not here(at[0]):
            return False
        differ, folders = changed(at[0], new)
        if differ & files or folders & {os.path.dirname(f) for f in files}:
            return False
    return bool(mine)


if sys.argv[1:2] == ['list'] and len(sys.argv) == 3:
    sys.stdout.writelines(x + '\n' for x in lines(sys.argv[2]))
elif sys.argv[1:2] == ['reached'] and len(sys.argv) == 6:
    reads, name, old, new = sys.argv[2:]
    mine = {f for s, files in table(reads).items() if fnmatch.fnmatchcase(s, name) for f in files if not f.startswith('# ')}
    if not mine:
        print('%s has no %s' % (reads, name))
        sys.exit(3)
    got = sorted(mine & changed(old, new)[0])
    print('\n'.join(got) or 'none of the %d files' % len(mine))
    sys.exit(10 if got else 0)
elif sys.argv[1:2] == ['jobs'] and len(sys.argv) == 4:
    jobs = json.load(sys.stdin)['include']
    print(json.dumps({'include': [j for j in jobs if not stays(sys.argv[2], '%s-%s-%s' % (j['machine'], j['mode'] or '*', j['cpu']), sys.argv[3])]}))
else:
    sys.exit(__doc__)
