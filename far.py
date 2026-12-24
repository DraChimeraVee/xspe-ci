#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""far.py: commands of xspe's own tools, and its golden tests, on GitHub's machines, as if they had run here.

  far.py [-C TREE] [--at COMMIT] -- COMMAND...            a script of the tree's tools/ci, or ctil
  far.py [-C TREE] [--at COMMIT] --list FILE              one command a line, all in one run, on up to 10 machines (5 while others wait)
  far.py [-C TREE] [--at COMMIT] --tests REGEX [--machine M] [--parts N]     golden tests whose name matches (ctest -R)

TREE (here) is a git tree of xspe with a remote that is scarletnx/xspe. What it has and GitHub has not goes along: local commits and uncommitted edits;
nothing is pushed. With --at it is COMMIT, without edits. A --ctil in a command can be left out: the ctil there is that of the same sources.
Output and exit code are the command's; far's own lines go to stderr as "far: ...". Exit 125: it could not run. Ctrl-C ends the run there too.
The runs are those of the workflow sweep.yml of --repo OWNER/NAME, or FAR_REPO (DraChimeraVee/xspe-ci): a fork of it does, and needs no right in the original.
It needs git, python3 and gh, logged in as somebody who may start workflows there.

How. HEAD, and the edits as one more commit made with an index of its own: the tree, its index and its refs stay as they are. There the edits are taken apart
again, so git shows HEAD and a changed tree, as here; origin/main is this clone's, and what --base names goes too. It all travels as a git bundle in the
workflow's inputs (LIMIT letters), or as a loose blob of the repository. The repository is public, and so are its logs. Refused: an untracked file that is binary or large, and an added line with
this machine's name or its home folder. All callers share one look a LOOK seconds, which costs GitHub's count of requests nothing while nothing changed (ETag).
State: ~/.local/state/far (runs-*.json; times.json: the seconds that a command took; ctil/KEY: the ctils that came back, by their sources)."""
import argparse, base64, contextlib, fcntl, glob, hashlib, json, lzma, math, os, re, shlex, shutil, signal, socket, subprocess, sys, tempfile, time

GH = os.environ.get('FAR_GH', 'gh')
CI, WORKFLOW, REF = os.environ.get('FAR_REPO', 'DraChimeraVee/xspe-ci'), 'sweep.yml', os.environ.get('FAR_REF', 'main')
STATE = os.path.join(os.environ.get('XDG_STATE_HOME') or os.path.expanduser('~/.local/state'), 'far')
LIMIT, LOOK, PARTS, SHARE = 65000, 6, 10, 5  # SHARE: the machines that a run takes while others wait
BLOB = 20000000
WORK = 240  # seconds of commands that a machine gets before there is another one: it runs two at once, and an account has 20 machines for all its runs
WHO = ['-c', 'user.name=far', '-c', 'user.email=far@localhost', '-c', 'commit.gpgsign=false']


class Fail(Exception):
    """it could not run there: exit 125"""


def say(text):
    print('far: ' + text, file=sys.stderr, flush=True)


def run(*args, data=None, env=None, timeout=120, cwd=None, check=True):
    r = subprocess.run(args, input=data, capture_output=True, env={**os.environ, **(env or {})}, timeout=timeout, cwd=cwd)
    if check and r.returncode:
        raise Fail('%s: exit %d: %s' % (shlex.join(args[:4]), r.returncode, (r.stderr or r.stdout).decode(errors='replace').strip()[-400:]))
    return r


@contextlib.contextmanager
def state(name):
    """the json file NAME of STATE, alone: what the caller changes in it is written back"""
    os.makedirs(STATE, exist_ok=True)
    path = os.path.join(STATE, name)
    with open(path + '.lock', 'w') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        d = {}
        with contextlib.suppress(OSError, ValueError):
            d = json.load(open(path))
        before = json.dumps(d)
        yield d
        if json.dumps(d) != before:
            with open(path + '.new', 'w') as f:
                json.dump(d, f)
            os.replace(path + '.new', path)


# ---------------------------------------------------------------- the tree and the commands

class Tree:
    def __init__(self, folder, at=''):
        r = run('git', '-C', folder, 'rev-parse', '--show-toplevel', check=False)
        self.root = r.stdout.decode().strip()
        if r.returncode or not os.path.isfile(self.root + '/tools/ci/check-machines.py'):
            raise Fail('%s is not in a git tree of xspe' % folder)
        self.name = os.path.basename(self.root)
        found = [l.split()[0] for l in self.git('remote', '-v').split('\n') if re.search(r'[/:]scarletnx/xspe(\.git)?/? \(fetch\)$', l)]
        if not found:
            raise Fail('%s has no remote that is scarletnx/xspe' % self.root)
        self.remote = 'origin' if 'origin' in found else found[0]
        self.main = self.git('rev-parse', self.remote + '/main')
        if at and run('git', '-C', self.root, 'cat-file', '-e', at + '^{commit}', check=False).returncode:
            self.git('fetch', '-q', self.remote, at, env={'GIT_TERMINAL_PROMPT': '0'}, timeout=300)
        self.head = self.git('rev-parse', '--verify', (at or 'HEAD') + '^{commit}')
        self.edits, self.bases = '' if at else self.commit_edits(), []
        self.top = self.edits or self.head

    def git(self, *args, **kw):
        return run('git', '-C', self.root, *args, **kw).stdout.decode(errors='replace').strip()

    def commit_edits(self):
        """the working tree as a commit on HEAD, '' when it is HEAD's. The same edits give the same commit"""
        for f in self.git('ls-files', '-o', '--exclude-standard', '-z').split('\0'):
            p = os.path.join(self.root, f)
            if f and os.path.isfile(p) and (os.path.getsize(p) > 400000 or b'\0' in open(p, 'rb').read(8192)):
                raise Fail('%s is untracked and binary or over 400 KB: it stays here. Move it out of the tree' % f)
        with tempfile.TemporaryDirectory(prefix='far-') as tmp:
            index = {'GIT_INDEX_FILE': tmp + '/index'}
            shutil.copy(self.git('rev-parse', '--path-format=absolute', '--git-path', 'index'), tmp + '/index')
            self.git('add', '-A', '--', '.', env=index)
            tree = self.git('write-tree', env=index)
        if tree == self.git('rev-parse', 'HEAD^{tree}'):
            return ''
        when = {k: '2026-01-01T00:00:00Z' for k in ('GIT_AUTHOR_DATE', 'GIT_COMMITTER_DATE')}
        return self.git(*WHO, 'commit-tree', tree, '-p', self.head, '-m', 'far: edits', env=when)

    def ctil_key(self):
        """xspe-ci's ctil-key.sh for this tree: what its ctil is made from"""
        named = sorted(set(self.git('grep', '-hoE', r'src/[A-Za-z0-9_/.-]+\.(lisp|c|h)', self.top, '--', 'tools/ctil/CMakeLists.txt',
                                    'tools/ctil/host.cmake', 'cmake/*.cmake', 'cmake/*.lisp').split()))
        out = run('git', '-C', self.root, 'ls-tree', '-r', self.top, '--', 'tools/btil', 'tools/ctil', 'cmake', 'CMakeLists.txt', 'cpmfile.json', *named)
        return hashlib.sha256(out.stdout).hexdigest()[:32]

    def command(self, words):
        """WORDS as they are where they run: no path of this machine, a --base as its commit"""
        out, base = [], False
        for w in words:
            opt, eq, val = w.partition('=') if w.startswith('--') else ('', '', w)
            if base or opt == '--base' and eq:
                sha = self.git('rev-parse', '--verify', '-q', val + '^{commit}', check=False)
                if not sha:
                    raise Fail('--base %s is no commit here' % val)
                self.bases.append(sha)
                val = sha
            elif os.path.basename(val) == 'ctil' and '/' in val:
                val = '@CTIL@'
            elif val == self.root or val.startswith(self.root + '/'):
                val = '@ROOT@' + val[len(self.root):]
            elif val.startswith('/') and val != '/dev/null':
                raise Fail('%s is a path of this machine, not of the tree' % val)
            out.append(opt + eq + val)
            base = w == '--base'
        c = out[1:] if out and out[0] in ('python3', 'python') else out
        if c:
            c[0] = 'ctil' if c[0] == '@CTIL@' else c[0].removeprefix('@ROOT@/')
            out[-len(c):] = c
        if not c or not (c[0] == 'ctil' or re.fullmatch(r'(\./)?tools/ci/[\w.-]+\.(py|sh)', c[0]) and os.path.isfile(os.path.join(self.root, c[0]))):
            raise Fail('not a script of tools/ci nor ctil: %s' % shlex.join(words))
        return out


