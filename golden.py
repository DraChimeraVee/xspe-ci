#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""golden.py -R REGEX [--part K/N] [--machine M]: the golden tests of the xspe tree in this folder whose name matches, with ctil-bin/ctil.

The tree is configured for machine M (ps3), not built: ctest says which tests there are, and those run that are ctil on the tree's own files. A test that
needs more (a kit, a card, a generated file) is named and does not run. Part K (0 is the first) of N takes each Nth. Exit 0 when all that ran passed, 1 when one did
not, 2 when nothing could run."""
import argparse, json, os, re, shutil, subprocess, sys, time

ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
ap.add_argument('-R', dest='regex', required=True)
ap.add_argument('--part', default='0/1')
ap.add_argument('--machine', default='ps3')
ap.add_argument('--ctil', default='ctil-bin/ctil')
a = ap.parse_args()
src, k, n, began = os.getcwd(), *map(int, a.part.split('/')), time.time()
build = os.path.join(os.environ.get('RUNNER_TEMP', '/tmp'), 'golden-build')
own = build + '/tools/ctil/ctil'
# a test with another property hangs on something else. The fixtures and the order are of a tree that is built: ctil is there already
ALONE = {'WORKING_DIRECTORY', 'DEPENDS', 'ENVIRONMENT', 'FIXTURES_REQUIRED', 'FIXTURES_SETUP', 'LABELS', 'TIMEOUT', 'PROCESSORS'}

r = subprocess.run(['cmake', '-S', src, '-B', build, '-G', 'Ninja', '-DCMAKE_BUILD_TYPE=Release', '-DCMAKE_C_COMPILER=clang-18', '-DXSPE_MACHINE=' + a.machine, '-DXSPE_ENABLE_TESTING=ON',
                    '-DXSPE_VK_LIMITS=spec', '-DXSPE_WITH_SDL3=OFF', '-DXSPE_NATIVE_CFLAGS=-march=x86-64-v3;-mtune=generic', '-DXSPE_CTIL_GPU_BACKENDS=none'],
                   stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
if r.returncode:
    sys.exit('golden: the tree does not configure:\n' + r.stdout[-3000:])
shutil.copy(a.ctil, own)
every = json.loads(subprocess.run(['ctest', '--test-dir', build, '--show-only=json-v1', '-R', a.regex, '-FA', '.*'], stdout=subprocess.PIPE, check=True).stdout)['tests']


def arg(command, key):
    return next((w[len(key) + 3:] for w in command if w.startswith('-D%s=' % key)), '')


def why_not(test):
    """'' when ctil and the tree are all that TEST needs"""
    c = test.get('command') or []
    if not any(w.endswith('/tests/golden.cmake') for w in c) or arg(c, 'CTIL') != own:
        return 'more than ctil'
    if arg(c, 'MODE').split() not in (['--eval'], ['--read']):
        return 'ctil ' + arg(c, 'MODE')
    more = [p['name'] for p in test.get('properties', []) if p['name'] not in ALONE]
    if more:
        return more[0]
    if any(not f.startswith(src + '/') for f in arg(c, 'INPUT').split(';')):
        return 'a generated file'
    options = arg(c, 'CTIL_OPTS').lstrip('@')
    for w in open(options).read().split() if options else []:
        v = w.strip('"').split('=', 1)[-1]
        if v.startswith('/') and not v.startswith(src + '/') and 'search-cache=' not in w:
            return 'a file outside the tree'
    return ''


lack = {t['name']: why_not(t) for t in every}
can = sorted(t for t, why in lack.items() if not why)
lack = {t: why for t, why in lack.items() if why}
mine = can[k::n]
print('golden: %d tests match, %d can run here, %d in part %d of %d; configured in %.0f s' % (len(every), len(can), len(mine), k + 1, n, time.time() - began))
if lack and k == 0:
    print('NOT RUN, they need more than ctil and the tree: ' + ', '.join('%s (%s)' % x for x in sorted(lack.items())[:60]) + (', ...' if len(lack) > 60 else ''))
sys.stdout.flush()
if not mine:
    sys.exit(0 if can else 2)
with open(build + '/mine.txt', 'w') as f:
    f.write('\n'.join(mine) + '\n')
r = subprocess.run(['ctest', '--test-dir', build, '--tests-from-file', build + '/mine.txt', '-j', str(os.cpu_count()), '--output-on-failure', '-FA', '.*', '--no-tests=error'],
                   stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors='replace')
lines = r.stdout.splitlines()
print('\n'.join(l for l in lines if not re.search(r'^ *Start |  Passed +[\d.]+ sec$', l)))
sys.exit(1 if r.returncode else 0)
