#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""plan-skip.py: skip-cap and age-cap policy for main plan searches (plans.yml / plans-kit.yml).

A kit whose read files changed on main while a run is already underway is normally left to the next run, unless:
  1. It was already left out MAX_SKIPS (2) times in a row, or
  2. Its newest published set is at least MAX_AGE_SECONDS (6 hours; 12 half-hour runs) old, or
  3. No prior published set exists for it.

Subcommands:
  plan-skip.py check --reads READS --index INDEX --skips SKIPS --pattern PATTERN [--write-skipped DIR]
      Exits 10 to skip (writing <set>.skip into DIR if given), 0 to force-run; prints the reason.
  plan-skip.py update SKIPS_TSV SET_DIR [SKIPPED_DIR]
      Updates SKIPS_TSV after a run: resets published sets (*.list) to 0 and increments skipped sets (*.skip) by 1.
"""
import argparse, datetime, fnmatch, json, os, re, subprocess, sys, time

MAX_SKIPS = 2
MAX_AGE_SECONDS = 6 * 3600


def parse_skips(path):
    """Read skips.tsv into {set_name: consecutive_skips}."""
    counts = {}
    if not path or not os.path.exists(path):
        return counts
    with open(path) as fp:
        for line in fp:
            s = line.strip()
            if not s or s.startswith('#'):
                continue
            parts = s.split('\t')
            if len(parts) != 2:
                raise ValueError('plan-skip.py: bad skips.tsv line: %r' % (line,))
            counts[parts[0]] = int(parts[1])
    return counts


def write_skips(path, counts):
    """Write {set_name: consecutive_skips} to skips.tsv, dropping zeros."""
    with open(path, 'w') as fp:
        fp.write('# set\tskips\n')
        for name in sorted(counts):
            if counts[name] > 0:
                fp.write('%s\t%d\n' % (name, counts[name]))


def update_skips(counts, published, skipped):
    """Return updated skip counts: increment skipped sets, reset published sets."""
    pub = set(published)
    updated = {k: v for k, v in counts.items() if v > 0}
    for name in skipped:
        if name not in pub:
            updated[name] = updated.get(name, 0) + 1
    for name in pub:
        updated.pop(name, None)
    return updated


def resolve_names(pattern, reads_path=None, index_path=None):
    """Resolve a kit pattern (e.g. gba-*-x86-64-v3) to concrete set names from reads.tsv / index.tsv."""
    found = set()
    if reads_path and os.path.exists(reads_path):
        with open(reads_path) as fp:
            for line in fp:
                if not line.strip():
                    continue
                name = line.rstrip('\r\n').split('\t', 1)[0]
                if fnmatch.fnmatchcase(name, pattern):
                    found.add(name)
    if index_path and os.path.exists(index_path):
        with open(index_path) as fp:
            for line in fp:
                parts = line.rstrip('\r\n').split('\t')
                if len(parts) >= 2 and fnmatch.fnmatchcase(parts[1], pattern):
                    found.add(parts[1])
    return sorted(found) if found else [pattern]


def newest_commit(index_path, names):
    """Return (set_name, commit) for the newest entry in index.tsv matching NAMES, or (None, None)."""
    if not index_path or not os.path.exists(index_path):
        return None, None
    want = set(names)
    best = (None, None)
    with open(index_path) as fp:
        for line in fp:
            parts = line.rstrip('\r\n').split('\t')
            if len(parts) >= 2 and parts[1] in want:
                best = (parts[1], parts[0])
    return best


def parse_iso_time(text):
    """Parse an ISO-8601 UTC timestamp (e.g. 2026-12-30T05:00:00Z) to Unix epoch seconds."""
    s = text.strip()
    if s.endswith('Z'):
        s = s[:-1] + '+00:00'
    dt = datetime.datetime.fromisoformat(s)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=datetime.timezone.utc)
    return dt.timestamp()


def release_timestamp_from_json(data, set_name):
    """Extract the publish timestamp for SET_NAME.tar.xz from gh release JSON."""
    archive = set_name + '.tar.xz'
    for asset in data.get('assets') or ():
        if asset.get('name') == archive:
            ts = asset.get('updatedAt') or asset.get('createdAt') or asset.get('updated_at') or asset.get('created_at')
            if ts:
                return parse_iso_time(ts)
    ts = data.get('publishedAt') or data.get('createdAt') or data.get('published_at') or data.get('created_at')
    return parse_iso_time(ts) if ts else None


def fetch_release_timestamp(set_name, commit):
    """Query GitHub release plans-COMMIT for SET_NAME's publish timestamp; return None on error."""
    res = subprocess.run(
        ['gh', 'release', 'view', 'plans-' + commit, '--json', 'createdAt,publishedAt,assets'],
        capture_output=True, text=True)
    if res.returncode != 0:
        return None
    try:
        data = json.loads(res.stdout)
    except ValueError:
        return None
    return release_timestamp_from_json(data, set_name)


