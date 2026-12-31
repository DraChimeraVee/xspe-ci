#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""test-plan-watch.py: plan-watch.py, plan-matrix.py's order, plan-reads.py jobs with a base, and plan-publish.sh called more than once."""
import importlib.util, io, json, os, shutil, subprocess, sys, tempfile, time, unittest, zipfile

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.realpath(__file__))


def load(name):
    spec = importlib.util.spec_from_file_location(name.replace('-', '_'), os.path.join(HERE, name + '.py'))
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


pw, pr = load('plan-watch'), load('plan-reads')
SHA = 'a' * 40


def kit(machine, cpu='x86-64-v3', mode=''):
    return {'machine': machine, 'mode': mode, 'cpu': cpu}


def job(name, part, conclusion='success'):
    return {'name': '%s / %s' % (name, part), 'status': 'completed' if conclusion else 'in_progress', 'conclusion': conclusion}


class Slots(unittest.TestCase):
    def test_what_is_free(self):
        main = ('plans.yml', 'plans: main (schedule)', 1)
        self.assertEqual(pw.slots('group', [])[0], 13)  # 20 - 7 for landings (machines.yml: plain + rec + 5 modes)
        self.assertEqual(pw.slots('group', [main])[0], 9)  # main counts 4, whatever it has this moment
        self.assertEqual(pw.slots('group', [main, ('plans.yml', 'plans: main (schedule)', 0)])[0], 9)  # the second one waits
        self.assertEqual(pw.slots('group', [('machines.yml', 'x', 7)])[0], 13)  # they are in the 7
        self.assertEqual(pw.slots('group', [('machines.yml', 'x', 10)])[0], 10)
        self.assertEqual(pw.slots('group', [('plans.yml', 'plans: group (x)', 12)])[0], 4)  # never under 4
        self.assertEqual(pw.slots('landing', [])[0], 13)  # the number holds for the whole run, so not what is free as it begins
        self.assertEqual(pw.slots('landing', [('tests.yml', 'tests at x', 20)])[0], 13)
        self.assertEqual(pw.slots('main', [])[0], 4)
        self.assertEqual(pw.slots('main', [('tests.yml', 'tests at x', 12)])[0], 1)
        self.assertEqual(pw.slots('main', [], '7'), (7, 'as asked'))
        self.assertIn('7 kept for landings', pw.slots('group', [])[1])

    def test_scheduled_yield(self):
        now = 1_700_000_000
        fresh = now - 2 * 3600   # 2 h old (< 6 h cap)
        stale = now - 7 * 3600   # 7 h old (>= 6 h cap)
        self.assertIsNone(pw.yield_reason([], last_main_at=fresh, now=now))
        self.assertIsNone(pw.yield_reason([('plans.yml', 'plans: main (schedule)', 'schedule', 10)], last_main_at=fresh, now=now))
        self.assertIsNone(pw.yield_reason([('tests.yml', 'tests at abc', 'workflow_dispatch', 11)], last_main_at=fresh, now=now))
        why_m = pw.yield_reason([('machines.yml', 'machines: main (land 1)', 'workflow_dispatch', 12)], last_main_at=fresh, now=now)
        self.assertIn('machines.yml #12', why_m)
        why_p = pw.yield_reason([('plans.yml', 'plans: ps2 (workflow_dispatch)', 'workflow_dispatch', 13)], last_main_at=fresh, now=now)
        self.assertIn('plans.yml #13', why_p)
        why_pr = pw.yield_reason([('plans.yml', 'plans: all (pull_request)', 'pull_request', 14)], last_main_at=fresh, now=now)
        self.assertIn('plans.yml #14', why_pr)
        # 6 h floor: never starve non-v3 main sets when newest non-v3 set is >= 6 h old or missing
        do_y, msg = pw.yield_decision([('machines.yml', 'machines: main (land 2)', 'workflow_dispatch', 15)], last_main_at=stale, now=now)
        self.assertFalse(do_y)
        self.assertIn('7.0 h old', msg)
        do_y2, msg2 = pw.yield_decision([('machines.yml', 'machines: main (land 3)', 'workflow_dispatch', 16)], last_main_at=None, now=now)
        self.assertFalse(do_y2)
        self.assertIn('no prior non-v3 set', msg2)


