#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""run-list.py --part K --out FILE [--src DIR] [--ctil BIN]: part K of $LIST, golden tests of the xspe tree DIR (here) with BIN (ctil-bin/ctil).

$LIST is base64 of xz of json: {"files": [path...], "tests": {name: [options, mode, ranges, expected, got, seconds, wide]}, "parts": [[N...]...]}, the
Nth of the tests (or its name).
Paths are the tree's own; "@S@" in an option is the tree. RANGES are [first, last] of "files": what ctil reads, in order. Each test is what xspe
registers: `cmake -DCTIL=... -P tests/golden.cmake`, which compares. As many at once as there are CPUs; a WIDE one (a search over ctil's workers)
first and alone, with a worker for each CPU.

FILE: {"cpu": model, "cpus": N, "tests": {name: [pass|fail|timeout, seconds, words, output]}}; words and output (what ctil said, when it is not
the golden's) only for a test that did not pass. Exit 0 when every test ran, whatever became of it: the caller judges."""
import argparse, base64, concurrent.futures, difflib, json, lzma, os, subprocess, sys, tempfile, time

ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
ap.add_argument('--part', type=int, required=True)
ap.add_argument('--out', required=True)
ap.add_argument('--src', default=os.getcwd())
ap.add_argument('--ctil', default='ctil-bin/ctil')
a = ap.parse_args()
src, ctil, n = os.path.abspath(a.src), os.path.abspath(a.ctil), os.cpu_count()
job = json.loads(lzma.decompress(base64.b64decode(os.environ['LIST'])))
every = list(job['tests'])
names = [every[i] if isinstance(i, int) else i for i in job['parts'][a.part]]
BIN = tempfile.mkdtemp(prefix='golden-')
os.makedirs(os.path.join(BIN, 'tests', 'golden'))


def one(name):
    opts, mode, ranges, expected, got, seconds, wide = job['tests'][name]
    out, skip = [], False
    for w in opts:
        out.append(str(n) if skip and wide else w.replace('@S@', src))  # any other test's own count is part of what it tests
        skip = w == '--workers'
    rsp = os.path.join(BIN, name + '.opts')
    with open(rsp, 'w') as f:
        f.writelines('"%s"\n' % w.replace('"', '"\'"\'"') for w in out)
    files = [os.path.join(src, job['files'][i]) for x, y in ranges for i in range(x, y + 1)]
    want = os.path.join(src, expected)
    cmd = ['cmake', '-DCTIL=' + ctil, '-DRUN_CACHE=OFF', '-DCTIL_OPTS=@' + rsp, '-DMODE=' + mode, '-DINPUT=' + ';'.join(files),
           '-DEXPECTED=' + want, '-DGOT=' + got, '-DACCEPT=OFF', '-DSRC=' + src, '-DBIN=' + BIN, '-P', os.path.join(src, 'tests/golden.cmake')]
    t = time.time()
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, errors='replace', timeout=seconds, cwd=BIN)
    except subprocess.TimeoutExpired:
        return name, ['timeout', time.time() - t, 'past %d s' % seconds, '']
    if r.returncode == 0:
        return name, ['pass', time.time() - t, '', '']
    said = os.path.join(BIN, 'tests', 'golden', got + '.got')
    said = open(said, errors='replace').read() if os.path.isfile(said) else ''
    gold = open(want, errors='replace').read() if os.path.isfile(want) else ''
    diff = ''.join(list(difflib.unified_diff(gold.splitlines(True), said.splitlines(True), 'golden', 'github', n=0))[:60]) if said else ''
    return name, ['fail', time.time() - t, diff + (r.stdout + r.stderr)[-3000:], said[:16 << 20]]


res = {}
wide = [x for x in names if job['tests'][x][6]]
for lanes, group in ((1, wide), (n, [x for x in names if x not in wide])):
    with concurrent.futures.ThreadPoolExecutor(lanes) as ex:
        for name, r in ex.map(one, group):
            res[name] = r
            print('%-7s %8.2f s  %s' % (r[0], r[1], name), flush=True)
            if r[0] != 'pass':
                print('\n'.join('    ' + l for l in r[2].splitlines()[:30]), flush=True)
cpu = next((l.split(':', 1)[1].strip() for l in open('/proc/cpuinfo') if l.startswith('model name')), '?')
json.dump({'cpu': cpu, 'cpus': n, 'tests': res}, open(a.out, 'w'))
bad = [x for x in res if res[x][0] != 'pass']
line = 'part %d: %d tests, %d pass, %d not%s; %s' % (a.part, len(res), len(res) - len(bad), len(bad), (': ' + ' '.join(bad)) if bad else '', cpu)
print(line)
if os.environ.get('GITHUB_STEP_SUMMARY'):
    open(os.environ['GITHUB_STEP_SUMMARY'], 'a').write(line + '\n')
sys.exit(0)