def name_of(command):
    """COMMAND without what does not change how long it takes"""
    return re.sub(r' --(base|ctil)[ =]\S+|^python3 |\./', '', shlex.join(command))


def seconds_of(command):
    with state('times.json') as d:
        return d.get(name_of(command))


def remember(command, seconds):
    with state('times.json') as d:
        d[name_of(command)] = round(seconds)


# ---------------------------------------------------------------- GitHub

def gh(*args, data=None, timeout=90, tries=3):
    for k in range(tries):
        r = run(GH, *args, data=data, timeout=timeout, check=False)
        if r.returncode == 0:
            return r.stdout.decode(errors='replace')
        words = (r.stderr or r.stdout).decode(errors='replace').strip()
        if 'rate limit' in words.lower():
            break
        time.sleep(3 * (k + 1))
    raise Fail('gh %s: %s' % (' '.join(args[:2]), words[-300:]))


def ci_runs(age=LOOK):
    """{run: [status, conclusion, workflow]} of CI's newest runs, no older than AGE seconds"""
    with state('runs-%s.json' % CI.replace('/', '-')) as d:
        if time.time() - d.get('at', 0) >= age:
            r = run(GH, 'api', '-i', *(['-H', 'If-None-Match: ' + d['etag']] if d.get('etag') else []),
                    'repos/%s/actions/runs?per_page=100' % CI, check=False)
            head, _, body = r.stdout.decode(errors='replace').replace('\r', '').partition('\n\n')
            if ' 200' in head.split('\n')[0]:
                d['etag'] = next((l.split(':', 1)[1].strip() for l in head.split('\n') if l.lower().startswith('etag:')), '')
                d['runs'] = {str(x['id']): [x['status'], x['conclusion'] or '', x['name']] for x in json.loads(body)['workflow_runs']}
                d['at'] = time.time()
            elif ' 304' in head.split('\n')[0]:
                d['at'] = time.time()
            elif time.time() - d.get('at', 0) > 180:
                raise Fail('GitHub does not say how its runs are: %s' % (r.stderr.decode(errors='replace').strip()[-200:] or head.split('\n')[0]))
        return dict(d.get('runs', {}))


