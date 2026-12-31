#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""plan-watch.py: what plans.yml does beside its kits. GH_TOKEN, GH_REPO, GITHUB_RUN_ID: gh's and the run's.

plan-watch.py slots landing|group|main [ASKED]: how many kits at once, as "N<TAB>why". ASKED, a number over 0, is taken as it is. Else it is what the
account has free when the run begins: 20 machines, less the 7 kept for landings (machines.yml: plain + rec + 5 modes shards), less the machines
that this repository's other runs have (a plans run of main counts 4 whatever it has this moment). A run by hand (group) takes 4 to 13, main 1 to 4.
Note that a 2-pair kit uses two runners side by side. A landing (a run with a base) takes 13 whatever is free: the number holds for the whole run,
and what had the machines in the minute it began is over long before it; its kits wait in GitHub's queue until then. Runs of the account's other
repositories cannot be seen with this run's token.

plan-watch.py yield: exits 10 when a scheduled plans.yml run should yield to active landings or manual plans runs, unless the newest published
non-x86-64-v3 set is at least 6 hours old (or none is published yet), matching plan-skip.py's age cap.

plan-watch.py wait MATRIX CPU|all SHA publish|dry: follows the kits of the run until those of MATRIX for CPU have been checked, and publishes each
checked set, of any processor, as it comes (plan-publish.sh; "dry" says only when it would). Exit 1: a search or check of those kits failed; with
a CPU at the first that did, with "all" when all are over. The markers of skipped kits are counted by plan-publish.sh, so only "all" takes them."""
import datetime, io, json, os, shutil, subprocess, sys, time, zipfile

ACCOUNT, LANDINGS, MAIN, MOST = 20, 7, 4, 13
YIELD_MAX_AGE = 6 * 3600  # seconds: same 6 h cap as plan-skip.py so non-v3 main sets never starve
IDLE = 10  # polls with no kit on its way before plan-watch gives up
HERE = os.path.dirname(os.path.abspath(__file__))
LANDING_POLL, POLL = 60, 120  # seconds; the token has 1000 calls an hour, and the kits use some


def gh(*a, binary=False):
    for i in range(4):
        r = subprocess.run(['gh', *a], capture_output=True, text=not binary)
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
    of_main = [n for w, t, n in running if for_main(w, t)]  # one of them runs at a time (plans.yml's concurrency), the others wait
    mains = max(MAIN, sum(of_main)) if of_main else 0
    other = sum(n for w, t, n in running if w != 'machines.yml' and not for_main(w, t))
    free = ACCOUNT - max(LANDINGS, landings) - mains - other
    low, high = (1, MAIN) if kind == 'main' else (MOST, MOST) if kind == 'landing' else (MAIN, MOST)
    why = '%d machines, %d kept for landings (%d in use), %d of plans runs for main, %d of other runs: %d free; %s takes %d to %d' % (
        ACCOUNT, LANDINGS, landings, mains, other, free, {'main': 'main', 'landing': 'a landing'}.get(kind, 'a run by hand'), low, high)
    return min(high, max(low, free)), why


def active_runs():
    repo, me = os.environ['GH_REPO'], os.environ.get('GITHUB_RUN_ID')
    got = []
    for status in ('in_progress', 'queued'):
        for r in rows('repos/%s/actions/runs?status=%s&per_page=100' % (repo, status), 'workflow_runs'):
            if str(r['id']) == me:
                continue
            got.append((os.path.basename(r['path'].split('@')[0]), r['display_title'], r.get('event', ''), r['id']))
    return got


def parse_iso_time(text):
    s = text.strip()
    if s.endswith('Z'):
        s = s[:-1] + '+00:00'
    dt = datetime.datetime.fromisoformat(s)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=datetime.timezone.utc)
    return dt.timestamp()


def newest_non_v3_timestamp(ask=gh):
    """Publish timestamp of the newest non-x86-64-v3 set in plan-sets/index.tsv, or None."""
    try:
        idx = ask('release', 'download', 'plan-sets', '-p', 'index.tsv', '-O', '-')
    except RuntimeError:
        return None
    commit, set_name = None, None
    for line in idx.splitlines():
        parts = line.rstrip('\r\n').split('\t')
        if len(parts) >= 2 and not parts[1].endswith('-x86-64-v3'):
            commit, set_name = parts[0], parts[1]
    if not commit:
        return None
    try:
        data = json.loads(ask('release', 'view', 'plans-' + commit, '--json', 'createdAt,publishedAt,assets'))
    except (RuntimeError, ValueError):
        return None
    archive = set_name + '.tar.xz'
    for asset in data.get('assets') or ():
        if asset.get('name') == archive:
            ts = asset.get('updatedAt') or asset.get('createdAt') or asset.get('updated_at') or asset.get('created_at')
            if ts:
                return parse_iso_time(ts)
    ts = data.get('publishedAt') or data.get('createdAt') or data.get('published_at') or data.get('created_at')
    return parse_iso_time(ts) if ts else None


def yield_decision(active, last_main_at=None, now=None, max_age=YIELD_MAX_AGE):
    """Return (should_yield, message) for a scheduled plans.yml run.

    Yields to active machines.yml landings and non-schedule plans.yml runs unless no non-v3 set exists yet
    or the newest published non-v3 set is at least max_age (6 h) old.
    """
    blockers = ['%s #%s (%s)' % (wf, rid, title) for wf, title, ev, rid in active
                if wf == 'machines.yml' or (wf == 'plans.yml' and ev != 'schedule')]
    if not blockers:
        return False, None
    if last_main_at is None:
        return False, 'not yielding to active (%s): no prior non-v3 set published' % ', '.join(blockers)
    age = (time.time() if now is None else now) - last_main_at
    if age >= max_age:
        return False, ('not yielding to active (%s): newest non-v3 set is %.1f h old (cap %.1f h)'
                       % (', '.join(blockers), age / 3600.0, max_age / 3600.0))
    return True, ('yielding scheduled run to active: %s (newest non-v3 set %.1f h old, cap %.1f h)'
                  % (', '.join(blockers), age / 3600.0, max_age / 3600.0))


def yield_reason(active, last_main_at=None, now=None, max_age=YIELD_MAX_AGE):
    """Reason string if scheduled run should yield, else None."""
    do_yield, msg = yield_decision(active, last_main_at=last_main_at, now=now, max_age=max_age)
    return msg if do_yield else None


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


def publish(new, sha, dry, ask=gh):
    """the artifacts NEW of this run, [(id, name)], as one call of plan-publish.sh. By id: the kits with nothing to search have one name for all"""
    if dry:
        return
    shutil.rmtree('early', ignore_errors=True)
    for d in ('early/set', 'early/skipped'):
        os.makedirs(d)
    for i, name in new:
        zipped = ask('api', 'repos/%s/actions/artifacts/%d/zip' % (os.environ['GH_REPO'], i), binary=True)
        with zipfile.ZipFile(io.BytesIO(zipped)) as z:
            z.extractall('early/set' if name.startswith('checked-') else 'early/skipped')
    subprocess.run(['bash', os.path.join(HERE, 'plan-publish.sh'), sha, 'early/set', 'early/skipped'], check=True)


def wait(kits, sha, dry, everything, ask_jobs, ask_artifacts, put, sleep=time.sleep, say=print, clock=time.time):
    done, start, failed, idle = set(), clock(), 0, 0
    takes = ('checked-', 'skipped-') if everything else ('checked-',)
    pause = POLL if everything else LANDING_POLL
    while True:
        jobs = ask_jobs()
        over, bad = state(kits, jobs)
        # asked after the jobs: a check that is over has its artifact by now
        new = sorted(a for a in ask_artifacts() if a[1].startswith(takes) and a[0] not in done)
        if new:
            try:
                put(new, sha, dry)
                done.update(i for i, _ in new)
                say('%5.1f min: %s %d: %s' % ((clock() - start) / 60, 'would publish' if dry else 'published', len(new), ' '.join(n for _, n in new)))
            except (RuntimeError, subprocess.CalledProcessError, zipfile.BadZipFile) as e:
                failed += 1
                if failed == 3:
                    raise
                say('not published, tried again in %d s: %s' % (pause, e))
                sleep(pause)
                continue
        if (bad and not everything) or len(over) == len(kits):
            return bad
        # GitHub shows the next kit's jobs as one ends, so none left for this long means that the missing ones never come
        idle = 0 if any(' / ' in j['name'] and j['status'] != 'completed' for j in jobs) else idle + 1
        if idle == IDLE:
            return bad + ['%d of %d kits have no check, and no kit of the run is queued or running' % (len(kits) - len(over), len(kits))]
        sleep(pause)


def main(args):
    if args[:1] == ['yield'] and len(args) == 1:
        active = active_runs()
        last_ts = newest_non_v3_timestamp() if any(
            wf == 'machines.yml' or (wf == 'plans.yml' and ev != 'schedule')
            for wf, _, ev, _ in active) else None
        do_yield, msg = yield_decision(active, last_main_at=last_ts)
        if msg:
            print(msg)
        return 10 if do_yield else 0
    if args[:1] == ['slots'] and args[1:2] in (['landing'], ['group'], ['main']) and len(args) <= 3:
        print('%d\t%s' % slots(args[1], running_now(), args[2] if len(args) == 3 else ''))
        return 0
    if args[:1] == ['wait'] and len(args) == 5 and args[4] in ('publish', 'dry'):
        matrix, cpu, sha, dry = args[1], args[2], args[3], args[4] == 'dry'
        kits = [k for k in json.loads(matrix)['include'] if cpu in ('all', k['cpu'])]
        repo, run = os.environ['GH_REPO'], os.environ['GITHUB_RUN_ID']
        bad = wait(kits, sha, dry, cpu == 'all',
                   lambda: rows('repos/%s/actions/runs/%s/jobs?per_page=100&filter=latest' % (repo, run), 'jobs'),
                   lambda: [(a['id'], a['name']) for a in rows('repos/%s/actions/runs/%s/artifacts?per_page=100' % (repo, run), 'artifacts')], publish,
                   say=lambda x: print(x, flush=True))
        for b in bad:
            print('failed: ' + b)
        print('%d kits for %s: %s' % (len(kits), cpu, 'failed' if bad else 'all searched and checked'))
        return 1 if bad else 0
    sys.exit(__doc__)


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