class Wait(unittest.TestCase):
    kits = [kit('sms'), kit('ps3', mode='hle')]

    def run_wait(self, polls, everything=False, kits=None):
        put, at = [], [0]

        def jobs():
            at[0] = min(at[0] + 1, len(polls))
            return polls[at[0] - 1][0]
        def artifacts():  # (id, name): the id is the place in the list, so a name may come twice
            return list(enumerate(polls[at[0] - 1][1]))
        bad = pw.wait(kits or self.kits, SHA, False, everything, jobs, artifacts,
                      lambda n, *_: put.append([name for _, name in n]), sleep=lambda s: None, say=lambda x: None)
        return bad, put, at[0]

    def test_publishes_as_they_come_and_ends_with_the_last_check(self):
        a, b = 'sms  x86-64-v3', 'ps3 hle x86-64-v3'  # no mode: two spaces, as GitHub shows the name
        polls = [([job(a, 'search'), job(a, 'check', None)], []),
                 ([job(a, 'search'), job(a, 'check')], ['checked-sms']),
                 ([job(a, 'check'), job(b, 'search'), job(b, 'check')], ['checked-sms', 'checked-ps3', 'skipped-x'])]
        bad, put, n = self.run_wait(polls)
        self.assertEqual((bad, put, n), ([], [['checked-sms'], ['checked-ps3']], 3))

    def test_a_failed_search_stops_the_landing_but_not_the_publisher(self):
        a, b = 'sms  x86-64-v3', 'ps3 hle x86-64-v3'
        # its check is green: it had no set to check
        polls = [([job(a, 'search', 'failure'), job(a, 'check')], []),
                 ([job(a, 'search', 'failure'), job(a, 'check'), job(b, 'check')], ['skipped-y'])]
        bad, _, n = self.run_wait(polls)
        self.assertEqual((bad, n), (['sms  x86-64-v3 / search: failure'], 1))
        bad, put, n = self.run_wait(polls, everything=True)
        self.assertEqual((put, n), ([['skipped-y']], 2))

    def test_gives_up_when_a_kit_never_comes(self):
        bad = self.run_wait([([job('sms  x86-64-v3', 'check')], [])], everything=True)[0]
        self.assertIn('1 of 2 kits have no check', bad[0])

    def test_two_artifacts_of_one_name_are_both_taken(self):
        polls = [([], ['checked-']), ([job('sms  x86-64-v3', 'check')], ['checked-', 'checked-'])]
        self.assertEqual(self.run_wait(polls, kits=[kit('sms')])[1], [['checked-'], ['checked-']])

    def test_downloads_by_id_and_publishes(self):
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d)
        here, run, got = os.getcwd(), pw.subprocess.run, []

        def ask(*a, binary=False):
            z = io.BytesIO()
            with zipfile.ZipFile(z, 'w') as f:
                f.writestr('k%s.list' % a[1].split('/')[-2], 'x')
            return z.getvalue()
        os.chdir(d)
        os.environ.setdefault('GH_REPO', 'o/r')
        pw.subprocess.run = lambda a, **k: got.append(sorted(os.listdir(a[3])))
        try:
            pw.publish([(1, 'checked-'), (2, 'checked-')], SHA, False, ask=ask)
        finally:
            pw.subprocess.run = run
            os.chdir(here)
        self.assertEqual(got, [['k1.list', 'k2.list']])

    def test_other_processors_do_not_hold_the_landing(self):
        polls = [([job('sms  x86-64-v3', 'check'), job('sms  znver5', 'check', None)], [])]
        self.assertEqual(self.run_wait(polls, kits=[kit('sms')])[0], [])


class Order(unittest.TestCase):
    def test_v3_first_longest_first(self):
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d)
        with open(d + '/seconds.tsv', 'w') as fp:
            fp.write('sms-native-x86-64-v3\t10\nps2-x-x86-64-v3\t900\nsms-native-znver5\t20\nps2-x-znver5\t950\n')
        out = subprocess.run([sys.executable, os.path.join(HERE, 'plan-matrix.py'), 'sms ps2', '["znver5","x86-64-v3"]', d + '/seconds.tsv'],
                             check=True, capture_output=True, text=True).stdout
        items = json.loads(out)['include']
        got = [(j['machine'], j['cpu'], j['pair1'], j['pair2']) for j in items]
        self.assertEqual(got, [
            ('ps2', 'x86-64-v3', 'mipsx86', 'vux86'),
            ('sms', 'x86-64-v3', '', ''),
            ('ps2', 'znver5', 'mipsx86', 'vux86'),
            ('sms', 'znver5', '', ''),
        ])


