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
this machine's name or its home folder.

The line. What would only be queued there waits here (QUEUE, MACHINES), and the first in line sends. What waits from the same tree in the same state goes in the
same run, and each caller takes its own answers. A run is cancelled when the last caller that waits for it is stopped. All callers share their looks at GitHub,
one a LOOK seconds, which cost its count of requests nothing while nothing changed (ETag).
State: ~/.local/state/far (line-*.json and line/: who waits, or has a run there; get/: GitHub's last answers; ran.tsv: what ran, where, how long it waited;
times.json: the seconds that a command took; ctil/KEY: the ctils that came back, by their sources). Its test is test-far.py."""
import argparse, base64, concurrent.futures, contextlib, fcntl, glob, hashlib, json, lzma, math, os, re, shlex, shutil, signal, socket, subprocess, sys, tempfile, time

GH = os.environ.get('FAR_GH', 'gh')
CI, WORKFLOW, REF = os.environ.get('FAR_REPO', 'DraChimeraVee/xspe-ci'), 'sweep.yml', os.environ.get('FAR_REF', 'main')
STATE = os.path.join(os.environ.get('XDG_STATE_HOME') or os.path.expanduser('~/.local/state'), 'far')
LIMIT, LOOK, PARTS, SHARE = 65000, 20, 10, 5  # SHARE: the machines that a run takes while others wait
PATIENCE = 60  # the seconds that the first in line waits for as many machines as it wants; then it takes what is free
QUEUE, MACHINES = 6, 14  # a run is sent while no more than QUEUE runs are queued there and the sweeps have fewer than MACHINES of the account's 20
AHEAD = 300  # seconds: one or two commands go before a list that has waited here for less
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
    path = os.path.join(STATE, name)
    os.makedirs(os.path.dirname(path), exist_ok=True)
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
        strip_c = lambda s: '\n'.join(l.split('#', 1)[0] for l in s.splitlines())
        cm = sorted(set(re.findall(r'cmake/[A-Za-z0-9_/.-]+\.(?:cmake|lisp|c)', strip_c(self.git(
            'grep', '-hE', r'cmake/[A-Za-z0-9_/.-]+\.(cmake|lisp|c)', self.top, '--',
            'tools/ctil/CMakeLists.txt', 'tools/ctil/host.cmake', check=False)))))
        grv = [f for f in cm if f.endswith('.lisp')]
        named = sorted(set(re.findall(r'src/[A-Za-z0-9_/.-]+\.(?:lisp|c|h)', self.git(
            'grep', '-hoE', r'src/[A-Za-z0-9_/.-]+\.(lisp|c|h)', self.top, '--',
            'tools/ctil/CMakeLists.txt', 'tools/ctil/host.cmake', *grv, check=False))))
        res = set('tools/ctil/' + x for x in re.findall(r'resolute/[A-Za-z0-9_/.-]+\.(?:h|c|inc)', strip_c(self.git(
            'grep', '-hE', r'resolute/[A-Za-z0-9_/.-]+\.(h|c|inc)', self.top, '--',
            'tools/ctil/CMakeLists.txt', check=False))))
        for h in set(re.findall(r'#include\s+"([A-Za-z0-9_.-]+)"', self.git(
                'grep', '-hoE', r'#include[[:space:]]+"[A-Za-z0-9_.-]+"', self.top, '--',
                'tools/btil/src', 'tools/ctil/c', 'tools/ctil/resolute/common/ctilrt.h', check=False))):
            res.add('tools/ctil/resolute/common/' + h)
            res.add('tools/ctil/resolute/vulkan/' + h)
        out = run('git', '-C', self.root, 'ls-tree', '-r', self.top, '--',
                  'tools/btil',
                  'tools/ctil/CMakeLists.txt', 'tools/ctil/host.cmake', 'tools/ctil/c', 'tools/ctil/host', 'tools/ctil/lisp', 'tools/ctil/src',
                  'CMakeLists.txt',
                  'cmake/buildmodel.cmake', 'cmake/compilercheck.cmake', 'cmake/costauto.cmake', 'cmake/ctilcache.cmake',
                  'cmake/hostcpu.c', 'cmake/hostcpu.cmake', 'cmake/hostisa.cmake', 'cmake/xccid.cmake',
                  *cm, *sorted(res), *named)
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


def ask(path, keep, age):
    """KEEP of GitHub's answer for PATH under the repository, no older than AGE seconds"""
    with state('get/%s.json' % re.sub(r'\W+', '-', CI + '-' + path)) as d:
        if time.time() - d.get('at', 0) >= age:
            r = run(GH, 'api', '-i', *(['-H', 'If-None-Match: ' + d['etag']] if d.get('etag') else []), 'repos/%s/%s' % (CI, path), check=False)
            head, _, body = r.stdout.decode(errors='replace').replace('\r', '').partition('\n\n')
            if ' 200' in head.split('\n')[0]:
                d['etag'] = next((l.split(':', 1)[1].strip() for l in head.split('\n') if l.lower().startswith('etag:')), '')
                d['is'], d['at'] = keep(json.loads(body)), time.time()
            elif ' 304' in head.split('\n')[0]:
                d['at'] = time.time()
            elif time.time() - d.get('at', 0) > 180:
                raise Fail('GitHub does not say %s: %s' % (path, r.stderr.decode(errors='replace').strip()[-200:] or head.split('\n')[0]))
        return d.get('is', {})


