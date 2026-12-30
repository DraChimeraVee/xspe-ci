#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""run-tree.py --part K --out FILE [--build DIR]: part K of $LIST's tree tests, in the configured build tree DIR (build, made by tree.sh).
run-tree.py --keep MINUTES [--build DIR]: builds all that the tests of the tree read, but for those that tests-not-there names, and then runs
the searches that they begin with (their fixtures' setups), no longer than MINUTES: the next one goes on where this one stopped, since each
search is kept as it ends. Exit 0 all of them ran, 3 the time was over, 1 one did not pass.

$LIST is run-list.py's (base64 of xz of json) with "tree": {"timeout": seconds, "parts": [[name...]...]}. The tests run through the tree's own
tools/ci/run-tests.py: its map says what each one needs built, its ctest runs them with their fixtures. What cannot be built holds back only
the tests that need it (ninja -k 0). FILE is run-list.py's result, with "skip" as one more state; the words are ctest's output, or the reason, and
the output is a golden test's that differs.
"reads": 1 beside "parts" also writes reads-K.json: {test: what it reads that is built}, for whoever deals the tests out."""
import argparse, base64, importlib.util, json, lzma, os, re, signal, subprocess, sys, time, types
import xml.etree.ElementTree as ET

ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
ap.add_argument('--part', type=int)
ap.add_argument('--out')
ap.add_argument('--keep', type=int, metavar='MINUTES')
ap.add_argument('--build', default='build')
a = ap.parse_args()
if (a.keep is None) == (a.part is None) or (a.part is None) != (a.out is None):
    ap.error('either --keep MINUTES, or --part K and --out FILE')
HERE, n = os.path.dirname(os.path.realpath(__file__)), os.cpu_count()
spec = importlib.util.spec_from_file_location('run_tests', os.path.abspath('tools/ci/run-tests.py'))
rt = importlib.util.module_from_spec(spec)
sys.dont_write_bytecode = True
spec.loader.exec_module(rt)
for k in ('DISPLAY', 'WAYLAND_DISPLAY'):
    os.environ.pop(k, None)
tree = rt.Tree(a.build)


def whole(path, most=16 << 20):
    """the output in PATH, which becomes a golden file: whole, or, past MOST letters, cut with a last line that says so"""
    said = open(path, errors='replace').read()
    return said if len(said) <= most else '%s\nrun-tree.py: cut here, at %d of %d letters\n' % (said[:most], most, len(said))


def build(names):
    """what the tests NAMES read, made; the steps that took longest said. -> seconds"""
    t, targets = time.time(), rt.targets_for(tree, names) if names else []
    print('%d tests; mapped in %.0f s; targets: %s' % (len(names), time.time() - t, ' '.join(targets) or 'none'), flush=True)
    if targets:
        r = subprocess.run(['ninja', '-C', tree.build, '-k', '0', *targets], capture_output=True, text=True, errors='replace')
        if r.returncode:
            print('\n'.join(l for l in r.stdout.splitlines() if not l.startswith('['))[-6000:])
    print('built in %.0f s' % (time.time() - t), flush=True)
    steps, log = {}, os.path.join(tree.build, '.ninja_log')
    for l in open(log).read().splitlines()[1:] if os.path.isfile(log) else []:
        start, end, _, out, _ = l.split('\t')
        steps[(int(start), int(end))] = out
    for (start, end), out in sorted(steps.items(), key=lambda x: x[0][0] - x[0][1])[:25]:
        print('  %7.1f s from %6.1f  %s' % ((end - start) / 1000, start / 1000, out))
    return time.time() - t


if a.keep is not None:
    rules = [re.compile(l.split(' ')[0]) for l in open(os.path.join(HERE, 'tests-not-there')) if l.strip() and l[0] != '#']
    props = {x: p for x, p in tree.props().items() if not any(r.fullmatch(x) for r in rules)}
    build(sorted(props))
    fixtures = {f for p in props.values() for f in p.get('FIXTURES_REQUIRED') or []} - set(rt.at.GATE_FIXTURES)
    setups = sorted(x for x, p in props.items() if fixtures & set(p.get('FIXTURES_SETUP') or []))
    print('%d setups, for %d minutes at most' % (len(setups), a.keep), flush=True)
    t = time.time()
    run = subprocess.Popen([tree.ctest, '--test-dir', tree.build, '-R', rt.at.ctest_regex(setups), '-j', str(n), '--timeout', '14400',
                            '--output-on-failure'], start_new_session=True)
    try:
        code = 1 if run.wait(a.keep * 60) else 0
    except subprocess.TimeoutExpired:
        os.killpg(run.pid, signal.SIGTERM)
        run.wait()
        code = 3
    print('the setups: %s after %.0f s' % (('all ran', 'not all passed', '', 'the time was over')[code], time.time() - t))
    sys.exit(code)

job = json.loads(lzma.decompress(base64.b64decode(os.environ['LIST'])))['tree']
names, t0, have = sorted(job['parts'][a.part]), time.time(), set(tree.props())
res = {x: ['skip', 0.0, 'not registered in the tree there', ''] for x in names if x not in have}
names = [x for x in names if x in have]
built = build(names)
opts = types.SimpleNamespace(jobs=n, pass_jobs=True, pass_build=True, timeout=job['timeout'])
states = rt.run(tree, names, opts, []) if names else {}
if names:
    rt.report(tree, names, states)
secs, said = {}, {}
folder = os.path.join(tree.build, 'Testing', 'run-tests')
for f in sorted(os.listdir(folder)) if names else []:
    for c in ET.parse(os.path.join(folder, f)).getroot().iter('testcase') if f.endswith('.xml') else []:
        x = c.get('name')
        secs[x] = max(secs.get(x, 0.0), float(c.get('time') or 0))
        fail = c.find('failure')
        said[x] = (((fail.get('message') or '') + '\n') if fail is not None else '') + (c.findtext('system-out') or '')
for x in names:
    state, why = states[x]
    why = ' '.join(why) if isinstance(why, list) else why
    if state == rt.BLOCKED:
        res[x] = ['fail', 0.0, 'not run, its fixture\'s setup did not pass: ' + why, '']
    elif state == rt.PASS:
        res[x] = ['pass', secs.get(x, 0.0), '', '']
    elif state == rt.SKIP:
        res[x] = ['skip', secs.get(x, 0.0), (why + '\n' + said.get(x, ''))[-600:], '']
    else:
        words = (why + '\n' + said.get(x, '')).strip()
        got = re.search(r'^\s*got: (/\S+)$', words, re.M)  # goldcmp.cmake's word for the output that is not the golden's
        got = whole(got[1]) if got and os.path.isfile(got[1]) else ''
        res[x] = ['timeout' if words.startswith('Timeout') else 'fail', secs.get(x, 0.0), words[-3500:], got]
extra = {x: secs.get(x, 0.0) for x in states if x not in res}  # the fixtures' setups, which nobody named
cpu = next((l.split(':', 1)[1].strip() for l in open('/proc/cpuinfo') if l.startswith('model name')), '?')
json.dump({'cpu': cpu, 'cpus': n, 'tests': res, 'setups': extra, 'built': built}, open(a.out, 'w'))
if job.get('reads'):
    r = rt.at.Reads(tree.build)
    r.load()
    json.dump({x: sorted(r.tests[x]['built_outs']) for x in r.tests}, open('reads-%d.json' % a.part, 'w'))
count = {s: sum(r[0] == s for r in res.values()) for s in ('pass', 'fail', 'timeout', 'skip')}
line = 'tree part %d: %d tests, %s; built in %.0f s, all in %.0f s; %s' % (
    a.part, len(res), ', '.join('%d %s' % (v, k) for k, v in count.items() if v), built, time.time() - t0, cpu)
print(line)
if os.environ.get('GITHUB_STEP_SUMMARY'):
    open(os.environ['GITHUB_STEP_SUMMARY'], 'a').write(line + '\n')