def should_skip(reached_changed, skips, published_at, now, max_skips=MAX_SKIPS, max_age=MAX_AGE_SECONDS):
    """Decide whether to skip this kit when main moved: returns (skip_bool, reason_str)."""
    if not reached_changed:
        return False, 'no read file changed on main'
    if published_at is None:
        return False, 'no prior published set'
    if skips >= max_skips:
        return False, 'left out %d times in a row (cap %d)' % (skips, max_skips)
    age = now - published_at
    if age >= max_age:
        return False, 'newest published set is %.1f h old (cap %.1f h)' % (age / 3600.0, max_age / 3600.0)
    return True, 'skip %d of %d, set %.1f h old' % (skips + 1, max_skips, age / 3600.0)


def decide(pattern, reads_path, index_path, skips_path, now=None, published_at=None,
           max_skips=MAX_SKIPS, max_age=MAX_AGE_SECONDS, fetch_ts=fetch_release_timestamp):
    """Evaluate skip policy for PATTERN using reads/index/skips files; returns (skip, reason, names)."""
    names = resolve_names(pattern, reads_path, index_path)
    counts = parse_skips(skips_path)
    skips = max((counts.get(n, 0) for n in names), default=0)
    if published_at is None and index_path:
        set_name, commit = newest_commit(index_path, names)
        if commit:
            published_at = fetch_ts(set_name, commit)
    now_ts = time.time() if now is None else now
    skip, reason = should_skip(True, skips, published_at, now_ts, max_skips=max_skips, max_age=max_age)
    return skip, reason, names


def write_skipped_markers(directory, names):
    """Write <name>.skip marker files into DIRECTORY for each resolved set name."""
    os.makedirs(directory, exist_ok=True)
    for name in names:
        safe = re.sub(r'[^a-zA-Z0-9_.-]', '_', name)
        with open(os.path.join(directory, safe + '.skip'), 'w') as fp:
            fp.write(name + '\n')


def read_skipped_markers(directory):
    """Read set names from *.skip marker files in DIRECTORY."""
    names = set()
    if not directory or not os.path.isdir(directory):
        return names
    for entry in os.listdir(directory):
        if entry.endswith('.skip'):
            with open(os.path.join(directory, entry)) as fp:
                for line in fp:
                    s = line.strip()
                    if s:
                        names.add(s)
    return names


def main(argv=None):
    p = argparse.ArgumentParser(description='Skip-cap and age-cap helper for plans-kit.yml and plan-publish.sh')
    sub = p.add_subparsers(dest='cmd', required=True)

    c = sub.add_parser('check', help='decide whether to skip a kit whose read files changed on main')
    c.add_argument('--reads', required=True)
    c.add_argument('--index', default='')
    c.add_argument('--skips', default='')
    c.add_argument('--pattern', required=True)
    c.add_argument('--write-skipped', default='')
    c.add_argument('--published-at', type=float, default=None)
    c.add_argument('--now', type=float, default=None)

    u = sub.add_parser('update', help='update skips.tsv after a plans run')
    u.add_argument('skips_tsv')
    u.add_argument('set_dir')
    u.add_argument('skipped_dir', nargs='?', default='')

    args = p.parse_args(argv)
    if args.cmd == 'check':
        skip, reason, names = decide(
            args.pattern, args.reads, args.index, args.skips,
            now=args.now, published_at=args.published_at)
        print(reason)
        if skip:
            if args.write_skipped:
                write_skipped_markers(args.write_skipped, names)
            return 10
        return 0
    if args.cmd == 'update':
        published = set()
        if args.set_dir and os.path.isdir(args.set_dir):
            published = {e[:-5] for e in os.listdir(args.set_dir) if e.endswith('.list')}
        skipped = read_skipped_markers(args.skipped_dir)
        counts = parse_skips(args.skips_tsv)
        write_skips(args.skips_tsv, update_skips(counts, published, skipped))
        return 0
    return 2


if __name__ == '__main__':
    sys.exit(main())