def ci_runs(age=None):
    """{run: [status, conclusion, workflow file]} of the newest runs"""
    return ask('actions/runs?per_page=100', lambda b: {str(x['id']): [x['status'], x['conclusion'] or '', x['path']] for x in b['workflow_runs']}, LOOK if age is None else age)


def ci_jobs(number, age=None):
    """{job: [status, conclusion, number]} of a run; the job of part K is 'part (K)'"""
    return ask('actions/runs/%s/jobs?per_page=100' % number, lambda b: {x['name']: [x['status'], x['conclusion'] or '', x['id']] for x in b['jobs']}, 2.25 * LOOK if age is None else age)


def gh_queue(age=20):
    runs = [r[0] for r in ci_runs(age).values()]
    return sum(s == 'in_progress' for s in runs), sum(s not in ('in_progress', 'completed') for s in runs)


def machines_for(commands):
    """how many machines COMMANDS would keep busy"""
    if commands[0][0] == 'golden':
        return len(commands)
    return min(PARTS, math.ceil(sum(seconds_of(c) or 60 for c in commands) / WORK))


def gh_payload(tree, commands, bases, n):
    mine = [tree.top] + bases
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
            refs.update(('base%d' % i, b) for i, b in enumerate(bases))
            refs = {'refs/far/' + k: v for k, v in refs.items() if v in local}
            for k, v in refs.items():
                run('git', '-C', tmp, 'update-ref', k, v)
            run('git', '-C', tmp, 'bundle', 'create', '-q', tmp + '/b', *refs, *['^' + e for e in edge])
            bundle = base64.b64encode(open(tmp + '/b', 'rb').read()).decode()
    cost = [seconds_of(c) or 60 for c in commands]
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
    return payload, parts


def line():
    """who waits here or has a run there: {'waits': {ID: request}, 'sent': {run: [time, machines]}}. ID sorts by the time; a request is its caller's as long as
    the file line/ID is locked. In it: tree, commands, bases, small; by: the ID that sends it now; then run, url, at (its first command's place), parts, or error"""
    return state('line-%s.json' % CI.replace('/', '-'))


def alive(name):
    try:
        with open(os.path.join(STATE, 'line', name)) as f:
            fcntl.flock(f, fcntl.LOCK_SH | fcntl.LOCK_NB)
    except BlockingIOError:
        return True
    except OSError:
        pass
    return False


def tidy(d):
    waits = d.setdefault('waits', {})
    for k in [k for k in waits if not alive(k)]:
        del waits[k]
        with contextlib.suppress(OSError):
            os.unlink(os.path.join(STATE, 'line', k))
    for r in waits.values():
        if r.get('by') and r['by'] not in waits:
            del r['by']
    d['sent'] = {k: v for k, v in d.get('sent', {}).items() if time.time() - v[0] < 7200}
    return waits


def waiting():
    """how many wait here"""
    with line() as d:
        return sum(not r.get('run') for r in tidy(d).values())


def room(sent):
    """(machines that a run may have now, why not more)"""
    runs = ci_runs()
    new = {k: v[1] for k, v in sent.items() if k not in runs and time.time() - v[0] < 90}  # GitHub does not list them yet
    queued = sum(r[0] not in ('in_progress', 'completed') for r in runs.values()) + len(new)
    if queued > QUEUE:
        return 0, '%d runs are queued there' % queued

    def busy(k):
        parts = sent.get(k, [0, 1])[1]
        if k in sent and (parts == 1 or time.time() - sent[k][0] < 4.5 * LOOK):
            return parts
        jobs = ci_jobs(k)  # the parts are listed when the ctil before them is built
        return sum(j[0] != 'completed' for j in jobs.values()) if any(j.startswith('part') for j in jobs) else parts
    with concurrent.futures.ThreadPoolExecutor(8) as pool:
        used = sum(new.values()) + sum(pool.map(busy, [k for k, r in runs.items() if r[0] != 'completed' and r[2].endswith('/' + WORKFLOW)]))
    return MACHINES - used, 'sweeps have %d of the %d machines that they may have' % (used, MACHINES)