def gh_queue():
    runs = [r[0] for r in ci_runs(20).values()]
    return sum(s == 'in_progress' for s in runs), sum(s not in ('in_progress', 'completed') for s in runs)


def most_parts():
    return SHARE if gh_queue()[1] else PARTS


def gh_payload(tree, commands):
    mine = [tree.top] + [b for b in dict.fromkeys(tree.bases)]
    lines = tree.git('rev-list', '--boundary', *mine, '--not', '--remotes=' + tree.remote).split()
    local, edge = [l for l in lines if l[0] != '-'], [l[1:] for l in lines if l[0] == '-']
    sha = next((c for c in tree.git('rev-list', '--first-parent', '-n', '2000', tree.top).split() if c not in set(local)), '')
    if not sha:
        raise Fail('no commit of this branch is in scarletnx/xspe')
    if tree.git('rev-list', '-n', '1', tree.main, '--not', '--remotes=' + tree.remote):
        raise Fail('%s/main %s is not public' % (tree.remote, tree.main[:9]))
    bundle = ''
    if local:
        own = [os.path.expanduser('~') + '/', socket.gethostname()]
        text = '\n'.join(l for l in tree.git('log', '-p', '--no-color', '--format=+%B', *local, '--no-walk').split('\n') if l.startswith('+'))
        found = [w for w in own if w.lower() in text.lower()]
        if found:
            raise Fail('a local commit or edit has a line with the home folder or the name of this machine (%s), and GitHub is public: nothing sent' % ', '.join(found))
        with tempfile.TemporaryDirectory(prefix='far-') as tmp:
            run('git', 'init', '-q', '--bare', tmp)
            with open(tmp + '/objects/info/alternates', 'w') as f:
                f.write(tree.git('rev-parse', '--path-format=absolute', '--git-path', 'objects') + '\n')
            refs = {'edits': tree.edits} if tree.edits else {'head': tree.head}
            refs.update(('base%d' % i, b) for i, b in enumerate(tree.bases))
            refs = {'refs/far/' + k: v for k, v in refs.items() if v in local}
            for k, v in refs.items():
                run('git', '-C', tmp, 'update-ref', k, v)
            run('git', '-C', tmp, 'bundle', 'create', '-q', tmp + '/b', *refs, *['^' + e for e in edge])
            bundle = base64.b64encode(open(tmp + '/b', 'rb').read()).decode()
    cost = [seconds_of(c) or 60 for c in commands]
    n = min(most_parts(), len(commands) if commands[0][0] == 'golden' else math.ceil(sum(cost) / WORK))
    parts, load = [[] for _ in range(n)], [0] * n
    for i in sorted(range(len(commands)), key=lambda i: -cost[i]):
        k = load.index(min(load))
        parts[k].append(i)
        load[k] += cost[i]
    job = json.dumps({'commands': commands, 'parts': parts, 'ctil': not os.path.isfile(kept_ctil(tree))}, separators=(',', ':'))
    payload = {'sha': sha, 'base': tree.main, 'bundle': bundle, 'parts': json.dumps(list(range(n))), 'ctil': 'kept',
               'list': base64.b64encode(lzma.compress(job.encode())).decode(), 'tag': '%s, %d command%s' % (
                   tree.name.replace('xspe-', ''), len(commands), 's' * (len(commands) > 1))}
    size = sum(map(len, payload.values()))
    if size > LIMIT and len(bundle) < BLOB:  # a loose file in the repository's store, on no branch
        blob = gh('api', 'repos/%s/git/blobs' % CI, '--input', '-', data=json.dumps({'content': bundle, 'encoding': 'base64'}).encode())
        payload['bundle'] = 'blob:' + json.loads(blob)['sha']
    if sum(map(len, payload.values())) > LIMIT:
        raise Fail('%d letters packed, %d of them the local commits and edits; a workflow takes %d, and %d as a file. What is in scarletnx/xspe needs no '
                   'packing: push the branch there and call again, or name the pushed commit with --at COMMIT (no edits)' % (size, len(bundle), LIMIT, BLOB))
    if n > 1:
        kept = json.loads(gh('api', 'repos/%s/actions/caches?key=ctil2-%s' % (CI, tree.ctil_key())))
        payload['ctil'] = 'kept' if kept['total_count'] else 'build'
    return payload


