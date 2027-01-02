#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""nightly.py MODE: the tests of one machine of scarletnx/xspe each night, and the red ones kept in one comment on issue 4338.

  nightly.py --plan   --src XSPE --agent-tools DIR --out plan.json [--machine M] [--names "A B"]
        in a configured build tree (XSPE/build): tonight's machine, its tests dealt into parts for tests.yml, what is left out and why.
  nightly.py --newly  --plan-file plan.json --results DIR [--state state.json]
        prints how many tests are newly red since this machine's last night, those whose first red commit needs a search.
  nightly.py --report --plan-file plan.json --results DIR [--state state.json] --src XSPE --run URL --out DIR [--probes N] [--minutes N]
        reads each part's JSON, searches the first red commit of what is newly red, writes DIR/comment.md and DIR/state.json.
  nightly.py --post   [--repo OWNER/NAME] [--run ID] [--file comment.md] [--issue 4338]
        on a person's machine, with gh logged in: puts the comment of the last nightly run on the issue, or edits the one that is there.

The verdicts come from the JSONs only. A JSON that is missing or cannot be read is an error that the comment names, never a pass. A test that
skipped has not passed. Only the standard library; --plan also reads agent-tools' github-tests.py, which deals the tests out."""
import argparse, base64, datetime, difflib, glob, importlib.util, io, json, lzma, os, re, subprocess, sys, time, types, zipfile

HERE = os.path.dirname(os.path.realpath(__file__))
MARKER = '<!-- xspe-ci nightly reds: nightly.py writes this comment and edits it -->'
ISSUE_REPO = 'scarletnx/xspe'
ISSUE = 4338
CI_REPO = 'DraChimeraVee/xspe-ci'
PARTS = 15      # at most, the workflow tests.yml runs five of them at once
TIMEOUT = 2400  # seconds, of one test
LIMIT = 65000   # letters of a comment
# Non-PC kits built and linked daily on main (nightly-kit.sh), without running them.
KITS = (
    {'name': 'horizon-nx', 'platform': 'horizon', 'machine': 'nx', 'runner': 'ubuntu-24.04-arm'},
    {'name': 'lv2-n64', 'platform': 'lv2', 'machine': 'n64', 'runner': 'ubuntu-24.04'},
    {'name': 'android-n64', 'platform': 'android', 'machine': 'n64', 'runner': 'ubuntu-24.04'},
)


def kits_matrix(asked=''):
    """matrix entries for the daily non-PC kit link checks; empty: all, 'none': skip"""
    words = asked.split()
    if not words:
        return [dict(k) for k in KITS]
    if words == ['none']:
        return []
    by_name = {k['name']: k for k in KITS}
    bad = [w for w in words if w not in by_name]
    if bad:
        sys.exit('nightly: unknown kit(s) %s (known: %s, or none)' % (' '.join(bad), ' '.join(by_name)))
    seen, out = set(), []
    for w in words:
        if w not in seen:
            seen.add(w)
            out.append(dict(by_name[w]))
    return out


def lines_in(name):
    with open(os.path.join(HERE, name)) as f:
        return f.read().splitlines()


def rules(name):
    """[(regex, reason)] of the file NAME here: a line "REGEX REASON" each"""
    out = []
    for line in lines_in(name):
        if line.strip() and not line.startswith('#'):
            rx, _, why = line.strip().partition(' ')
            out.append((re.compile(rx), why.strip()))
    return out


def load(path):
    with open(path) as f:
        return json.load(f)


def ruled(table, name):
    return next((why for rx, why in table if rx.fullmatch(name)), None)


def machines():
    return [l.strip() for l in lines_in('nightly-machines.txt') if l.strip() and not l.startswith('#')]


def turn(date, every):
    """(tonight's machine, the next one) on DATE: the date alone says it"""
    k = date.toordinal()
    return every[k % len(every)], every[(k + 1) % len(every)]


def pack(names_of_parts):
    job = {'files': [], 'tests': {}, 'parts': [], 'tree': {'timeout': TIMEOUT, 'parts': names_of_parts}}
    return base64.b64encode(lzma.compress(json.dumps(job, separators=(',', ':')).encode(), preset=9)).decode()


def git(src, *args):
    return subprocess.run(['git', '-C', src, *args], capture_output=True, text=True, check=True).stdout.strip()


# ---------------------------------------------------------------- the plan