def first(waits, me):
    """ME is the next to send: nobody is before it, and nobody sends now, whose run is not counted yet"""
    return not any(r.get('by') or k < me and not r.get('run') and not r.get('error') for k, r in waits.items())


def send(tree, me, free, sent):
    """the first in line: sends its commands, and those of the others of this tree, on at most FREE machines. False when somebody else sent since SENT"""
    with line() as d:
        waits = tidy(d)
        if waits[me].get('run') or not first(waits, me) or d['sent'].keys() != sent.keys():
            return False
        ours = [me] + [k for k in sorted(waits) if k != me and waits[k]['tree'] == waits[me]['tree'] and not waits[k].get('run') and not waits[k].get('error')]
        alone = [k for k in ours if waits[k]['long']]
        ours = [me] if me in alone else [k for k in ours if k not in alone]
        for k in ours:
            waits[k]['by'] = me
        requests = [dict(waits[k]) for k in ours]
    answer = {}
    try:
        commands = [c for r in requests for c in r['commands']]
        payload, parts = gh_payload(tree, commands, list(dict.fromkeys(b for r in requests for b in r['bases'])), min(free, machines_for(commands)))
        said = gh('workflow', 'run', WORKFLOW, '--repo', CI, '--ref', REF, '--json', data=json.dumps(payload).encode(), tries=1)
        m = re.search(r'https://github\.com/\S+/actions/runs/(\d+)', said)
        if not m:
            raise Fail('gh started a run and did not say which: %s' % said.strip()[-200:])
        answer = {'run': m[1], 'url': m[0], 'parts': parts, 'built': payload['ctil'] == 'build', 'with': len(ours) - 1}
    except (Fail, subprocess.TimeoutExpired) as e:
        answer = {'error': str(e)}
    finally:
        with line() as d:
            waits, at = tidy(d), 0
            for k, r in zip(ours, requests):
                if k in waits:
                    waits[k].update({**answer, 'at': at} if answer else {})
                    waits[k].pop('by', None)
                at += len(r['commands'])
            if 'run' in answer:
                d['sent'][answer['run']] = [time.time(), len(answer['parts'])]
        for f in glob.glob(os.path.join(STATE, 'get', '*')):
            with contextlib.suppress(OSError):
                if time.time() - os.path.getmtime(f) > 86400:
                    os.unlink(f)
    return True


