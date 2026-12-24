#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""test-far.py: far.py's line against a GitHub made of files (this file is also that `gh`). No network, half a minute.

A run there takes its commands' seconds ("tools/ci/check-machines.py N": N seconds, its answer is its words), and MACHINES jobs run at once."""
import base64, collections, json, lzma, os, subprocess, sys, tempfile, time

HERE = os.path.dirname(os.path.abspath(__file__))


def takes(c):
    return 1.0 if '/' in c[-1] else float(c[-1])


def gh(words):
    import fcntl
    place = os.environ['FAKE']
    with open(place + '/lock', 'w') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        d = json.load(open(place + '/runs'))
        machines, now = d['machines'], time.time()
        # who runs: the jobs in their order, each when a machine is free
        free, queue = [0] * machines, [j for r in d['runs'] for j in r['jobs']]
        for j in queue:
            k = min(range(machines), key=lambda k: free[k])
            j['from'] = max(j['sent'], free[k])
            j['to'] = free[k] = j['from'] + j['takes']
        says = lambda j: 'queued' if now < j['from'] else 'in_progress' if now < j['to'] else 'completed'
        for r in d['runs']:
            s = {says(j) for j in r['jobs']}
            r['status'] = 'completed' if s == {'completed'} else 'queued' if s == {'queued'} else 'in_progress'
        out = ''
        if words[:2] == ['workflow', 'run']:
            p = json.load(sys.stdin)
            job = json.loads(lzma.decompress(base64.b64decode(p['list'])))
            r = {'id': 100 + len(d['runs']), 'job': job, 'at': now, 'jobs': [{'name': 'part (%d)' % k, 'sent': now, 'takes': sum(takes(job['commands'][n]) for n in part),
                                                                        **({'red': 'failure'} if any('red' in job['commands'][n] for n in part) else {})}
                                                                         for k, part in enumerate(job['parts'])]}
            d['runs'].append(r)
            out = 'https://github.com/x/y/actions/runs/%d' % r['id']
        elif words[:2] == ['run', 'cancel']:
            d['cancelled'].append(words[2])
        elif words[:2] == ['run', 'download']:
            r = next(r for r in d['runs'] if str(r['id']) == words[2])
            k, to = int(words[words.index('-n') + 1][5:]), words[words.index('-D') + 1]
            os.makedirs(to)
            for n in r['job']['parts'][k] if says(r['jobs'][k]) == 'completed' and 'red' not in r['jobs'][k] else []:
                c = r['job']['commands'][n]
                open('%s/%d.out' % (to, n), 'w').write(' '.join(c) + '\n')
                open('%s/%d.err' % (to, n), 'w').close()
                json.dump({'exit': 0, 'seconds': takes(c)}, open('%s/%d.json' % (to, n), 'w'))
        elif words[0] == 'api' and 'jobs?' in words[-1]:
            r = next(r for r in d['runs'] if str(r['id']) == words[-1].split('/')[-2])
            out = 'HTTP/2 200 OK\n\n' + json.dumps({'jobs': [{'name': j['name'], 'status': says(j), 'conclusion': j.get('red', 'success') if says(j) == 'completed' else None, 'id': 7} for j in r['jobs']]})
        elif words[0] == 'api' and 'runs?' in words[-1]:
            out = 'HTTP/2 200 OK\n\n' + json.dumps({'workflow_runs': [{'id': r['id'], 'status': r['status'], 'conclusion': '', 'path': '.github/workflows/sweep.yml'} for r in d['runs']]})
            d['most queued'] = max(d['most queued'], sum(r['status'] == 'queued' for r in d['runs']))
            d['most used'] = max(d['most used'], sum(says(j) != 'completed' for r in d['runs'] for j in r['jobs']))
        elif words[0] == 'api' and words[-1].endswith('/logs'):
            out = '2026-01-01T00:00:00.1Z the state is broken\n2026-01-01T00:00:00.2Z ##[error]Process completed with exit code 1.\n'
        elif words[0] == 'api' and 'caches?' in words[-1]:
            out = '{"total_count": 1}'
        json.dump(d, open(place + '/runs', 'w'))
    print(out)