def plan(a):
    spec = importlib.util.spec_from_file_location('github_tests', os.path.join(a.agent_tools, 'tools', 'github-tests.py'))
    gt = importlib.util.module_from_spec(spec)
    sys.dont_write_bytecode = True
    spec.loader.exec_module(gt)
    began = time.time()
    date = datetime.datetime.now(datetime.timezone.utc).date()
    every = machines()
    machine, after = turn(date, every)
    if a.machine and a.machine != machine:
        machine, after = a.machine, turn(date, every)[0]
    said = subprocess.run(['ctest', '--test-dir', os.path.join(a.src, 'build'), '--show-only=json-v1'],
                          capture_output=True, text=True, check=True).stdout
    tests = {t['name']: t for t in json.loads(said)['tests']}
    asked = a.names.split() if a.names else sorted(tests)
    away, not_there = rules('tests-not-there'), {}
    for n in asked:
        why = ruled(away, n) if n in tests else 'the tree has no such test'
        if why:
            not_there[n] = why
    names = [n for n in asked if n not in not_there]
    if not names:
        sys.exit('nightly: no test to run of %d asked for %s' % (len(asked), machine))
    parts = gt.deal_trees(names, tests, {}, PARTS)
    kits = kits_matrix(a.kits)
    out = {'machine': machine, 'next': after, 'date': date.isoformat(), 'began': began, 'sha': git(a.src, 'rev-parse', 'HEAD'),
           'listed': len(tests), 'whole': not a.names, 'parts': parts, 'not_there': not_there, 'kits': [k['name'] for k in kits]}
    with open(a.out, 'w') as f:
        json.dump(out, f)
    output(machine=machine, sha=out['sha'], list=pack(parts), trees=json.dumps(list(range(len(parts)))), kits=json.dumps(kits))
    print('nightly: %s at %s: %d tests in %d parts, %d left out, %d kits' % (machine, out['sha'][:12], len(names), len(parts), len(not_there), len(kits)))


def output(**values):
    path = os.environ.get('GITHUB_OUTPUT')
    if path:
        with open(path, 'a') as f:
            f.writelines('%s=%s\n' % kv for kv in values.items())


# ---------------------------------------------------------------- the verdicts

def read_results(planned, folder):
    """({name: (verdict, seconds, words, output)}, [errors], [names without a verdict]) of the parts PLANNED, from the JSONs under FOLDER"""
    found = {os.path.basename(p): p for p in glob.glob(os.path.join(folder, '**', 'result-tree-*.json'), recursive=True)}
    results, errors, lost = {}, [], []
    for k, names in enumerate(planned):
        name, got = 'result-tree-%d.json' % k, {}
        if name not in found:
            errors.append('part %d of %d is missing: no %s, %d tests have no verdict' % (k, len(planned), name, len(names)))
        else:
            try:
                got = load(found[name])['tests']
                for n, r in got.items():
                    if r[0] not in ('pass', 'fail', 'timeout', 'skip') or len(r) < 3:
                        raise ValueError('%s has the verdict %r' % (n, r[0]))
            except (OSError, ValueError, LookupError, TypeError, AttributeError) as e:
                errors.append('part %d of %d cannot be read (%s: %s), %d tests have no verdict' % (
                    k, len(planned), type(e).__name__, str(e)[:120], len(names)))
                got = {}
            else:
                short = [n for n in names if n not in got]
                if short:
                    errors.append('part %d of %d has no verdict for %d of its tests: %s' % (k, len(planned), len(short), some(short, 8)))
        for n in names:
            if n in got:
                r = got[n]
                results[n] = (r[0], r[1], r[2], r[3] if len(r) > 3 else '')
            else:
                lost.append(n)
    return results, errors, lost


def read_kits(planned, folder):
    """({name: result_dict}, [errors]) of the planned non-PC kits from kit-*.json under FOLDER"""
    if not planned or not folder:
        return {}, []
    found = {os.path.basename(p): p for p in glob.glob(os.path.join(folder, '**', 'kit-*.json'), recursive=True)}
    results, errors = {}, []
    for name in planned:
        fname = 'kit-%s.json' % name
        if fname not in found:
            errors.append('kit %s is missing: no %s' % (name, fname))
            continue
        try:
            got = load(found[fname])
            if not isinstance(got, dict) or not isinstance(got.get('ok'), bool) or got.get('name') != name:
                raise ValueError('bad kit result shape for %s' % name)
        except (OSError, ValueError, LookupError, TypeError, AttributeError) as e:
            errors.append('kit %s cannot be read (%s: %s)' % (name, type(e).__name__, str(e)[:120]))
        else:
            results[name] = got
    return results, errors