def on_gh(tree, commands, why):
    began, payload = time.time(), gh_payload(tree, commands)
    said = gh('workflow', 'run', WORKFLOW, '--repo', CI, '--ref', REF, '--json', data=json.dumps(payload).encode(), tries=1)
    m = re.search(r'https://github\.com/\S+/actions/runs/(\d+)', said)
    if not m:
        raise Fail('gh started a run and did not say which: %s' % said.strip()[-200:])
    parts = len(json.loads(payload['parts']))
    say('on GitHub%s, %d machine%s, at %s%s%s: %s' % (why, parts, 's' * (parts > 1), tree.head[:9], ' with edits' if tree.edits else '', '' if payload['ctil'] == 'kept' else
                                                  ', its ctil is built first', m[0]))
    try:
        time.sleep(15)
        asked = time.time()
        while True:
            s = ci_runs().get(m[1])
            if s is None and time.time() - asked > 45:  # not among the newest: asked for alone, which counts
                asked = time.time()
                s = json.loads(gh('api', 'repos/%s/actions/runs/%s' % (CI, m[1]), '--jq', '[.status,.conclusion//"",.name]'))
            if s and s[0] == 'completed':
                break
            time.sleep(LOOK)
    except BaseException:
        run(GH, 'run', 'cancel', m[1], '--repo', CI, check=False)
        say('stopped, and the run there cancelled')
        raise
    results = {}
    with tempfile.TemporaryDirectory(prefix='far-') as tmp:
        with contextlib.suppress(Fail):
            gh('run', 'download', m[1], '--repo', CI, '-D', tmp, timeout=300)
        for f in glob.glob(tmp + '/part-*/*.json'):
            r = json.load(open(f))
            r['out'], r['err'] = (open(f[:-4] + k, 'rb').read() for k in ('out', 'err'))
            results[int(os.path.basename(f)[:-5])] = r
        if os.path.isfile(tmp + '/part-0/ctil') and not os.path.isfile(kept_ctil(tree)):
            place = kept_ctil(tree)
            os.makedirs(os.path.dirname(place), exist_ok=True)
            shutil.copy(tmp + '/part-0/ctil', place + '.%d' % os.getpid())
            os.chmod(place + '.%d' % os.getpid(), 0o755)
            os.replace(place + '.%d' % os.getpid(), place)
    if len(results) < len(commands):
        log = run(GH, 'run', 'view', m[1], '--repo', CI, '--log-failed', check=False).stdout.decode(errors='replace').strip().split('\n')[-12:]
        raise Fail('%d of %d commands have no result, the run ended as %s: %s\n%s' % (len(commands) - len(results), len(commands), s[1], m[0], '\n'.join(log)))
    say('%.0f s from the call to the answer' % (time.time() - began))
    return [results[i] for i in range(len(commands))]


