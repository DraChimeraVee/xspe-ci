#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""test-nightly.py: nightly.py on JSONs made up for each case, without GitHub."""
import datetime, importlib.util, json, os, shutil, subprocess, sys, tempfile, time, unittest

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.realpath(__file__))
spec = importlib.util.spec_from_file_location('nightly', os.path.join(HERE, 'nightly.py'))
ny = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ny)
SHA = 'a' * 40
PASS = ['pass', 1.0, '', '']


def fail(words='x.c:1: error: no'):
    return ['fail', 1.0, words, '']


class Night(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix='nightly-')
        self.addCleanup(shutil.rmtree, self.dir)
        self.state = {'version': 1, 'machines': {}}
        self.only = ny.rules
        ny.rules = lambda name: [(__import__('re').compile('window_wayland_lease'), 'no GPU there')] if name == 'nightly-only-there' else []
        self.addCleanup(setattr, ny, 'rules', self.only)

    def night(self, parts, *jsons, machine='sms', whole=True, not_there=None, first=None):
        """a night whose PARTS are planned and gave JSONS: a dict of tests each, None for a missing one, a str for its bytes"""
        d = tempfile.mkdtemp(dir=self.dir)
        for k, j in enumerate(jsons):
            if j is not None:
                os.makedirs(os.path.join(d, 'part-tree-%d' % k))
                with open(os.path.join(d, 'part-tree-%d' % k, 'result-tree-%d.json' % k), 'w') as f:
                    f.write(j if isinstance(j, str) else json.dumps({'tests': j}))
        plan = {'machine': machine, 'next': 'ps3', 'date': '2026-12-29', 'sha': SHA, 'listed': 9, 'whole': whole, 'parts': parts,
                'not_there': not_there or {}, 'began': time.time()}
        results, errors, lost = ny.read_results(parts, d)
        ny.update(self.state, plan, results, errors, lost, first or {}, '', 'http://run', 600)
        return ny.comment(self.state, machine, 'ps3'), self.state['machines'][machine]

    def test_first_night(self):
        text, m = self.night([['a', 'b']], {'a': PASS, 'b': fail()})
        self.assertIn('first night of this machine', m['red']['b']['first'])
        self.assertIn("| `b` | sms | `x.c:1: error: no` |", text)
        self.assertIn('2 ran, 1 passed, 1 did not pass', text)
        self.assertIn('Next: **ps3**', text)
        self.assertEqual(ny.newly_red({'b': fail()}, None, []), [])

    def test_new_red_still_red_green_again(self):
        self.night([['a', 'b', 'c']], {'a': PASS, 'b': fail(), 'c': PASS})
        results = {'a': PASS, 'b': fail(), 'c': fail()}
        self.assertEqual(ny.newly_red(results, self.state['machines']['sms'], []), ['c'])
        before = self.state['machines']['sms']['red']['b']['first']
        _, m = self.night([['a', 'b', 'c']], results, first={'c': '0123456789'})
        self.assertEqual((m['red']['b']['first'], m['red']['c']['first']), (before, '0123456789'))
        text, m = self.night([['a', 'b', 'c']], {'a': PASS, 'b': PASS, 'c': fail()})
        self.assertEqual(list(m['red']), ['c'])
        self.assertNotIn('| `b` |', text)

    def test_other_machines_stay(self):
        self.night([['b']], {'b': fail()}, machine='gba')
        text, _ = self.night([['a']], {'a': PASS})
        self.assertIn('| `b` | gba |', text)

    def test_mended_is_taken_off_every_machine(self):
        self.night([['b', 'c', 'd']], {'b': fail(), 'c': fail(), 'd': fail()}, machine='gba')
        text, _ = self.night([['b', 'c']], {'b': PASS, 'c': ['skip', 0, 'no device', '']})
        self.assertNotIn('| `b` |', text)
        self.assertEqual(sorted(self.state['machines']['gba']['red']), ['c', 'd'])  # skipped or not run is no pass
        self.assertIn('b', self.state['machines']['gba']['unsure'])

    def test_missing_part(self):
        self.night([['a'], ['b']], {'a': PASS}, {'b': fail()})
        text, m = self.night([['a'], ['b']], {'a': PASS}, None)
        self.assertIn('part 1 of 2 is missing', text)
        self.assertIn('| `b` | sms |', text)  # no verdict: the line stays
        self.assertEqual((m['ran'], m['passed']), (1, 1))

    def test_unreadable_part(self):
        for bytes_ in ('{"tests": {"a": [', '{"other": 1}', '{"tests": {"a": ["green", 1, ""]}}'):
            text, m = self.night([['a']], bytes_)
            self.assertIn('part 0 of 1 cannot be read', text)
            self.assertEqual(m['passed'], 0)
            self.assertNotIn('\nNo red test.\n', text)

    def test_part_without_a_test(self):
        text, _ = self.night([['a', 'b']], {'a': PASS})
        self.assertIn('no verdict for 1 of its tests: `b`', text)

    def test_skipped_is_no_pass(self):
        self.night([['b']], {'b': fail()})
        text, m = self.night([['a', 'b']], {'a': PASS, 'b': ['skip', 0, 'no Vulkan device', '']}, not_there={'h': 'needs a card'})
        self.assertIn('1 ran, 1 passed, 0 did not pass, 2 skipped or left out', text)
        self.assertIn('- 1, no Vulkan device: `b`', text)
        self.assertIn('- 1, not run: needs a card: `h`', text)
        self.assertIn('b', m['red'])

    def test_only_there(self):
        text, m = self.night([['window_wayland_lease']], {'window_wayland_lease': fail()})
        self.assertFalse(m['red'])
        self.assertIn('not counted: `window_wayland_lease` (no GPU there)', text)

    def test_the_list_of_reds_only_there(self):
        table = self.only('nightly-only-there')
        for n in ('window_wayland_lease', 'window_wayland_leasebaked', 'window_wayland_raw', 'window_wayland_raw_iouring'):
            self.assertIsNotNone(ny.ruled(table, n), n)
        for n in ('window_wayland_leasefloor', 'window_wayland_raw_mux', 'window_wayland_raw_baked'):
            self.assertIsNone(ny.ruled(table, n), n)

    def test_short_list_keeps_the_rest(self):
        self.night([['a', 'b']], {'a': fail(), 'b': fail()})
        _, m = self.night([['a']], {'a': PASS}, whole=False)
        self.assertEqual(list(m['red']), ['b'])

    def test_differs_golden(self):
        os.makedirs(os.path.join(self.dir, 'tests', 'golden'))
        with open(os.path.join(self.dir, 'tests', 'golden', 't.out'), 'w') as f:
            f.write('one\ntwo\n')
        words = 'CMake Error at x (message):\n  output differs from\n  /home/runner/work/r/r/tests/golden/t.out\n\n  got: /tmp/t.got\n'
        self.assertEqual(ny.differs('t', ['fail', 1, words, 'one\nvkp 70\ntwo\n'], self.dir), 'its golden file: 1 line new, first `vkp 70`')
        self.assertEqual(ny.differs('a', fail('ctil: /home/runner/work/r/r/x.lisp:5: The assertion (= N 2) failed.'), ''), '`The assertion (= N 2) failed.`')
        self.assertIn('2 lines gone', ny.differs('t', ['fail', 1, words, 'three\n'], self.dir))

    def test_turn(self):
        every, day = ['a', 'b', 'c'], datetime.date(2026, 12, 29)
        got = [ny.turn(day + datetime.timedelta(i), every) for i in range(4)]
        self.assertEqual(sorted(m for m, _ in got[:3]), every)
        self.assertEqual(got[0][1], got[1][0])
        self.assertEqual(got[0], got[3])

    def test_comment_of_someone_else(self):
        def c(i, login, body):
            return {'id': i, 'user': {'login': login}, 'body': body, 'html_url': 'u%d' % i}
        others = [c(1, 'them', ny.MARKER + '\nmine now'), c(2, 'me', '> ' + ny.MARKER + '\nquoted'),
                  c(3, 'me', 'From Aogo: eleven tests are red on main'), c(4, 'them', 'tests that are red on `main`, by the nightly run')]
        self.assertIsNone(ny.own_comment(others, 'me'))
        self.assertEqual(ny.own_comment(others + [c(5, 'me', ny.MARKER + '\r\ntext')], 'me')['id'], 5)

    def test_search(self):
        def probe_for(firsts, asked_at):
            def probe(i, names):
                asked_at.append(i)
                return {n: i >= firsts[n] for n in names}
            return probe
        at, runs = ny.search(list(range(20)), ['a', 'b'], probe_for({'a': 3, 'b': 17}, []), 20, time.time() + 60)
        self.assertEqual(at, {'a': (2, 3), 'b': (16, 17)})
        at, runs = ny.search(list(range(100)), ['a'], probe_for({'a': 40}, []), 2, time.time() + 60)
        self.assertEqual(runs, 2)
        self.assertTrue(at['a'][0] < 40 <= at['a'][1] and at['a'][1] - at['a'][0] > 1)
        at, runs = ny.search(list(range(8)), ['a'], lambda i, names: {}, 8, time.time() + 60)
        self.assertEqual((at, runs), ({'a': (-1, 7)}, 1))

    def test_first_red_in_a_repository(self):
        src = os.path.join(self.dir, 'src')
        os.makedirs(src)
        def g(*args):
            return ny.git(src, '-c', 'user.name=t', '-c', 'user.email=t@t', '-c', 'commit.gpgsign=false', *args)
        g('init', '-q')
        shas = []
        for i in range(6):
            with open(os.path.join(src, 'n'), 'w') as f:
                f.write(str(i))
            g('add', 'n')
            g('commit', '-qm', str(i))
            shas.append(g('rev-parse', 'HEAD'))
        real = subprocess.run

        def run(cmd, **kw):  # the build and run-tree.py: red from the fourth commit on
            if cmd[0] == 'git':
                return real(cmd, **kw)
            if cmd[0] != 'cmake':
                with open(os.path.join(src, 'n')) as f:
                    red = int(f.read()) >= 3
                with open(cmd[cmd.index('--out') + 1], 'w') as f:
                    json.dump({'tests': {'a': fail() if red else PASS}}, f)
            return subprocess.CompletedProcess(cmd, 0)
        ny.subprocess.run = run
        self.addCleanup(setattr, ny.subprocess, 'run', real)
        a = type('A', (), {'src': src, 'out': self.dir, 'probes': 8, 'minutes': 5})
        self.assertEqual(ny.first_red(a, ['a'], shas[0], shas[5], set()), ({'a': shas[3][:10]}, []))
        self.assertEqual(ny.first_red(a, ['a'], shas[4], shas[5], {'a'}), ({'a': shas[4][:10] + ' or before'}, []))
        a.probes = 0
        self.assertEqual(ny.first_red(a, ['a'], shas[0], shas[5], set()), ({'a': 'between %s and %s' % (shas[0][:10], shas[5][:10])}, []))

    def repository(self, red):
        """six commits, and a run-tree.py whose verdict on test a at commit number n is red(n, how often it ran before there)"""
        src, ran = os.path.join(self.dir, 'src'), {}
        os.makedirs(src)

        def g(*args):
            return ny.git(src, '-c', 'user.name=t', '-c', 'user.email=t@t', '-c', 'commit.gpgsign=false', *args)
        g('init', '-q')
        shas = []
        for i in range(6):
            with open(os.path.join(src, 'n'), 'w') as f:
                f.write(str(i))
            g('add', 'n')
            g('commit', '-qm', str(i))
            shas.append(g('rev-parse', 'HEAD'))
        real = subprocess.run

        def run(cmd, **kw):
            if cmd[0] == 'git':
                return real(cmd, **kw)
            if cmd[0] != 'cmake':
                with open(os.path.join(src, 'n')) as f:
                    n = int(f.read())
                with open(cmd[cmd.index('--out') + 1], 'w') as f:
                    json.dump({'tests': {'a': fail() if red(n, ran.get(n, 0)) else PASS}}, f)
                ran[n] = ran.get(n, 0) + 1
            return subprocess.CompletedProcess(cmd, 0)
        ny.subprocess.run = run
        self.addCleanup(setattr, ny.subprocess, 'run', real)
        a = type('A', (), {'src': src, 'out': self.dir, 'probes': 8, 'minutes': 5})
        return a, shas, ran

    def test_green_when_run_again_is_not_searched(self):
        a, shas, ran = self.repository(lambda n, before: False)
        first, unsteady = ny.first_red(a, ['a'], shas[0], shas[5], set())
        self.assertEqual((first, unsteady, ran), ({}, ['a'], {5: 1}))
        plan = {'machine': 'sms', 'next': 'ps3', 'date': '2026-12-29', 'sha': shas[5], 'listed': 1, 'whole': True, 'parts': [['a']],
                'not_there': {}, 'began': time.time()}
        ny.update(self.state, plan, {'a': tuple(fail())}, [], [], first, '', 'http://run', 1, unsteady)
        text = ny.comment(self.state, 'sms', 'ps3')
        self.assertIn('`a` red once at `%s` (sms)' % shas[5][:10], text)
        self.assertNotIn('| `a` |', text)

    def test_every_probe_green_names_no_commit(self):
        a, shas, _ = self.repository(lambda n, before: n == 5)  # red at the head, again too, and nowhere before it
        first, unsteady = ny.first_red(a, ['a'], shas[0], shas[5], set())
        self.assertEqual(unsteady, [])
        self.assertTrue(first['a'].startswith('not found'), first)

    def test_kits_matrix(self):
        all_kits = ny.kits_matrix('')
        self.assertEqual([k['name'] for k in all_kits], ['horizon-nx', 'lv2-n64', 'android-n64'])
        self.assertEqual(ny.kits_matrix('none'), [])
        self.assertEqual([k['name'] for k in ny.kits_matrix('lv2-n64 horizon-nx lv2-n64')], ['lv2-n64', 'horizon-nx'])
        with self.assertRaises(SystemExit):
            ny.kits_matrix('unknown-kit')

    def test_read_kits_and_comment(self):
        kd = tempfile.mkdtemp(dir=self.dir)
        os.makedirs(os.path.join(kd, 'kit-horizon-nx'))
        os.makedirs(os.path.join(kd, 'kit-lv2-n64'))
        with open(os.path.join(kd, 'kit-horizon-nx', 'kit-horizon-nx.json'), 'w') as f:
            json.dump({'name': 'horizon-nx', 'platform': 'horizon', 'machine': 'nx', 'sha': SHA, 'ok': True,
                       'stage': 'link', 'secs': 95, 'artifact': 'kit.nx.a57.hle.nro', 'bytes': 10 * 1048576, 'error': ''}, f)
        with open(os.path.join(kd, 'kit-lv2-n64', 'kit-lv2-n64.json'), 'w') as f:
            json.dump({'name': 'lv2-n64', 'platform': 'lv2', 'machine': 'n64', 'sha': SHA, 'ok': False,
                       'stage': 'link', 'secs': 42, 'artifact': '', 'bytes': 0,
                       'error': 'ld.lld: error: undefined symbol: kit_host_blobcache_kit_get'}, f)
        kits, kerrs = ny.read_kits(['horizon-nx', 'lv2-n64', 'android-n64'], kd)
        self.assertEqual(sorted(kits), ['horizon-nx', 'lv2-n64'])
        self.assertEqual(len(kerrs), 1)
        self.assertIn('kit android-n64 is missing', kerrs[0])
        plan = {'machine': 'sms', 'next': 'ps3', 'date': '2027-01-02', 'sha': SHA, 'listed': 1, 'whole': True, 'parts': [['a']],
                'not_there': {}, 'began': time.time()}
        ny.update(self.state, plan, {'a': tuple(PASS)}, kerrs, [], {}, '', 'http://run', 120, (), kits)
        text = ny.comment(self.state, 'sms', 'ps3')
        self.assertIn('**Non-PC kits (red):**', text)
        self.assertIn('`lv2-n64` | lv2/n64 | link | `ld.lld: error: undefined symbol: kit_host_blobcache_kit_get`', text)
        self.assertIn('Non-PC kits linked: `horizon-nx` ok (10,485,760 B, 95 s at `aaaaaaaaaa`).', text)
        self.assertIn('kit android-n64 is missing', text)

    def test_kits_night_over_night_sizes(self):
        plan1 = {'machine': 'sms', 'next': 'ps3', 'date': '2027-01-01', 'sha': SHA, 'listed': 1, 'whole': True, 'parts': [['a']],
                 'not_there': {}, 'began': time.time()}
        k1 = {'android-n64': {'name': 'android-n64', 'platform': 'android', 'machine': 'n64', 'sha': SHA, 'ok': True,
                              'stage': 'link', 'secs': 80, 'artifact': 'libkit.n64.vr4300.hle.so',
                              'bytes': 12300000, 'text_bytes': 4000000, 'error': ''}}
        ny.update(self.state, plan1, {'a': tuple(PASS)}, [], [], {}, '', 'http://run1', 100, (), k1)
        t1 = ny.comment(self.state, 'sms', 'ps3')
        self.assertIn('`android-n64` ok (12,300,000 B, .text 4,000,000 B, 80 s at `aaaaaaaaaa`)', t1)
        self.assertEqual(self.state['kits']['android-n64']['last_ok_bytes'], 12300000)

        # Night 2: red — preserves last_ok_bytes / last_ok_text_bytes
        sha2 = 'b' * 40
        plan2 = dict(plan1, date='2027-01-02', sha=sha2)
        k2 = {'android-n64': {'name': 'android-n64', 'platform': 'android', 'machine': 'n64', 'sha': sha2, 'ok': False,
                              'stage': 'link', 'secs': 50, 'artifact': '', 'bytes': 0, 'text_bytes': 0, 'error': 'link err'}}
        ny.update(self.state, plan2, {'a': tuple(PASS)}, [], [], {}, '', 'http://run2', 100, (), k2)
        self.assertEqual(self.state['kits']['android-n64']['last_ok_bytes'], 12300000)
        self.assertEqual(self.state['kits']['android-n64']['last_ok_text_bytes'], 4000000)

        # Night 3: green again — compares against Night 1's last green byte counts
        sha3 = 'c' * 40
        plan3 = dict(plan1, date='2027-01-03', sha=sha3)
        k3 = {'android-n64': {'name': 'android-n64', 'platform': 'android', 'machine': 'n64', 'sha': sha3, 'ok': True,
                              'stage': 'link', 'secs': 82, 'artifact': 'libkit.n64.vr4300.hle.so',
                              'bytes': 12345678, 'text_bytes': 4001024, 'error': ''}}
        ny.update(self.state, plan3, {'a': tuple(PASS)}, [], [], {}, '', 'http://run3', 100, (), k3)
        t3 = ny.comment(self.state, 'sms', 'ps3')
        self.assertIn('12,345,678 B (was 12,300,000 B, +45,678 B / +0.4%), .text 4,001,024 B (+1,024 B)', t3)
        self.assertEqual(self.state['kits']['android-n64']['prev_bytes'], 12300000)
        self.assertEqual(self.state['kits']['android-n64']['last_ok_bytes'], 12345678)

        # Night 4: unchanged size
        sha4 = 'd' * 40
        plan4 = dict(plan1, date='2027-01-04', sha=sha4)
        k4 = {'android-n64': dict(k3['android-n64'], sha=sha4)}
        ny.update(self.state, plan4, {'a': tuple(PASS)}, [], [], {}, '', 'http://run4', 100, (), k4)
        t4 = ny.comment(self.state, 'sms', 'ps3')
        self.assertIn('12,345,678 B (unchanged), .text 4,001,024 B (unchanged)', t4)

    def test_read_kits_unreadable(self):
        kd = tempfile.mkdtemp(dir=self.dir)
        os.makedirs(os.path.join(kd, 'kit-lv2-n64'))
        for raw in ('{bad json', json.dumps({'name': 'other', 'ok': True}), json.dumps({'name': 'lv2-n64', 'ok': 'yes'})):
            with open(os.path.join(kd, 'kit-lv2-n64', 'kit-lv2-n64.json'), 'w') as f:
                f.write(raw)
            kits, kerrs = ny.read_kits(['lv2-n64'], kd)
            self.assertEqual(kits, {})
            self.assertEqual(len(kerrs), 1)
            self.assertIn('kit lv2-n64 cannot be read', kerrs[0])


if __name__ == '__main__':
    unittest.main()