def load_state(path):
    """the state of the last night that wrote one; no PATH or no file: the first night. A file that cannot be read stops everything"""
    if not path or not os.path.exists(path):
        return {'version': 1, 'machines': {}}
    state = load(path)
    if state.get('version') != 1:
        sys.exit('nightly: %s has the version %r, this script reads 1' % (path, state.get('version')))
    return state


def newly_red(results, before, only_there):
    """the tests red now that were not red at this machine's last night; none on its first one"""
    if before is None:
        return []
    return sorted(n for n, r in results.items() if r[0] in ('fail', 'timeout') and n not in before['red'] and ruled(only_there, n) is None)


def plain(line):
    line = re.sub(r'/home/runner/work/[^/]+/[^/]+/', '', line.strip()).replace('`', "'").replace('|', '\\|')
    line = re.sub(r'^ctil: \S+:\d+: ', '', line)
    return line if len(line) <= 90 else line[:87] + '...'


def lines_of(x):
    return '1 line' if len(x) == 1 else '%d lines' % len(x)


def differs(name, result, src):
    """one sentence on what differs, from the reason and the output in the part's JSON and the golden file in SRC"""
    verdict, _, words, out = result
    if verdict == 'timeout':
        return 'ran past %d s' % TIMEOUT
    gold = re.search(r'output differs from\s+(\S+?\.\w+)\b', words)  # CMake wraps its message: the path may be on the next line
    if gold and out:
        path = gold[1]
        at = path.find('/tests/')
        if src and at >= 0:
            path = os.path.join(src, path[at + 1:])
        try:
            with open(path, errors='replace') as f:
                want = f.read().splitlines()
        except OSError:
            want = None
        if want is not None:
            got = out.splitlines()
            gone, new = [], []
            for tag, i, j, k, l in difflib.SequenceMatcher(None, want, got, autojunk=False).get_opcodes():
                if tag != 'equal':
                    gone += want[i:j]
                    new += got[k:l]
            if new and gone:
                return 'its golden file: %s gone, %d new, first `%s` now `%s`' % (lines_of(gone), len(new), plain(gone[0]), plain(new[0]))
            if new:
                return 'its golden file: %s new, first `%s`' % (lines_of(new), plain(new[0]))
            if gone:
                return 'its golden file: %s missing, first `%s`' % (lines_of(gone), plain(gone[0]))
    lines = words.splitlines()
    for rx in (r'\berror:', r'[Aa]ssert', r'CMake Error', r'FAIL', r'\bfail', r'not run', r'differ'):
        for i, line in enumerate(lines):
            if re.search(rx, line):
                if line.strip().startswith('CMake Error') and i + 1 < len(lines):
                    line = lines[i + 1]
                return '`%s`' % plain(re.sub(r': \(ERROR .*', '', line))
    return '`%s`' % plain(next((l for l in reversed(lines) if l.strip()), 'no words from the test'))


# ---------------------------------------------------------------- the first red commit

def search(commits, names, probe, limit, deadline):
    """{name: (lo, hi)}: COMMITS oldest first, each name red at the last; lo is the last index seen not red (-1: none, the commit before
    them), hi the first seen red. probe(index, names) -> {name: True red, False not red, None cannot say}. LIMIT probes at most"""
    at, stuck, runs = {n: (-1, len(commits) - 1) for n in names}, set(), 0
    while runs < limit and time.time() < deadline:
        open_ = [n for n in names if n not in stuck and at[n][1] - at[n][0] > 1]
        if not open_:
            break
        widest = max(open_, key=lambda n: (at[n][1] - at[n][0], n))
        mid = (at[widest][0] + at[widest][1]) // 2
        asked = [n for n in open_ if at[n][0] < mid < at[n][1]]
        said = probe(mid, asked)
        runs += 1
        for n in asked:
            lo, hi = at[n]
            if said.get(n) is None:
                stuck.add(n)
            else:
                at[n] = (lo, mid) if said[n] else (mid, hi)
    return at, runs