class World:
    def __init__(self, machines):
        self.tmp = tempfile.TemporaryDirectory()
        self.at = self.tmp.name
        json.dump({'machines': machines, 'runs': [], 'cancelled': [], 'most queued': 0, 'most used': 0}, open(self.at + '/runs', 'w'))
        open(self.at + '/gh', 'w').write('#!/bin/sh\nexec %s %s gh "$@"\n' % (sys.executable, os.path.abspath(__file__)))
        os.chmod(self.at + '/gh', 0o755)
        self.env = {**os.environ, 'FAKE': self.at, 'FAR_GH': self.at + '/gh', 'XDG_STATE_HOME': self.at + '/state', 'FAR_REPO': 'x/y'}

    def tree(self, name):
        t, git = '%s/%s' % (self.at, name), lambda *a: subprocess.run(['git', '-C', t, '-c', 'user.name=t', '-c', 'user.email=t@localhost', '-c', 'commit.gpgsign=false', *a], check=True, capture_output=True)
        os.makedirs(t + '/tools/ci')
        os.makedirs(t + '/tools/ctil')
        open(t + '/tools/ctil/CMakeLists.txt', 'w').write('src/core/types.lisp\n')
        open(t + '/tools/ci/check-machines.py', 'w').write('# %s\n' % name)
        git('init', '-q')
        git('remote', 'add', 'origin', 'https://github.com/scarletnx/xspe')
        git('add', '.')
        git('commit', '-qm', name)
        git('update-ref', 'refs/remotes/origin/main', 'HEAD')
        return t

    def call(self, tree, *words, **more):
        """far.py with quicker looks; the constants in MORE"""
        code = "import sys; sys.path.insert(0, %r); import far; far.LOOK = 0.3\nfor k, v in %r.items(): setattr(far, k, v)\nsys.exit(far.call(%r))" % (
            HERE, more, ['-C', tree, *words])
        return subprocess.Popen([sys.executable, '-B', '-c', code], env=self.env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)

    def runs(self):
        return json.load(open(self.at + '/runs'))


def command(n):
    return ['--', 'tools/ci/check-machines.py', str(n)]


def check(what, ok, more=''):
    print('%s %s%s' % ('ok  ' if ok else 'FAIL', what, '' if ok else ': %s' % (more,)), flush=True)
    failed.append(what) if not ok else None


def test_line():
    """with one machine for sweeps the second and later calls wait here; those of one tree go together, and each gets its own answer"""
    w = World(1)
    a, b = w.tree('a'), w.tree('b')
    first = w.call(a, *command(3), MACHINES=1)
    time.sleep(1.5)
    calls = [w.call(b, '--', 'tools/ci/check-machines.py', 'call%d' % k, '0.%d' % (k + 1), MACHINES=1) for k in range(4)]
    out = [c.communicate(timeout=60) for c in calls]
    first.communicate(timeout=60)
    d = w.runs()
    check('each call has its own answer', [(o[0].split() + ['', ''])[1] for o in out] == ['call%d' % k for k in range(4)] and all(c.returncode == 0 for c in calls), out)
    check('four calls of one tree that wait are one run', [len(r['job']['commands']) for r in d['runs']] == [1, 4], [len(r['job']['commands']) for r in d['runs']])
    check('who waits is told for what', all('waits here for GitHub' in o[1] and 'sweeps have 1 of the 1 machines' in o[1] for o in out), out)
    check('nothing is queued there, one machine is used', (d['most queued'], d['most used']) == (0, 1), d)


