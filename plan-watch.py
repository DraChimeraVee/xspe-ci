#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""plan-watch.py: what plans.yml does beside its kits. GH_TOKEN, GH_REPO, GITHUB_RUN_ID: gh's and the run's.

plan-watch.py slots group|main [ASKED]: how many kits at once, as "N<TAB>why". ASKED, a number over 0, is taken as it is. Else it is what the
account has free when the run begins: 20 machines, less the 6 kept for landings (machines.yml), less the machines that this repository's other runs
have (a plans run of main counts 4 whatever it has this moment), less the one that watches. A group takes 4 to 14, main 1 to 4. Runs of the
account's other repositories cannot be seen with this run's token.

plan-watch.py wait MATRIX CPU|all SHA publish|dry: follows the kits of the run until those of MATRIX for CPU have been checked, and publishes each
checked set, of any processor, as it comes (plan-publish.sh; "dry" says only when it would). Exit 1: a search or check of those kits failed; with
a CPU at the first that did, with "all" when all are over. The markers of skipped kits are counted by plan-publish.sh, so only "all" takes them."""
import json, os, shutil, subprocess, sys, time

ACCOUNT, LANDINGS, MAIN, MOST = 20, 6, 4, 14
HERE = os.path.dirname(os.path.abspath(__file__))
POLL = 120  # the token has 1000 calls an hour, and the kits use some


def gh(*a):
    for i in range(4):
        r = subprocess.run(['gh', *a], capture_output=True, text=True)
        if r.returncode == 0:
            return r.stdout
        if i < 3:
            time.sleep(10 * (i + 1))
    raise RuntimeError('gh %s: %s' % (' '.join(a), r.stderr))


def rows(path, key, ask=gh):
    """all entries of the list KEY of an API path, a JSON object a line"""
    return [json.loads(x) for x in ask('api', '--paginate', path, '--jq', '.%s[]' % key).splitlines() if x]


def slots(kind, running, asked=''):
    """running: [(workflow file name, run title, machines it has now)] of the other runs"""
    if asked.isdigit() and int(asked) > 0:
        return int(asked), 'as asked'
    for_main = lambda w, t: w == 'plans.yml' and t.startswith('plans: main')
    landings = sum(n for w, _, n in running if w == 'machines.yml')
    mains = sum(max(n, MAIN) for w, t, n in running if for_main(w, t))
    other = sum(n for w, t, n in running if w != 'machines.yml' and not for_main(w, t))
    free = ACCOUNT - max(LANDINGS, landings) - mains - other - 1
    low, high = (1, MAIN) if kind == 'main' else (MAIN, MOST)
    why = '%d machines, %d kept for landings (%d in use), %d of plans runs for main, %d of other runs, 1 watching: %d free; %s takes %d to %d' % (
        ACCOUNT, LANDINGS, landings, mains, other, free, 'main' if kind == 'main' else 'a group or a run by hand', low, high)
    return min(high, max(low, free)), why


def running_now():
    repo, me = os.environ['GH_REPO'], os.environ.get('GITHUB_RUN_ID')
    got = []
    for status in ('in_progress', 'queued'):
        for r in rows('repos/%s/actions/runs?status=%s&per_page=100' % (repo, status), 'workflow_runs'):
            if str(r['id']) == me:
                continue
            jobs = rows('repos/%s/actions/runs/%d/jobs?per_page=100' % (repo, r['id']), 'jobs')
            got.append((os.path.basename(r['path'].split('@')[0]), r['display_title'], sum(j['status'] == 'in_progress' for j in jobs)))
    return got


def kit_name(k):
    return '%s %s %s' % (k['machine'], k['mode'], k['cpu'])  # as plans.yml names its job; no mode leaves two spaces


def state(kits, jobs):
    """(kits whose check is over, "name / job: conclusion" of each search or check of them that did not pass)"""
    want = {kit_name(k) for k in kits}
    over, bad = set(), []
    for j in jobs:
        name, sep, part = j['name'].rpartition(' / ')
        if not sep or name not in want or j['status'] != 'completed':
            continue
        if part == 'check':
            over.add(name)
        if j['conclusion'] != 'success':
            bad.append('%s: %s' % (j['name'], j['conclusion']))
    return over, bad


def publish(names, sha, dry):
    """the artifacts NAMES of this run, as one call of plan-publish.sh"""
    if dry:
        return
    shutil.rmtree('early', ignore_errors=True)
    for d in ('early/set', 'early/skipped'):
        os.makedirs(d)
    for n in names:
        to = 'early/set' if n.startswith('checked-') else 'early/skipped'
        gh('run', 'download', os.environ['GITHUB_RUN_ID'], '-n', n, '-D', 'early/one')
        for f in os.listdir('early/one'):
            os.replace('early/one/' + f, '%s/%s' % (to, f))
        os.rmdir('early/one')
    subprocess.run(['bash', os.path.join(HERE, 'plan-publish.sh'), sha, 'early/set', 'early/skipped'], check=True)


def wait(kits, sha, dry, everything, ask_jobs, ask_artifacts, put, sleep=time.sleep, say=print, clock=time.time):
    done, start, failed = set(), clock(), 0
    takes = ('checked-', 'skipped-') if everything else ('checked-',)
    while True:
        over, bad = state(kits, ask_jobs())
        # asked after the jobs: a check that is over has its artifact by now
        new = sorted(n for n in ask_artifacts() if n.startswith(takes) and n not in done)
        if new:
            try:
                put(new, sha, dry)
                done.update(new)
                say('%5.1f min: %s %d: %s' % ((clock() - start) / 60, 'would publish' if dry else 'published', len(new), ' '.join(new)))
            except (RuntimeError, subprocess.CalledProcessError) as e:
                failed += 1
                if failed == 3:
                    raise
                say('not published, tried again in %d s: %s' % (POLL, e))
                sleep(POLL)
                continue
        if (bad and not everything) or len(over) == len(kits):
            return bad
        sleep(POLL)


def main(args):
    if args[:1] == ['slots'] and args[1:2] in (['group'], ['main']) and len(args) <= 3:
        print('%d\t%s' % slots(args[1], running_now(), args[2] if len(args) == 3 else ''))
        return 0
    if args[:1] == ['wait'] and len(args) == 5 and args[4] in ('publish', 'dry'):
        matrix, cpu, sha, dry = args[1], args[2], args[3], args[4] == 'dry'
        kits = [k for k in json.loads(matrix)['include'] if cpu in ('all', k['cpu'])]
        repo, run = os.environ['GH_REPO'], os.environ['GITHUB_RUN_ID']
        bad = wait(kits, sha, dry, cpu == 'all',
                   lambda: rows('repos/%s/actions/runs/%s/jobs?per_page=100&filter=latest' % (repo, run), 'jobs'),
                   lambda: [a['name'] for a in rows('repos/%s/actions/runs/%s/artifacts?per_page=100' % (repo, run), 'artifacts')], publish,
                   say=lambda x: print(x, flush=True))
        for b in bad:
            print('failed: ' + b)
        print('%d kits for %s: %s' % (len(kits), cpu, 'failed' if bad else 'all searched and checked'))
        return 1 if bad else 0
    sys.exit(__doc__)


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