def first_red(a, names, last, head, unsure):
    """({name: words} on the first red commit between LAST (this machine's last night) and HEAD, [names not steady]). Each of NAMES is run
    once more at HEAD first: one that is green then is not steady and is not searched. UNSURE: names without a verdict at the last night,
    so LAST is looked at too"""
    if not names:
        return {}, []
    commits = [] if last == head else git(a.src, 'rev-list', '--reverse', '--first-parent', '%s..%s' % (last, head)).split()

    def probe(i, asked, sha=None):
        sha = sha or commits[i]
        print('nightly: %d tests at %s' % (len(asked), sha[:10]), flush=True)
        out = os.path.join(os.path.abspath(a.out), 'probe.json')
        if os.path.exists(out):
            os.remove(out)
        subprocess.run(['git', '-C', a.src, 'checkout', '-q', '--detach', sha], check=True)
        r = subprocess.run(['cmake', 'build'], cwd=a.src)
        if not r.returncode:
            subprocess.run([sys.executable, os.path.join(HERE, 'run-tree.py'), '--part', '0', '--out', out], cwd=a.src,
                           env=dict(os.environ, LIST=pack([asked])))
        try:
            got = load(out)['tests']
        except (OSError, ValueError, LookupError):
            return {}
        said = {}
        for n in asked:
            r = got.get(n)
            if r and r[0] in ('pass', 'fail', 'timeout'):
                said[n] = r[0] != 'pass'
            elif r and r[2] == 'not registered in the tree there':
                said[n] = False  # it was not there yet
        return said

    deadline = time.time() + a.minutes * 60
    try:
        again = probe(-1, names, head)
        unsteady = [n for n in names if again.get(n) is False]
        names = [n for n in names if n not in unsteady]
        if last == head:
            return {n: 'at %s, the same commit as its last night' % head[:10] for n in names}, unsteady
        if not commits:
            return {n: 'between %s and %s' % (last[:10], head[:10]) for n in names}, unsteady
        at, runs = search(commits, names, probe, a.probes, deadline)
        never = [n for n in names if n in unsure and at[n][0] == -1 and at[n][1] == 0]
        older = probe(-1, never, last) if never and runs < a.probes else {}
    finally:
        subprocess.run(['git', '-C', a.src, 'checkout', '-q', '--detach', head], check=True)
    out = {}
    for n, (lo, hi) in at.items():
        if older.get(n):
            out[n] = '%s or before' % last[:10]
        elif hi == len(commits) - 1 and lo >= 0:  # every probe was green: nothing says that the head is where it began
            out[n] = 'not found: green at every commit probed between %s and %s' % (last[:10], head[:10])
        elif hi - lo == 1:
            out[n] = commits[hi][:10]
        else:
            out[n] = 'between %s and %s' % ((commits[lo] if lo >= 0 else last)[:10], commits[hi][:10])
    return out, unsteady


# ---------------------------------------------------------------- the report

def some(names, most):
    names = sorted(names)
    return ', '.join('`%s`' % n for n in names[:most]) + (' and %d more' % (len(names) - most) if len(names) > most else '')