class Reach(unittest.TestCase):
    """a group reaches by its own change, and main's run after it was landed as another commit with the same files finds nothing to do"""

    def test_base_and_the_landed_commit(self):
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d)
        env = {**os.environ, 'GIT_AUTHOR_NAME': 't', 'GIT_AUTHOR_EMAIL': 't@t', 'GIT_COMMITTER_NAME': 't', 'GIT_COMMITTER_EMAIL': 't@t'}

        def git(*a):
            return subprocess.run(['git', '-C', d, *a], check=True, capture_output=True, text=True, env=env).stdout.strip()

        def commit(name, text):
            with open(os.path.join(d, name), 'w') as fp:
                fp.write(text)
            git('add', name)
            git('commit', '-qm', name)
            return git('rev-parse', 'HEAD')
        git('init', '-q', '-b', 'main')
        commit('gba.lisp', '1')
        base = commit('sms.lisp', '1')
        git('checkout', '-qb', 'group')
        group = commit('gba.lisp', '2')
        git('checkout', '-q', 'main')
        git('merge', '-q', '--squash', 'group')
        git('commit', '-qm', 'landed')
        landed = git('rev-parse', 'HEAD')
        self.assertNotEqual(group, landed)

        def jobs(at, *a):
            with open(d + '/reads.tsv', 'w') as fp:
                for m in ('gba', 'sms'):
                    fp.write('%s-native-x86-64-v3\t# %s\n%s-native-x86-64-v3\t%s.lisp\n' % (m, at[m], m, m))
            matrix = json.dumps({'include': [kit('gba'), kit('sms')]})
            out = subprocess.run([sys.executable, os.path.join(HERE, 'plan-reads.py'), 'jobs', d + '/reads.tsv', *a],
                                 input=matrix, check=True, capture_output=True, text=True, cwd=d).stdout
            return [j['machine'] for j in json.loads(out)['include']]
        self.assertEqual(jobs({'gba': base, 'sms': base}, group, base), ['gba'])
        self.assertEqual(jobs({'gba': group, 'sms': base}, landed), [])


class Publish(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d)
        os.makedirs(self.d + '/bin')
        os.makedirs(self.d + '/work')
        shutil.copy(os.path.join(HERE, 'fake-gh.py'), self.d + '/bin/gh')
        os.chmod(self.d + '/bin/gh', 0o755)
        self.env = {**os.environ, 'PATH': self.d + '/bin:' + os.environ['PATH'], 'FAKE_REL': self.d + '/rel', 'GH_REPO': 'o/r',
                    'PLAN_LOCK_WAIT': '0.1'}
        self.env.pop('GITHUB_STEP_SUMMARY', None)

    def sets(self, sha, *names):
        d = tempfile.mkdtemp(dir=self.d)
        for n in names:
            with open('%s/%s.tar.xz' % (d, n), 'w') as fp:
                fp.write(n + sha)
            with open('%s/%s.list' % (d, n), 'w') as fp:
                fp.write('# commit %s\n# read src/%s\t%s\n# seconds 5\n' % (sha, n, 'f' * 64))
        return d

    def publish(self, sha, d, **env):
        return subprocess.run(['bash', os.path.join(HERE, 'plan-publish.sh'), sha, d], cwd=self.d + '/work',
                              env={**self.env, **env}, capture_output=True, text=True)

    def index(self):
        with open(self.d + '/rel/plan-sets/index.tsv') as fp:
            return [tuple(x.split('\t')[:2]) for x in fp.read().splitlines()]

    def test_again_keeps_a_newer_line_last(self):
        old, new = 'a' * 40, 'b' * 40
        first = self.sets(old, 'gba')
        self.assertEqual(self.publish(old, first).returncode, 0)
        self.assertEqual(self.publish(new, self.sets(new, 'gba')).returncode, 0)
        r = self.publish(old, first)  # the run's last pass has what an earlier one published
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.index(), [(old, 'gba'), (new, 'gba')])
        with open(self.d + '/rel/plan-sets/reads.tsv') as fp:
            self.assertIn('gba\t# ' + new, fp.read())

    def test_a_failed_download_leaves_the_index(self):
        self.assertEqual(self.publish(SHA, self.sets(SHA, 'gba')).returncode, 0)
        r = self.publish(SHA, self.sets(SHA, 'sms'), FAKE_FAIL='index.tsv')
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(self.index(), [(SHA, 'gba')])
        self.assertFalse(os.path.exists(self.d + '/rel/git/ref-locks-plan-sets'))

    def lock(self, age):
        os.makedirs(self.d + '/rel/git', exist_ok=True)
        with open(self.d + '/rel/git/' + 'c' * 40, 'w') as fp:
            fp.write('plan-publish lock %d run 1' % (time.time() - age))
        with open(self.d + '/rel/git/ref-locks-plan-sets', 'w') as fp:
            fp.write('c' * 40)

    def test_waits_for_the_lock(self):
        self.lock(0)
        with self.assertRaises(subprocess.TimeoutExpired):
            subprocess.run(['bash', os.path.join(HERE, 'plan-publish.sh'), SHA, self.sets(SHA, 'gba')], cwd=self.d + '/work',
                           env=self.env, capture_output=True, timeout=1)
        self.assertFalse(os.path.exists(self.d + '/rel/plan-sets'))

    def test_takes_a_lock_that_was_never_given_back(self):
        self.lock(3600)
        r = self.publish(SHA, self.sets(SHA, 'gba'))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.index(), [(SHA, 'gba')])