def test_queue():
    """what is queued there stops the sending"""
    w = World(1)
    calls = [w.call(w.tree('t%d' % k), *command(1), QUEUE=1, MACHINES=9) for k in range(6)]
    out = [c.communicate(timeout=60) for c in calls]
    d = w.runs()
    check('six trees, six runs, no more than QUEUE + 1 queued', len(d['runs']) == 6 and d['most queued'] <= 2 and all(c.returncode == 0 for c in calls), (d['most queued'], out))


def test_stopped():
    """the run of two callers goes on when one is stopped, and is cancelled with the second; a killed one in line is forgotten"""
    w = World(1)
    a, b = w.tree('a'), w.tree('b')
    first = w.call(a, *command(3), MACHINES=1)
    time.sleep(1.5)
    dead = w.call(a, *command(5), MACHINES=1)
    time.sleep(0.8)
    two = [w.call(b, *command(20), MACHINES=1) for _ in range(2)]
    time.sleep(0.8)
    dead.kill()
    dead.communicate()
    first.communicate(timeout=60)
    for _ in range(100):
        if len(w.runs()['runs']) == 2:
            break
        time.sleep(0.1)
    time.sleep(2)
    check('a killed caller is not sent', [len(r['job']['commands']) for r in w.runs()['runs']] == [1, 2], w.runs()['runs'])
    two[0].terminate()
    two[0].communicate(timeout=20)
    one = list(w.runs()['cancelled'])
    two[1].terminate()
    two[1].communicate(timeout=20)
    check('the last caller cancels the run, not the one before', (one, w.runs()['cancelled']) == ([], ['101']) and two[0].returncode == 143, (one, w.runs()['cancelled'], two[0].returncode))


def test_parts():
    """a list on several machines, and a call of the same tree in the same run: that one answers when its part is done"""
    w = World(3)
    a, b = w.tree('a'), w.tree('b')
    open(w.at + '/list', 'w').write(''.join('tools/ci/check-machines.py %d\n' % n for n in (6, 6, 1)))
    first = w.call(a, *command(2), MACHINES=3, WORK=1)
    time.sleep(1.2)
    slow = w.call(b, '--list', w.at + '/list', MACHINES=3, WORK=60)
    out = slow.communicate(timeout=60)
    first.communicate(timeout=60)
    sizes = [len(r['jobs']) for r in w.runs()['runs']]
    check('a list of three on three machines, answers in its order', sizes[1:] == [3] and [l.split()[-1] for l in out[0].split('\n') if l.startswith('tools/')] == ['6', '6', '1'], (sizes, out))


def test_patience():
    """who wants more machines than are free takes what there is after a while; golden tests are split anew for it"""
    w = World(3)
    long = w.call(w.tree('a'), *command(30), MACHINES=3)
    time.sleep(1.5)
    t = time.time()
    c = w.call(w.tree('b'), '--tests', 'x', '--parts', '4', MACHINES=3, PATIENCE=3)
    out = c.communicate(timeout=60)
    long.terminate()
    long.communicate(timeout=20)
    check('golden tests take the two machines that are free', c.returncode == 0 and [x[-1] for x in w.runs()['runs'][1]['job']['commands']] == ['0/2', '1/2'] and out[0].count('$ golden') == 2 and time.time() - t < 30, out)


def test_red():
    """a part that could not do its work is told with its text, while the rest of the run still goes"""
    w = World(3)
    open(w.at + '/list', 'w').write('tools/ci/check-machines.py red 1\ntools/ci/check-machines.py 90\n')
    t = time.time()
    c = w.call(w.tree('a'), '--list', w.at + '/list', WORK=60)
    out = c.communicate(timeout=60)
    check('a red part is told at once, with its text', c.returncode == 125 and 'the state is broken' in out[1] and time.time() - t < 40, (c.returncode, out, time.time() - t))


if __name__ == '__main__':
    if sys.argv[1:2] == ['gh']:
        sys.exit(gh(sys.argv[2:]))
    failed = []
    for name, test in list(globals().items()):
        if name.startswith('test_') and (not sys.argv[1:] or name in sys.argv[1:]):
            test()
    sys.exit(bool(failed))