def on_gh(tree, commands, why='', elsewhere=None, ctil=False):
    """COMMANDS' results, or (host, why, state) from ELSEWHERE(seconds waited): another place with room for them, asked for while they wait here"""
    began, small = time.time(), len(commands) <= 2
    me = '%020d-%d' % (time.time_ns() - AHEAD * 10**9 * small, os.getpid())
    os.makedirs(os.path.join(STATE, 'line'), exist_ok=True)
    held = open(os.path.join(STATE, 'line', me), 'w')
    fcntl.flock(held, fcntl.LOCK_EX)
    # what may take long does not make others wait for it, and golden tests have a build folder to themselves
    long = commands[0][0] == 'golden' or max(seconds_of(c) or 0 for c in commands) > WORK
    mine = {'tree': [tree.root, tree.top, tree.main, REF], 'commands': commands, 'bases': tree.bases, 'long': long}
    try:
        with line() as d:
            tidy(d)[me] = mine
        told, asked, ahead = '', time.time() - 15, 0
        while True:
            with line() as d:
                waits, sent = tidy(d), d['sent']
            mine = waits[me]
            if mine.get('run') or mine.get('error'):
                break
            before = [k for k in waits if k < me and not waits[k].get('run') and not waits[k].get('error')]
            free, reason = 0, 'it is not first in line'
            if first(waits, me):
                free, reason = room(sent)
                wants, ahead = machines_for(commands), ahead or time.time()
                if free >= min(wants, 3) or free > 0 and time.time() - ahead > PATIENCE:
                    if commands[0][0] == 'golden' and free < wants:  # one part for each machine
                        commands[:] = [[*c[:-1], '%d/%d' % (k, free)] for k, c in enumerate(commands[:free])]
                        with line() as d:
                            tidy(d)[me]['commands'] = commands
                    others = any(k != me and not r.get('run') and r['tree'] != mine['tree'] for k, r in waits.items())
                    if send(tree, me, min(free, PARTS if commands[0][0] == 'golden' else SHARE if others or gh_queue()[1] else PARTS), sent):
                        continue
            if elsewhere and len(before) < 3 and not mine.get('by') and time.time() - asked >= 20:
                asked, other = time.time(), elsewhere(time.time() - began)
                if other:
                    with line() as d:
                        if not d['waits'].get(me, {}).get('by') and not d['waits'].get(me, {}).get('run'):
                            d['waits'].pop(me, None)
                            return other
            if not told:
                told = 'waits here for GitHub, %d before it: %s' % (len(before), reason if not before else room(sent)[1])
                say(told)
            time.sleep(1 if free > 0 or any(r.get('by') for r in waits.values()) else LOOK)
        if mine.get('error'):
            raise Fail(mine['error'])
        number, at = mine['run'], mine['at']
        waited, need = time.time() - began, sorted({k for k, p in enumerate(mine['parts']) if set(p) & set(range(at, at + len(commands)))} | ({0} if ctil else set()))
        parts = len(mine['parts'])
        say('on GitHub%s, %d machine%s%s%s, at %s%s%s: %s' % (
            why, parts, 's' * (parts > 1), ', one run with %d other call%s of this tree' % (mine['with'], 's' * (mine['with'] > 1)) if mine['with'] else '',
            ', after %.0f s here' % waited if waited > 30 else '', tree.head[:9], ' with edits' if tree.edits else '', ', its ctil is built first' if mine['built'] else '', mine['url']))
        results = answers(tree, commands, mine, need)
        ran('gh', tree, commands, waited, time.time() - began)
        say('%.0f s from the call to the answer' % (time.time() - began))
        return results
    finally:
        last = False
        with line() as d:
            gone = tidy(d).pop(me, {})
            if gone.get('run') and sys.exc_info()[0] and not issubclass(sys.exc_info()[0], Fail):
                last = all(r.get('run') != gone['run'] for r in d['waits'].values())
        held.close()
        with contextlib.suppress(OSError):
            os.unlink(os.path.join(STATE, 'line', me))
        if last:
            run(GH, 'run', 'cancel', gone['run'], '--repo', CI, check=False)
            say('stopped, and the run there cancelled')


def why_red(job):
    """the lines of a job's log that say why it failed"""
    log = run(GH, 'api', '--allow-escape-sequences', 'repos/%s/actions/jobs/%s/logs' % (CI, job), check=False)
    if log.returncode:
        log = run(GH, 'api', 'repos/%s/actions/jobs/%s/logs' % (CI, job), check=False)
    lines = [re.sub(r'^\S+Z ', '', l) for l in log.stdout.decode(errors='replace').split('\n')]
    at = next((k for k, l in enumerate(lines) if l.startswith('##[error]')), len(lines))
    return '\n'.join(l for l in lines[max(0, at - 6):at + 1] if not l.startswith(('##[group]', '##[endgroup]')))


def answers(tree, commands, mine, need):
    """waits until the parts NEED of the run are done, and gives COMMANDS' results"""
    number, asked, poll_idx = mine['run'], time.time(), 0
    time.sleep(min(30, 1.5 * LOOK))
    while True:
        poll_idx += 1
        s = ci_runs().get(number)
        if s is None and time.time() - asked > 45:  # not among the newest: asked for alone
            asked = time.time()
            s = json.loads(gh('api', 'repos/%s/actions/runs/%s' % (CI, number), '--jq', '[.status,.conclusion//"",.path]'))
        done = bool(s) and s[0] == 'completed'
        if done and s[1] == 'success':
            break
        if s and s[0] and (done or len(mine['parts']) > 1 or mine['built']):  # a run says 'queued' while some of its jobs are done
            jobs = ci_jobs(number, 0 if done else None)
            ours = {k: jobs.get(k, ['', '', 0]) for k in ['ctil'] + ['part (%d)' % k for k in need]}
            red = next((k for k, j in ours.items() if j[1] == 'failure'), '')
            if red:  # a command that fails does not make its job red: this one could not do its work, and the rest of the run may still be in the queue
                raise Fail('%s could not do its work: %s\n%s' % (red, mine['url'], why_red(ours[red][2])))
            if done or all(j[0] == 'completed' for k, j in ours.items() if k != 'ctil'):
                break
        step = LOOK if poll_idx <= 3 else (1.5 * LOOK if poll_idx <= 7 else 2.25 * LOOK)
        time.sleep(step)
    results = {}
    with tempfile.TemporaryDirectory(prefix='far-') as tmp:
        for k in need:
            with contextlib.suppress(Fail):
                gh('run', 'download', number, '--repo', CI, '-n', 'part-%d' % k, '-D', '%s/part-%d' % (tmp, k), timeout=300)
        for f in glob.glob(tmp + '/part-*/*.json'):
            r = json.load(open(f))
            r['out'], r['err'] = (open(f[:-4] + k, 'rb').read() for k in ('out', 'err'))
            results[int(os.path.basename(f)[:-5]) - mine['at']] = r
        if os.path.isfile(tmp + '/part-0/ctil') and not os.path.isfile(kept_ctil(tree)):
            place = kept_ctil(tree)
            os.makedirs(os.path.dirname(place), exist_ok=True)
            shutil.copy(tmp + '/part-0/ctil', place + '.%d' % os.getpid())
            os.chmod(place + '.%d' % os.getpid(), 0o755)
            os.replace(place + '.%d' % os.getpid(), place)
    missing = [k for k in range(len(commands)) if k not in results]
    if missing:
        red = next((j[2] for j in ci_jobs(number, 0).values() if j[1] == 'failure'), 0)
        raise Fail('%d of %d commands have no result, the run is %s: %s\n%s' % (len(missing), len(commands), ' '.join(filter(None, s[:2])), mine['url'], why_red(red) if red else ''))
    return [results[k] for k in range(len(commands))]


