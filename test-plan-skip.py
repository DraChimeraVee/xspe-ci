#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""test-plan-skip.py: unit tests for plan-skip.py and skip tracking in plan-publish.sh."""
import importlib.util, os, shutil, subprocess, sys, tempfile, unittest

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.realpath(__file__))
spec = importlib.util.spec_from_file_location('plan_skip', os.path.join(HERE, 'plan-skip.py'))
ps = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ps)

SHA1 = 'a' * 40
SHA2 = 'b' * 40
NOW = 1_767_072_000.0  # fixed reference timestamp


class PlanSkipTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix='plan-skip-')
        self.addCleanup(shutil.rmtree, self.dir)

    def test_should_skip_policy_cases(self):
        fresh = NOW - 1800  # 0.5 h old (< 6 h)
        stale = NOW - ps.MAX_AGE_SECONDS  # exactly 6.0 h old (>= 6 h)
        very_stale = NOW - 8 * 3600

        # 0 skips fresh -> skip
        skip, reason = ps.should_skip(True, 0, fresh, NOW)
        self.assertTrue(skip, reason)
        self.assertIn('skip 1 of 2', reason)

        # 1 skip fresh -> skip
        skip, reason = ps.should_skip(True, 1, fresh, NOW)
        self.assertTrue(skip, reason)
        self.assertIn('skip 2 of 2', reason)

        # 2 skips -> force run
        skip, reason = ps.should_skip(True, 2, fresh, NOW)
        self.assertFalse(skip, reason)
        self.assertIn('2 times in a row', reason)

        # stale beyond age cap -> force run
        for ts in (stale, very_stale):
            skip, reason = ps.should_skip(True, 0, ts, NOW)
            self.assertFalse(skip, reason)
            self.assertIn('old', reason)

        # no prior set -> force run
        skip, reason = ps.should_skip(True, 0, None, NOW)
        self.assertFalse(skip, reason)
        self.assertIn('no prior published set', reason)

        # nothing changed on main -> do not skip
        skip, _ = ps.should_skip(False, 0, fresh, NOW)
        self.assertFalse(skip)

    def test_decide_and_cli_check_update(self):
        reads = os.path.join(self.dir, 'reads.tsv')
        index = os.path.join(self.dir, 'index.tsv')
        skips = os.path.join(self.dir, 'skips.tsv')
        skipped_dir = os.path.join(self.dir, 'skipped')
        set_dir = os.path.join(self.dir, 'set')
        os.makedirs(set_dir)

        with open(reads, 'w') as fp:
            fp.write('gba-hle-x86-64-v3\t# %s\n' % SHA1)
            fp.write('gba-hle-x86-64-v3\tsrc/isel/x86.lisp\t%s\n' % ('0' * 64))
        with open(index, 'w') as fp:
            fp.write('%s\tgba-hle-x86-64-v3\t%s\t1234\n' % (SHA1, '1' * 64))
            fp.write('%s\tgba-hle-x86-64-v3\t%s\t1235\n' % (SHA2, '2' * 64))

        seen = []

        def fake_fetch(name, commit):
            seen.append((name, commit))
            return NOW - 3600

        # 0 skips fresh -> skip
        skip, _, names = ps.decide('gba-*-x86-64-v3', reads, index, skips, now=NOW, fetch_ts=fake_fetch)
        self.assertTrue(skip)
        self.assertEqual(names, ['gba-hle-x86-64-v3'])
        self.assertEqual(seen, [('gba-hle-x86-64-v3', SHA2)])

        # CLI check -> exit 10 and write marker
        rc = ps.main(['check', '--reads', reads, '--index', index, '--skips', skips,
                      '--pattern', 'gba-*-x86-64-v3', '--write-skipped', skipped_dir,
                      '--published-at', str(NOW - 3600), '--now', str(NOW)])
        self.assertEqual(rc, 10)
        self.assertEqual(ps.read_skipped_markers(skipped_dir), {'gba-hle-x86-64-v3'})

        # Update skips once -> count 1; twice -> count 2
        ps.main(['update', skips, set_dir, skipped_dir])
        self.assertEqual(ps.parse_skips(skips), {'gba-hle-x86-64-v3': 1})
        ps.main(['update', skips, set_dir, skipped_dir])
        self.assertEqual(ps.parse_skips(skips), {'gba-hle-x86-64-v3': 2})

        # Now at 2 skips -> CLI check returns 0 (force run)
        rc = ps.main(['check', '--reads', reads, '--index', index, '--skips', skips,
                      '--pattern', 'gba-*-x86-64-v3', '--published-at', str(NOW - 3600), '--now', str(NOW)])
        self.assertEqual(rc, 0)

        # Publishing resets skip count to 0 (removed from skips.tsv)
        with open(os.path.join(set_dir, 'gba-hle-x86-64-v3.list'), 'w') as fp:
            fp.write('# commit %s\n# searches 1\n' % SHA2)
        ps.main(['update', skips, set_dir, skipped_dir])
        self.assertEqual(ps.parse_skips(skips), {})

    def test_release_timestamp_json_parsing(self):
        data = {
            'createdAt': '2026-12-30T00:00:00Z',
            'publishedAt': '2026-12-30T00:05:00Z',
            'assets': [
                {'name': 'other.tar.xz', 'updatedAt': '2026-12-30T01:00:00Z'},
                {'name': 'gba-hle-x86-64-v3.tar.xz', 'updatedAt': '2026-12-30T02:00:00Z'},
            ],
        }
        self.assertEqual(ps.release_timestamp_from_json(data, 'gba-hle-x86-64-v3'), ps.parse_iso_time('2026-12-30T02:00:00Z'))
        self.assertEqual(ps.release_timestamp_from_json(data, 'missing-set'), ps.parse_iso_time('2026-12-30T00:05:00Z'))

    def test_plan_publish_updates_skips_when_all_skipped(self):
        bin_dir = os.path.join(self.dir, 'bin')
        rel_dir = os.path.join(self.dir, 'releases', 'plan-sets')
        work_dir = os.path.join(self.dir, 'work')
        set_dir = os.path.join(work_dir, 'set')
        skipped_dir = os.path.join(work_dir, 'skipped')
        os.makedirs(bin_dir)
        os.makedirs(rel_dir)
        os.makedirs(skipped_dir)

        gh_path = os.path.join(bin_dir, 'gh')
        with open(gh_path, 'w') as fp:
            fp.write(
                '#!/usr/bin/env python3\n'
                'import os, shutil, sys\n'
                'rel = os.environ["FAKE_REL"]\n'
                'args = sys.argv[1:]\n'
                'if args[:2] == ["release", "view"]:\n'
                '    sys.exit(0 if os.path.isdir(os.path.join(rel, args[2])) else 1)\n'
                'if args[:2] == ["release", "create"]:\n'
                '    os.makedirs(os.path.join(rel, args[2]), exist_ok=True)\n'
                '    sys.exit(0)\n'
                'if args[:2] == ["release", "download"]:\n'
                '    p = args[args.index("-p") + 1]\n'
                '    o = args[args.index("-O") + 1]\n'
                '    src = os.path.join(rel, args[2], p)\n'
                '    if not os.path.exists(src):\n'
                '        sys.exit(1)\n'
                '    shutil.copyfile(src, o)\n'
                '    sys.exit(0)\n'
                'if args[:2] == ["release", "upload"]:\n'
                '    tag = args[2]\n'
                '    dst = os.path.join(rel, tag)\n'
                '    os.makedirs(dst, exist_ok=True)\n'
                '    for f in args[3:]:\n'
                '        if f != "--clobber":\n'
                '            shutil.copyfile(f, os.path.join(dst, os.path.basename(f)))\n'
                '    sys.exit(0)\n'
                'sys.exit(1)\n'
            )
        os.chmod(gh_path, 0o755)
        ps.write_skipped_markers(skipped_dir, ['gba-hle-x86-64-v3'])
        env = {**os.environ, 'PATH': bin_dir + ':' + os.environ['PATH'], 'FAKE_REL': os.path.join(self.dir, 'releases')}
        subprocess.run(['bash', os.path.join(HERE, 'plan-publish.sh'), SHA1, set_dir, skipped_dir],
                       cwd=work_dir, env=env, check=True, capture_output=True)
        self.assertEqual(ps.parse_skips(os.path.join(rel_dir, 'skips.tsv')), {'gba-hle-x86-64-v3': 1})


if __name__ == '__main__':
    unittest.main()