def kept_ctil(tree):
    """where this machine keeps GitHub's ctil of TREE's sources"""
    tree.key = getattr(tree, 'key', '') or tree.ctil_key()
    return os.path.join(STATE, 'ctil', tree.key, 'ctil')


def fetch_ctil(tree):
    if not os.path.isfile(kept_ctil(tree)):
        say('no ctil of these sources is here yet: GitHub gives it')
        on_gh(tree, [['tools/ci/check-machines.py', '--help']], ' for its ctil')
    if not os.path.isfile(kept_ctil(tree)):
        raise Fail('GitHub gave no ctil for %s' % tree.key)
    return kept_ctil(tree)


# ---------------------------------------------------------------- the call

def main(argv, others=None):
    """OTHERS: more places than GitHub, for a caller of this file: its hosts, choose(tree, commands) and run(host, tree, commands, why, state)"""
    global CI
    words = argv[argv.index('--') + 1:] if '--' in argv else []
    ap = argparse.ArgumentParser(prog='far', description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('-C', dest='folder', default='.')
    ap.add_argument('--at', default='')
    ap.add_argument('--list', dest='file')
    ap.add_argument('--tests')
    ap.add_argument('--machine', default='ps3')
    ap.add_argument('--parts', type=int, default=4)
    ap.add_argument('--repo', default=CI)
    if others:
        ap.add_argument('--host', default='auto', choices=['auto', 'gh', *others.hosts])
    a = ap.parse_args(argv[:argv.index('--')] if '--' in argv else argv)
    if bool(words) + bool(a.file) + bool(a.tests) != 1:
        raise Fail('one of these: -- COMMAND..., --list FILE, --tests REGEX')
    if not 1 <= a.parts <= PARTS:
        raise Fail('--parts %d: 1 to %d' % (a.parts, PARTS))
    CI = a.repo
    for s in (signal.SIGTERM, signal.SIGHUP):
        signal.signal(s, lambda *_: sys.exit(143))
    tree = Tree(a.folder, a.at)
    if a.tests:
        if a.parts > most_parts():
            say('--parts %d: %d, others wait' % (a.parts, SHARE))
            a.parts = SHARE
        commands = tree.given = [['golden', '-R', a.tests, '--machine', a.machine, '--part', '%d/%d' % (k, a.parts)] for k in range(a.parts)]
    else:
        tree.given = [c for c in ([shlex.split(l, comments=True) for l in open(a.file)] if a.file else [words]) if c]
        commands = [tree.command(c) for c in tree.given]
    if not commands:
        raise Fail('%s has no command' % a.file)
    host, why, state = 'gh', '', None
    if others and not a.tests:
        host, why, state = others.choose(tree, commands) if a.host == 'auto' else (a.host, '', None)
    results = on_gh(tree, commands, why) if host == 'gh' else others.run(host, tree, commands, why, state)
    for c, r in zip(commands, results):
        if len(commands) > 1:
            print('$ ' + shlex.join(c), flush=True)
        sys.stdout.buffer.write(r['out'])
        sys.stdout.flush()
        sys.stderr.buffer.write(r['err'])
        sys.stderr.flush()
        if r['exit'] == 0 and not a.tests:
            remember(c, r['seconds'])
    if len(commands) > 1:
        print('\n exit  seconds  command')
        for c, r in zip(commands, results):
            print('%5d %8.1f  %s' % (r['exit'], r['seconds'], shlex.join(c)))
    return max(r['exit'] for r in results)


def call(argv, others=None):
    try:
        return main(argv, others)
    except (Fail, subprocess.TimeoutExpired) as e:
        say(str(e))
        return 125
    except KeyboardInterrupt:
        return 130


if __name__ == '__main__':
    sys.exit(call(sys.argv[1:]))