def update(state, plan_, results, errors, lost, first, src, run, secs, unsteady=(), kits=None):
    """STATE with tonight's machine put in: its reds are those seen red now, and those of its last night that have no verdict now. A red that another
    machine listed and that is green tonight is taken off there. UNSTEADY: red tonight and green when run again, listed apart"""
    m, sha = plan_['machine'], plan_['sha']
    before = state['machines'].get(m)
    old, old_there = (before['red'], before['only_there']) if before else ({}, {})
    only_there = rules('nightly-only-there')
    red, there, skipped = {}, {}, {}
    ran = passed = 0
    for n, r in results.items():
        if r[0] == 'skip':
            skipped[n] = next((l for l in r[2].splitlines() if l.strip()), 'no reason given').strip()[:100]
            if n in old:
                red[n] = old[n]
            continue
        ran += 1
        if r[0] == 'pass':
            passed += 1
        elif n in unsteady:
            continue
        elif ruled(only_there, n) is not None:
            there[n] = ruled(only_there, n)
        else:
            was = old.get(n)
            when = was['first'] if was else first.get(n) or 'at %s or before: first night of this machine' % sha[:10]
            red[n] = {'what': differs(n, r, src), 'first': when, 'run': run}
    for n in lost:
        if n in old:
            red[n] = old[n]
        if n in old_there:
            there[n] = old_there[n]
    if not plan_['whole']:  # a list asked by hand says nothing about the tests that it does not name
        asked = {n for p in plan_['parts'] for n in p}
        red.update({n: v for n, v in old.items() if n not in asked})
        there.update({n: v for n, v in old_there.items() if n not in asked})
    for other, d in state['machines'].items():
        if other == m:
            continue
        for n in [n for n in d['red'] if n in results and results[n][0] == 'pass']:
            del d['red'][n]
            d['unsure'] = sorted(set(d.get('unsure', ())) | {n})  # should it be red there again, its last night's commit is looked at too
    skipped.update({n: 'not run: ' + why for n, why in plan_['not_there'].items()})
    state['machines'][m] = {'sha': sha, 'date': plan_['date'], 'run': run, 'listed': plan_['listed'], 'whole': plan_['whole'], 'ran': ran,
                            'passed': passed, 'secs': round(secs), 'skipped': skipped, 'red': red, 'only_there': there,
                            'errors': errors, 'unsteady': {n: sha[:10] for n in sorted(unsteady)},
                            'unsure': sorted(set(lost) | set(unsteady) | {n for n, r in results.items() if r[0] == 'skip'})}
    if kits:
        kept = state.setdefault('kits', {})
        for name, info in kits.items():
            prev = kept.get(name) or {}
            prev_ok_bytes = int(prev.get('bytes', 0)) if prev.get('ok') else int(prev.get('last_ok_bytes', 0))
            prev_ok_text = int(prev.get('text_bytes', 0)) if prev.get('ok') else int(prev.get('last_ok_text_bytes', 0))
            ok = bool(info['ok'])
            b = int(info.get('bytes', 0))
            tb = int(info.get('text_bytes', 0))
            kept[name] = {
                'ok': ok,
                'platform': info.get('platform', ''),
                'machine': info.get('machine', ''),
                'sha': info.get('sha', sha),
                'date': plan_['date'],
                'secs': int(info.get('secs', 0)),
                'stage': info.get('stage', ''),
                'artifact': info.get('artifact', ''),
                'bytes': b,
                'text_bytes': tb,
                'prev_bytes': prev_ok_bytes,
                'prev_text_bytes': prev_ok_text,
                'last_ok_bytes': b if ok else prev_ok_bytes,
                'last_ok_text_bytes': tb if ok else prev_ok_text,
                'error': info.get('error', ''),
                'run': run,
            }
    return state


def fmt_kit_size(bytes_, prev_bytes=0, text_bytes=0, prev_text_bytes=0):
    """format a linked kit's exact byte size (and optional .text size) beside the previous green night's"""
    s = '%s B' % format(bytes_, ',')
    if prev_bytes > 0:
        diff = bytes_ - prev_bytes
        if diff == 0:
            s += ' (unchanged)'
        else:
            pct = 100.0 * diff / prev_bytes
            s += ' (was %s B, %s B / %+.1f%%)' % (format(prev_bytes, ','), format(diff, '+,'), pct)
    if text_bytes > 0:
        ts = ', .text %s B' % format(text_bytes, ',')
        if prev_text_bytes > 0:
            tdiff = text_bytes - prev_text_bytes
            if tdiff == 0:
                ts += ' (unchanged)'
            else:
                ts += ' (%s B)' % format(tdiff, '+,')
        s += ts
    return s