class Pack(unittest.TestCase):
    """plan-pack.py: full-kit target coverage across pairs and fail-loud lost-plan guard."""

    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d)

    def make_part(self, name, all_targets, built_targets, plan_files):
        p = os.path.join(self.d, name)
        os.makedirs(os.path.join(p, 'plan-set'), exist_ok=True)
        with open(os.path.join(p, 'plan-set-name'), 'w') as fp:
            fp.write('ps2-hle-x86-64-v3\n')
        with open(os.path.join(p, 'plan-reads'), 'w') as fp:
            fp.write('src/isa/mips/r5900.lisp\t' + '1' * 64 + '\n')
        with open(os.path.join(p, 'plan-targets-all'), 'w') as fp:
            fp.write('\n'.join(all_targets) + '\n')
        with open(os.path.join(p, 'plan-targets-built'), 'w') as fp:
            fp.write('\n'.join(built_targets) + '\n')
        for fn, body in plan_files.items():
            with open(os.path.join(p, 'plan-set', fn), 'w') as fp:
                fp.write(body)
        return p

    def test_merge_complete_passes(self):
        all_t = ['gen/x86tiles.lisp', 'gen/mipsx86pl.lisp', 'gen/vux86pl.lisp']
        pa = self.make_part('a', all_t, ['gen/x86tiles.lisp', 'gen/mipsx86pl.lisp'], {'r5900.lisp': '(((ADD (1 NIL (:LEAF)))) NIL)\n'})
        pb = self.make_part('b', all_t, ['gen/x86tiles.lisp', 'gen/vux86pl.lisp'], {'vu.lisp': '(((VADD (1 NIL (:LEAF)))) NIL)\n'})
        out = os.path.join(self.d, 'out')
        r = subprocess.run([sys.executable, os.path.join(HERE, 'plan-pack.py'), 'merge', pa, pb, out], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(sorted(os.listdir(out)), ['r5900.lisp', 'vu.lisp'])

    def test_merge_fails_on_uncovered_third_pair(self):
        all_t = ['gen/x86tiles.lisp', 'gen/mipsx86pl.lisp', 'gen/vux86pl.lisp', 'gen/extrapl.lisp']
        pa = self.make_part('a', all_t, ['gen/x86tiles.lisp', 'gen/mipsx86pl.lisp'], {'r5900.lisp': '(((ADD (1 NIL (:LEAF)))) NIL)\n'})
        pb = self.make_part('b', all_t, ['gen/x86tiles.lisp', 'gen/vux86pl.lisp'], {'vu.lisp': '(((VADD (1 NIL (:LEAF)))) NIL)\n'})
        out = os.path.join(self.d, 'out')
        r = subprocess.run([sys.executable, os.path.join(HERE, 'plan-pack.py'), 'merge', pa, pb, out], capture_output=True, text=True)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn('gen/extrapl.lisp', r.stderr)

    def test_merge_fails_on_overlap(self):
        all_t = ['gen/x86tiles.lisp', 'gen/mipsx86pl.lisp', 'gen/vux86pl.lisp']
        pa = self.make_part('a', all_t, ['gen/x86tiles.lisp', 'gen/mipsx86pl.lisp'], {'dup.lisp': '(((ADD (1 NIL (:LEAF)))) NIL)\n'})
        pb = self.make_part('b', all_t, ['gen/x86tiles.lisp', 'gen/vux86pl.lisp'], {'dup.lisp': '(((ADD (1 NIL (:LEAF)))) NIL)\n'})
        out = os.path.join(self.d, 'out')
        r = subprocess.run([sys.executable, os.path.join(HERE, 'plan-pack.py'), 'merge', pa, pb, out], capture_output=True, text=True)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn('overlap in plan-set: dup.lisp', r.stderr)

    def test_check_lost_fails_when_isa_unchanged_and_allows_when_isa_changed(self):
        repo = os.path.join(self.d, 'xspe')
        os.makedirs(os.path.join(repo, 'src/isa'), exist_ok=True)
        env = {**os.environ, 'GIT_AUTHOR_NAME': 't', 'GIT_AUTHOR_EMAIL': 't@t', 'GIT_COMMITTER_NAME': 't', 'GIT_COMMITTER_EMAIL': 't@t'}
        git = lambda *a: subprocess.run(['git', '-C', repo, *a], check=True, capture_output=True, text=True, env=env).stdout.strip()
        git('init', '-q', '-b', 'main')
        with open(os.path.join(repo, 'src/isa/r5900.lisp'), 'w') as fp:
            fp.write('v1\n')
        with open(os.path.join(repo, 'other.lisp'), 'w') as fp:
            fp.write('1\n')
        git('add', '.')
        git('commit', '-qm', 'c1')
        c1 = git('rev-parse', 'HEAD')
        with open(os.path.join(repo, 'other.lisp'), 'w') as fp:
            fp.write('2\n')
        git('add', 'other.lisp')
        git('commit', '-qm', 'c2')
        c2 = git('rev-parse', 'HEAD')
        with open(os.path.join(repo, 'src/isa/r5900.lisp'), 'w') as fp:
            fp.write('v2\n')
        git('add', 'src/isa/r5900.lisp')
        git('commit', '-qm', 'c3')
        c3 = git('rev-parse', 'HEAD')

        last_dir, new_dir = os.path.join(self.d, 'last'), os.path.join(self.d, 'new')
        os.makedirs(last_dir); os.makedirs(new_dir)
        with open(os.path.join(last_dir, 'r5900.lisp'), 'w') as fp:
            fp.write('(((ADD (1 NIL (:LEAF))) (SUB (1 NIL (:LEAF)))) NIL)\n')
        # Drop SUB from new_dir (simulates a lost plan!)
        with open(os.path.join(new_dir, 'r5900.lisp'), 'w') as fp:
            fp.write('(((ADD (1 NIL (:LEAF)))) NIL)\n')
        lost_out = os.path.join(self.d, 'lost')

        # Unchanged src/isa (c1..c2): MUST FAIL RED
        r1 = subprocess.run([sys.executable, os.path.join(HERE, 'plan-pack.py'), 'check-lost', last_dir, new_dir, lost_out,
                             '--xspe-dir', repo, '--last-sha', c1, '--new-sha', c2, '--summary', ''],
                            capture_output=True, text=True)
        self.assertNotEqual(r1.returncode, 0)
        self.assertIn('plans lost with the same ISA/guest definitions', r1.stderr)
        with open(lost_out) as fp:
            self.assertIn('r5900.lisp SUB', fp.read())

        # Changed src/isa (c1..c3): allowed, keeping lost recorded
        r2 = subprocess.run([sys.executable, os.path.join(HERE, 'plan-pack.py'), 'check-lost', last_dir, new_dir, lost_out,
                             '--xspe-dir', repo, '--last-sha', c1, '--new-sha', c3, '--summary', ''],
                            capture_output=True, text=True)
        self.assertEqual(r2.returncode, 0, r2.stderr)
        with open(lost_out) as fp:
            self.assertIn('r5900.lisp SUB', fp.read())


if __name__ == '__main__':
    unittest.main()
