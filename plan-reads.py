#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""plan-reads.py list BUILD: the files of xspe's checkout that the plan searches of the build BUILD are named by, one a line as "file<TAB>sha256":
what each search reads (gen/*.bulk, and the BASE of its step) and ctil's own identity (what tools/ctil/ctilid.h is made from). When none of them
changes, no plan does. And the two that say what a kit searches (src/isel/files.cmake, the machine's own machine.cmake), which are all of a build
that searches nothing.
plan-reads.py reached READS SET OLD NEW, in a checkout with both commits: those of SET's files that changed from OLD to NEW, by READS, the lines
"set<TAB>file[<TAB>sha256]" of plan-publish.sh's reads.tsv. SET may be a pattern (gba-*-znver5). Exit 0: none, 10: some, 3: READS has no such set.
plan-reads.py jobs READS NEW [BASE] < MATRIX: plan-matrix.py's jobs less those that would find what they found: since the commit that the set was searched
at ("set<TAB># commit" in READS) no file of it has changed, and none has come into a folder of src/isa that it reads. With BASE, the same from BASE to NEW:
the kits that the change BASE..NEW reaches. A kit that READS does not have is kept. An option of ctil that cmake changes is not seen."""
import fnmatch, functools, glob, hashlib, json, os, re, subprocess, sys


def out(*a):
    return subprocess.run(a, check=True, capture_output=True, text=True).stdout


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for chunk in iter(lambda: f.read(65536), b''):
            h.update(chunk)
    return h.hexdigest()


def _read(path):
    with open(path) as fp:
        return fp.read()


def lines(build):
    cache = _read(build + '/CMakeCache.txt')
    src, machine = (re.search(r'^%s:\w+=(.*)$' % k, cache, re.M)[1] for k in ('CMAKE_HOME_DIRECTORY', 'XSPE_MACHINE'))
    src += '/'
    text = ''.join(_read(x) for x in glob.glob(build + '/gen/*.bulk')) + ' '.join(re.findall(r'-DBASE=[^"]*', _read(build + '/build.ninja')))
    model_files = [p for p in ('cmake/buildmodel.cmake', 'cmake/hostcpu.c') if os.path.isfile(os.path.join(src, p))]
    says = ['src/isel/files.cmake', 'src/sys/%s/machine.cmake' % machine] + model_files
    if not text:
        paths = sorted(says)
    else:
        search = re.findall(re.escape(src) + r'([^;"\s|\\$]*\.lisp)', text)
        ctil = [x[len(src):] for x in out('ninja', '-C', build, '-t', 'inputs', 'tools/ctil/ctilid.h').splitlines() if x.startswith(src)]
        here = set(out('git', '-C', src, 'ls-files').splitlines())  # not what the build made
        search, ctil = here & set(search), here & set(ctil)
        if not search or len(ctil) < 25:
            sys.exit('plan-reads.py: %s names %d files of its searches and %d of ctil: it is written in another way than this script reads' % (build, len(search), len(ctil)))
        paths = sorted(search | ctil | set(says))
    return ['%s\t%s' % (rel, sha256_file(os.path.join(src, rel))) for rel in paths]


def parse_line(line):
    """Parse a reads.tsv line ("set<TAB>file[<TAB>sha256]" or "set<TAB># commit") into (set_name, entry, sha256_or_none)."""
    parts = line.rstrip('\r\n').split('\t')
    if len(parts) == 2:
        return parts[0], parts[1], None
    if len(parts) == 3:
        return parts[0], parts[1], parts[2]
    raise ValueError('plan-reads.py: expected 2 or 3 columns in reads.tsv, got %d: %r' % (len(parts), line))


def entries(reads):
    """Return {set_name: {'commit': commit_or_none, 'files': {relpath: sha256_or_none}}} from READS."""
    by_set = {}
    with open(reads) as fp:
        for x in fp:
            if not x.strip():
                continue
            s, f, sha = parse_line(x)
            rec = by_set.setdefault(s, {'commit': None, 'files': {}})
            if f.startswith('# '):
                rec['commit'] = f[2:]
            else:
                rec['files'][f] = sha
    return by_set


@functools.cache
def table(reads):
    t = {}
    with open(reads) as fp:
        for x in fp:
            if not x.strip():
                continue
            s, f, _ = parse_line(x)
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


def stays(reads, name, new, base=None):
    mine = [f for s, f in table(reads).items() if fnmatch.fnmatchcase(s, name)]
    for files in mine:
        at = [base] if base else [f[2:] for f in files if f.startswith('# ')]
        if len(at) != 1:
            return False
        if not here(at[0]):
            return False
        differ, folders = changed(at[0], new)
        if differ & files or folders & {os.path.dirname(f) for f in files}:
            return False
    return bool(mine)


def main(argv=None):
    args = sys.argv[1:] if argv is None else argv
    if args[:1] == ['list'] and len(args) == 2:
        sys.stdout.writelines(x + '\n' for x in lines(args[1]))
    elif args[:1] == ['reached'] and len(args) == 5:
        reads, name, old, new = args[1:]
        mine = {f for s, files in table(reads).items() if fnmatch.fnmatchcase(s, name) for f in files if not f.startswith('# ')}
        if not mine:
            print('%s has no %s' % (reads, name))
            sys.exit(3)
        got = sorted(mine & changed(old, new)[0])
        print('\n'.join(got) or 'none of the %d files' % len(mine))
        sys.exit(10 if got else 0)
    elif args[:1] == ['jobs'] and len(args) in (3, 4):
        base = args[3] if len(args) == 4 else None
        if base and not here(base):
            sys.exit('plan-reads.py: the base %s is not to be had' % base)
        jobs = json.load(sys.stdin)['include']
        print(json.dumps({'include': [j for j in jobs if not stays(args[1], '%s-%s-%s' % (j['machine'], j['mode'] or '*', j['cpu']), args[2], base)]}))
    else:
        sys.exit(__doc__)


if __name__ == '__main__':
    main()