def comment(state, machine, after):
    """the comment's text from the whole STATE; MACHINE ran tonight, AFTER is next"""
    night = state['machines'][machine]
    lines = [MARKER, 'From Asugo: **tests that are red on `main`, by the nightly run** (one machine a night, [xspe-ci](https://github.com/%s)). '
             'A line goes when that machine sees the test green again.' % CI_REPO, '']
    reds = sorted((n, m, v) for m, d in state['machines'].items() for n, v in d['red'].items())
    errors = [(m, e) for m, d in sorted(state['machines'].items()) for e in d['errors']]
    if errors:
        lines += ['**Errors: what follows is not the whole picture.**', *['- %s (%s, %s): %s' % (m, state['machines'][m]['date'],
                  '[run](%s)' % state['machines'][m]['run'], e) for m, e in errors], '']
    if reds:
        lines += ['| test | machine | what differs | first red | run |', '|---|---|---|---|---|']
        for i, (n, m, v) in enumerate(reds):
            if len('\n'.join(lines)) > LIMIT - 15000:
                lines.append('| and %d more, in `state.json` of the runs | | | | |' % (len(reds) - i))
                break
            lines.append('| `%s` | %s | %s | %s | [run](%s) |' % (n, m, v['what'], v['first'], v['run']))
    elif not errors:
        lines.append('No red test.')
    else:
        lines.append('No red test among those that have a verdict.')
    unsteady = sorted((n, m, c) for m, d in state['machines'].items() for n, c in d.get('unsteady', {}).items())
    if unsteady:
        lines += ['', 'Not steady (green when run again, not searched): ' + '; '.join('`%s` red once at `%s` (%s)' % (n, c, m)
                                                                                    for n, m, c in unsteady[:40]) + '.']
    there = sorted({n: why for d in state['machines'].values() for n, why in d['only_there'].items()}.items())
    if there:
        lines += ['', 'Red only on GitHub\'s machines, not counted: ' + '; '.join('`%s` (%s)' % x for x in there) + '.']
    kits = state.get('kits') or {}
    if kits:
        red_kits = [(n, v) for n, v in sorted(kits.items()) if not v.get('ok')]
        ok_kits = [(n, v) for n, v in sorted(kits.items()) if v.get('ok')]
        if red_kits:
            lines += ['', '**Non-PC kits (red):**', '| kit | target | stage | error | sha | run |', '|---|---|---|---|---|---|']
            for n, v in red_kits:
                target = '%s/%s' % (v.get('platform', ''), v.get('machine', ''))
                err = '`%s`' % plain(v.get('error') or 'build failed')
                lines.append('| `%s` | %s | %s | %s | `%s` | [run](%s) |' % (
                    n, target, v.get('stage') or 'link', err, (v.get('sha') or '')[:10], v.get('run', '')))
        if ok_kits:
            parts_ok = []
            for n, v in ok_kits:
                sz = fmt_kit_size(v.get('bytes', 0), v.get('prev_bytes', 0), v.get('text_bytes', 0), v.get('prev_text_bytes', 0))
                parts_ok.append('`%s` ok (%s, %d s at `%s`)' % (n, sz, v.get('secs', 0), (v.get('sha') or '')[:10]))
            lines += ['', 'Non-PC kits linked: ' + '; '.join(parts_ok) + '.']
    skipped = {}
    for n, why in night['skipped'].items():
        skipped.setdefault(why, []).append(n)
    lines += ['', '**Tonight (%s): %s** at `%s`, [run](%s).%s' % (night['date'], machine, night['sha'][:10], night['run'],
                  '' if night['whole'] else ' A list asked by hand, not the whole machine.'),
              '%d tests listed, %d ran, %d passed, %d did not pass, %d skipped or left out (no pass); %d min.' % (
                  night['listed'], night['ran'], night['passed'], night['ran'] - night['passed'], len(night['skipped']),
                  round(night['secs'] / 60))]
    most = 12
    for i, (why, names) in enumerate(sorted(skipped.items(), key=lambda x: (-len(x[1]), x[0]))):
        if i >= 20:
            lines.append('- and %d more reasons, in `state.json` of the run' % (len(skipped) - i))
            break
        lines.append('- %d, %s: %s' % (len(names), plain(why), some(names, most)))
    lines += ['', 'Next: **%s**.' % after]
    others = ['%s %s' % (m, d['date']) for m, d in sorted(state['machines'].items()) if m != machine]
    if others:
        lines.append('Last nights of the others: %s.' % ', '.join(others))
    text = '\n'.join(lines) + '\n'
    return text if len(text) <= LIMIT else text[:LIMIT - 60] + '\n\n(cut: too long for a comment, see the run)\n'