def ran(host, tree, commands, waited, seconds):
    """one line of ran.tsv: when it ended, where, the tree, its commands, the seconds in line (-1: not known) and in all"""
    with open(os.path.join(STATE, 'ran.tsv'), 'a') as f:
        f.write('%s\t%s\t%s\t%d\t%.0f\t%.0f\n' % (time.strftime('%Y-%m-%dT%H:%M:%S'), host, tree.name, len(commands), waited, seconds))


def kept_ctil(tree):
    """where this machine keeps GitHub's ctil of TREE's sources"""
    tree.key = getattr(tree, 'key', '') or tree.ctil_key()
    return os.path.join(STATE, 'ctil', tree.key, 'ctil')


def fetch_ctil(tree):
    if not os.path.isfile(kept_ctil(tree)):
        say('no ctil of these sources is here yet: GitHub gives it')
        on_gh(tree, [['tools/ci/check-machines.py', '--help']], ' for its ctil', ctil=True)
    if not os.path.isfile(kept_ctil(tree)):
        raise Fail('GitHub gave no ctil for %s' % tree.key)
    return kept_ctil(tree)


# ---------------------------------------------------------------- the call

def main(argv, others=None):
    """OTHERS: more places than GitHub, for a caller of this file: its hosts, choose(tree, commands, host asked for, a list?), run(host, tree, commands, why, state) and
    room(tree, commands, waited): None or (host, why, state), a place that would start them now"""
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
        ap.add_argument('--only', default=os.environ.get('FAR_ONLY'), choices=['gh', *others.hosts])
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
        if a.parts > SHARE and gh_queue()[1]:
            say('--parts %d: %d, others wait' % (a.parts, SHARE))
            a.parts = SHARE
        commands = tree.given = [['golden', '-R', a.tests, '--machine', a.machine, '--part', '%d/%d' % (k, a.parts)] for k in range(a.parts)]
    else:
        tree.given = [c for c in ([shlex.split(l, comments=True) for l in open(a.file)] if a.file else [words]) if c]
        commands = [tree.command(c) for c in tree.given]
    if not commands:
        raise Fail('%s has no command' % a.file)
    host, why, state = 'gh', '', None
    if others and a.only not in (None, '', 'gh', *(() if a.tests else others.hosts)):
        raise Fail('--only (or FAR_ONLY) %s: %s' % (a.only, '--tests is for GitHub alone' if a.only in others.hosts else 'one of gh, ' + ', '.join(others.hosts)))
    if others and not a.tests:
        host, why, state = (a.only, '', None) if a.only else others.choose(tree, commands, a.host, bool(a.file))
    results = None
    if host == 'gh':
        results = on_gh(tree, commands, why, (lambda waited: others.room(tree, commands, waited)) if others and not a.only and a.host != 'gh' and not a.tests else None)
        if isinstance(results, tuple):
            host, why, state = results
    if host != 'gh':
        began = time.time()
        results = others.run(host, tree, commands, why, state)
        ran(host, tree, commands, min(r.get('waited', -1) for r in results), time.time() - began)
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
