#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""test-plan-reads.py: unit tests for 3-column reads.tsv emission, 2/3-column parsing, and buildmodel/hostcpu inputs."""
import hashlib, importlib.util, io, json, os, re, shutil, subprocess, sys, tempfile, unittest

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.realpath(__file__))
spec = importlib.util.spec_from_file_location('plan_reads', os.path.join(HERE, 'plan-reads.py'))
pr = importlib.util.module_from_spec(spec)
spec.loader.exec_module(pr)

LINE_RE = re.compile(r'^[a-z0-9-]+\t(# [0-9a-f]{40}|[^<\t]+\t[0-9a-f]{64})$')


def sha256_bytes(data):
    return hashlib.sha256(data).hexdigest()


class PlanReadsTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix='plan-reads-')
        self.addCleanup(shutil.rmtree, self.dir)
        pr.table.cache_clear()
        pr.changed.cache_clear()
        pr.here.cache_clear()

    def make_repo(self):
        src = os.path.join(self.dir, 'xspe')
        os.makedirs(src)

        def git(*args):
            return subprocess.run(
                ['git', '-C', src, '-c', 'user.name=t', '-c', 'user.email=t@localhost',
                 '-c', 'commit.gpgsign=false', *args],
                check=True, capture_output=True, text=True).stdout.strip()

        files = {
            'src/isel/files.cmake': b'# isel\n',
            'src/sys/gba/machine.cmake': b'# gba\n',
            'src/isel/x86.lisp': b'(defun tile () 1)\n',
            'cmake/buildmodel.cmake': b'# buildmodel\n',
            'cmake/hostcpu.c': b'int hostcpu(void) { return 0; }\n',
        }
        for i in range(25):
            files['tools/ctil/f%02d.c' % i] = ('int f%d = %d;\n' % (i, i)).encode()
        for rel, body in files.items():
            full = os.path.join(src, rel)
            os.makedirs(os.path.dirname(full), exist_ok=True)
            with open(full, 'wb') as fp:
                fp.write(body)
        git('init', '-q')
        git('add', '.')
        git('commit', '-qm', 'init')
        c1 = git('rev-parse', 'HEAD')
        return src, git, files, c1

    def test_lines_emits_sha256_and_model_inputs(self):
        src, _, files, _ = self.make_repo()
        build = os.path.join(self.dir, 'build')
        os.makedirs(os.path.join(build, 'gen'))
        with open(os.path.join(build, 'CMakeCache.txt'), 'w') as fp:
            fp.write('CMAKE_HOME_DIRECTORY:PATH=%s\nXSPE_MACHINE:STRING=gba\n' % src)
        with open(os.path.join(build, 'gen', 'pair.bulk'), 'w') as fp:
            fp.write('%s/src/isel/x86.lisp\n' % src)
        with open(os.path.join(build, 'build.ninja'), 'w') as fp:
            fp.write('')

        ctil_inputs = '\n'.join(os.path.join(src, 'tools/ctil/f%02d.c' % i) for i in range(25)) + '\n'
        real_out = pr.out
        pr.out = lambda *a: ctil_inputs if a[:1] == ('ninja',) else real_out(*a)
        self.addCleanup(setattr, pr, 'out', real_out)

        got = pr.lines(build)
        parsed = dict(line.split('\t') for line in got)
        self.assertIn('cmake/buildmodel.cmake', parsed)
        self.assertIn('cmake/hostcpu.c', parsed)
        self.assertIn('src/isel/x86.lisp', parsed)
        self.assertIn('src/isel/files.cmake', parsed)
        self.assertIn('src/sys/gba/machine.cmake', parsed)
        for rel, digest in parsed.items():
            self.assertRegex(digest, r'^[0-9a-f]{64}$')
            self.assertEqual(digest, sha256_bytes(files[rel]))

        # Empty search text (# searches 0) still emits says + model files with sha256
        open(os.path.join(build, 'gen', 'pair.bulk'), 'w').close()
        got_empty = dict(line.split('\t') for line in pr.lines(build))
        self.assertEqual(set(got_empty), {
            'cmake/buildmodel.cmake', 'cmake/hostcpu.c', 'src/isel/files.cmake', 'src/sys/gba/machine.cmake',
        })

    def test_parse_two_and_three_column_reads_tsv(self):
        reads = os.path.join(self.dir, 'reads.tsv')
        c1, c2 = 'a' * 40, 'b' * 40
        h1, h2 = '1' * 64, '2' * 64
        with open(reads, 'w') as fp:
            fp.write(
                'legacy-hle-x86-64-v3\t# %s\n'
                'legacy-hle-x86-64-v3\tsrc/isel/files.cmake\n'
                'legacy-hle-x86-64-v3\tsrc/isel/x86.lisp\n'
                'modern-hle-x86-64-v3\t# %s\n'
                'modern-hle-x86-64-v3\tsrc/isel/files.cmake\t%s\n'
                'modern-hle-x86-64-v3\tcmake/buildmodel.cmake\t%s\n'
                % (c1, c2, h1, h2)
            )
        parsed = pr.entries(reads)
        self.assertEqual(parsed['legacy-hle-x86-64-v3']['commit'], c1)
        self.assertEqual(parsed['legacy-hle-x86-64-v3']['files'], {'src/isel/files.cmake': None, 'src/isel/x86.lisp': None})
        self.assertEqual(parsed['modern-hle-x86-64-v3']['commit'], c2)
        self.assertEqual(parsed['modern-hle-x86-64-v3']['files'], {'src/isel/files.cmake': h1, 'cmake/buildmodel.cmake': h2})
        self.assertEqual(pr.table(reads)['modern-hle-x86-64-v3'], {'# ' + c2, 'src/isel/files.cmake', 'cmake/buildmodel.cmake'})

        with self.assertRaises(ValueError):
            pr.parse_line('only-one-column\n')
        with self.assertRaises(ValueError):
            pr.parse_line('a\tb\tc\td\n')

    def test_reached_and_jobs_with_both_formats(self):
        src, git, _, c1 = self.make_repo()
        with open(os.path.join(src, 'cmake', 'buildmodel.cmake'), 'w') as fp:
            fp.write('# changed\n')
        git('add', 'cmake/buildmodel.cmake')
        git('commit', '-qm', 'update buildmodel')
        c2 = git('rev-parse', 'HEAD')

        reads = os.path.join(self.dir, 'reads.tsv')
        with open(reads, 'w') as fp:
            # legacy 2-col: does not read buildmodel -> stays at c1
            fp.write('ps1-hle-x86-64-v3\t# %s\n' % c1)
            fp.write('ps1-hle-x86-64-v3\tsrc/isel/files.cmake\n')
            # 3-col: reads buildmodel -> reached at c2
            fp.write('gba-hle-x86-64-v3\t# %s\n' % c1)
            fp.write('gba-hle-x86-64-v3\tcmake/buildmodel.cmake\t%s\n' % ('0' * 64))

        cwd = os.getcwd()
        os.chdir(src)
        self.addCleanup(os.chdir, cwd)

        # reached on gba -> exit 10
        with self.assertRaises(SystemExit) as cm:
            pr.main(['reached', reads, 'gba-*-x86-64-v3', c1, c2])
        self.assertEqual(cm.exception.code, 10)

        # reached on ps1 -> exit 0
        with self.assertRaises(SystemExit) as cm:
            pr.main(['reached', reads, 'ps1-*-x86-64-v3', c1, c2])
        self.assertEqual(cm.exception.code, 0)

        # jobs filters out ps1 (unchanged), keeps gba (buildmodel changed)
        matrix = {'include': [
            {'machine': 'ps1', 'mode': '', 'cpu': 'x86-64-v3'},
            {'machine': 'gba', 'mode': '', 'cpu': 'x86-64-v3'},
        ]}
        old_stdin, old_stdout = sys.stdin, sys.stdout
        sys.stdin, sys.stdout = io.StringIO(json.dumps(matrix)), io.StringIO()
        try:
            pr.main(['jobs', reads, c2])
            out = json.loads(sys.stdout.getvalue())
        finally:
            sys.stdin, sys.stdout = old_stdin, old_stdout
        self.assertEqual(out['include'], [{'machine': 'gba', 'mode': '', 'cpu': 'x86-64-v3'}])

    def test_publish_emits_three_column_reads_tsv_matching_planset_cmake(self):
        src, _, files, sha = self.make_repo()
        build = os.path.join(self.dir, 'build')
        os.makedirs(os.path.join(build, 'gen'))
        with open(os.path.join(build, 'CMakeCache.txt'), 'w') as fp:
            fp.write('CMAKE_HOME_DIRECTORY:PATH=%s\nXSPE_MACHINE:STRING=gba\n' % src)
        open(os.path.join(build, 'gen', 'pair.bulk'), 'w').close()
        with open(os.path.join(build, 'build.ninja'), 'w') as fp:
            fp.write('')

        # Emit plan-reads via plan-reads.py list
        plan_reads = pr.lines(build)
        kept_dir = os.path.join(self.dir, 'kept')
        set_dir = os.path.join(self.dir, 'set')
        os.makedirs(kept_dir)
        with open(os.path.join(kept_dir, 'a.lisp'), 'w') as fp:
            fp.write('((x))\n')
        subprocess.run(
            [sys.executable, os.path.join(HERE, 'plan-set.py'), kept_dir, set_dir, 'gba-hle-x86-64-v3',
             'commit=' + sha, *['read=' + line for line in plan_reads], 'seconds=1'],
            check=True, capture_output=True)

        bin_dir = os.path.join(self.dir, 'bin')
        rel_dir = os.path.join(self.dir, 'releases')
        ps_dir = os.path.join(rel_dir, 'plan-sets')
        work_dir = os.path.join(self.dir, 'work')
        os.makedirs(bin_dir)
        os.makedirs(ps_dir)
        os.makedirs(work_dir)
        # Seed legacy 2-column entry for another kit
        with open(os.path.join(ps_dir, 'reads.tsv'), 'w') as fp:
            fp.write('old-hle-x86-64-v3\t# %s\nold-hle-x86-64-v3\tsrc/isel/files.cmake\n' % ('c' * 40))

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
                '    p, o = args[args.index("-p") + 1], args[args.index("-O") + 1]\n'
                '    src = os.path.join(rel, args[2], p)\n'
                '    if not os.path.exists(src):\n'
                '        sys.exit(1)\n'
                '    shutil.copyfile(src, o)\n'
                '    sys.exit(0)\n'
                'if args[:2] == ["release", "upload"]:\n'
                '    dst = os.path.join(rel, args[2])\n'
                '    os.makedirs(dst, exist_ok=True)\n'
                '    for f in args[3:]:\n'
                '        if f != "--clobber":\n'
                '            shutil.copyfile(f, os.path.join(dst, os.path.basename(f)))\n'
                '    sys.exit(0)\n'
                'sys.exit(1)\n'
            )
        os.chmod(gh_path, 0o755)
        env = {**os.environ, 'PATH': bin_dir + ':' + os.environ['PATH'], 'FAKE_REL': rel_dir}
        subprocess.run(['bash', os.path.join(HERE, 'plan-publish.sh'), sha, set_dir],
                       cwd=work_dir, env=env, check=True, capture_output=True)

        published = os.path.join(ps_dir, 'reads.tsv')
        parsed = pr.entries(published)
        self.assertIn('old-hle-x86-64-v3', parsed)
        self.assertEqual(parsed['gba-hle-x86-64-v3']['commit'], sha)
        self.assertEqual(
            parsed['gba-hle-x86-64-v3']['files']['cmake/buildmodel.cmake'],
            sha256_bytes(files['cmake/buildmodel.cmake']))
        self.assertEqual(
            parsed['gba-hle-x86-64-v3']['files']['cmake/hostcpu.c'],
            sha256_bytes(files['cmake/hostcpu.c']))
        with open(published) as fp:
            for line in fp:
                if line.startswith('gba-hle-x86-64-v3\t'):
                    self.assertRegex(line.rstrip('\n'), LINE_RE)


if __name__ == '__main__':
    unittest.main()