def report(a):
    plan_ = load(a.plan_file)
    state = load_state(a.state)
    results, errors, lost = read_results(plan_['parts'], a.results)
    kit_results, kit_errors = read_kits(plan_.get('kits', ()), a.kits)
    errors = errors + kit_errors
    before = state['machines'].get(plan_['machine'])
    os.makedirs(a.out, exist_ok=True)
    new = newly_red(results, before, rules('nightly-only-there'))
    first, unsteady = first_red(a, new, before['sha'], plan_['sha'], set(before.get('unsure', ()))) if new else ({}, [])
    update(state, plan_, results, errors, lost, first, a.src, a.run, time.time() - plan_['began'], unsteady, kit_results)
    text = comment(state, plan_['machine'], plan_['next'])
    for name, what in (('comment.md', text), ('state.json', json.dumps(state))):
        with open(os.path.join(a.out, name), 'w') as f:
            f.write(what)
    print(text)
    if os.environ.get('GITHUB_STEP_SUMMARY'):
        with open(os.environ['GITHUB_STEP_SUMMARY'], 'a') as f:
            f.write(text)


# ---------------------------------------------------------------- the post

def gh(*args, data=None, binary=False):
    r = subprocess.run([os.environ.get('NIGHTLY_GH', 'gh'), *args], input=data, capture_output=True, text=not binary)
    if r.returncode:
        sys.exit('nightly: gh %s: %s' % (' '.join(args[:3]), r.stderr))
    return r.stdout


def own_comment(comments, login):
    """the one comment of LOGIN whose first line is the marker, or None; another's comment, or a quote of it, is never taken"""
    mine = [c for c in comments if c['body'].split('\n', 1)[0].strip() == MARKER and c['user']['login'] == login]
    if len(mine) > 1:
        sys.exit('nightly: %s has %d comments with the marker, keep one: %s' % (login, len(mine), ' '.join(c['html_url'] for c in mine)))
    return mine[0] if mine else None


def post(a):
    if a.file:
        text = open(a.file).read()
    else:
        found = json.loads(gh('api', 'repos/%s/actions/artifacts?name=nightly-comment&per_page=50' % a.repo))['artifacts']
        found = [x for x in found if not x['expired'] and (not a.run or str(x['workflow_run']['id']) == a.run)
                 and (a.run or x['workflow_run']['head_branch'] == 'main')]
        if not found:
            sys.exit('nightly: %s has no nightly-comment%s' % (a.repo, ' of the run ' + a.run if a.run else ' of a run on main'))
        newest = max(found, key=lambda x: x['created_at'])
        with zipfile.ZipFile(io.BytesIO(gh('api', 'repos/%s/actions/artifacts/%d/zip' % (a.repo, newest['id']), binary=True))) as z:
            text = z.read('comment.md').decode()
    if text.split('\n', 1)[0] != MARKER:
        sys.exit('nightly: this is no comment of nightly.py: its first line is not the marker')
    login = json.loads(gh('api', 'user'))['login']
    pages = json.loads(gh('api', '--paginate', '--slurp', 'repos/%s/issues/%d/comments?per_page=100' % (ISSUE_REPO, a.issue)))
    mine = own_comment([c for p in pages for c in p], login)
    where = 'repos/%s/issues/comments/%d' % (ISSUE_REPO, mine['id']) if mine else 'repos/%s/issues/%d/comments' % (ISSUE_REPO, a.issue)
    said = gh('api', '-X', 'PATCH' if mine else 'POST', where, '--input', '-', data=json.dumps({'body': text}))
    print('nightly: %s %s' % ('edited' if mine else 'posted', json.loads(said)['html_url']))


def main(argv):
    ap = argparse.ArgumentParser(prog='nightly.py', description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    mode = ap.add_mutually_exclusive_group(required=True)
    for m in ('plan', 'newly', 'report', 'post'):
        mode.add_argument('--' + m, action='store_true')
    for o in ('--src', '--agent-tools', '--out', '--machine', '--names', '--plan-file', '--results', '--state', '--run', '--file', '--kits'):
        ap.add_argument(o, default='')
    ap.add_argument('--repo', default=CI_REPO)
    ap.add_argument('--issue', type=int, default=ISSUE)
    ap.add_argument('--probes', type=int, default=16)
    ap.add_argument('--minutes', type=int, default=150)
    a = ap.parse_args(argv)
    if a.plan:
        plan(a)
    elif a.newly:
        plan_ = load(a.plan_file)
        results = read_results(plan_['parts'], a.results)[0]
        new = newly_red(results, load_state(a.state)['machines'].get(plan_['machine']), rules('nightly-only-there'))
        output(newly=len(new))
        print('nightly: %d newly red: %s' % (len(new), ' '.join(new)))
    elif a.report:
        report(a)
    else:
        post(a)


if __name__ == '__main__':
    main(sys.argv[1:])
