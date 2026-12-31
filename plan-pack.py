#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""plan-pack.py: merge and verify 2-pair plan sets and guard against lost plans (plans-kit.yml).

Subcommands:
  plan-pack.py merge PART_A PART_B OUT_DIR
      Verifies PART_A and PART_B share the same plan-set-name, plan-reads, and unfiltered plan-targets-all,
      verifies that every target in plan-targets-all was built by PART_A or PART_B (no silent third-pair drop),
      and copies their disjoint plan-set/*.lisp files into OUT_DIR.

  plan-pack.py check-lost LAST_DIR NEW_DIR LOST_OUT [--xspe-dir DIR --last-sha SHA --new-sha SHA]
      Runs plan-lost.py LAST_DIR NEW_DIR, writes the result to LOST_OUT, and exits 1 if any plan was lost
      while src/isa and src/isel/guest-*.lisp did not change between LAST_SHA and NEW_SHA.
"""
import argparse, os, shutil, subprocess, sys

HERE = os.path.dirname(os.path.abspath(__file__))


def read_lines(path):
    with open(path) as fp:
        return [ln.strip() for ln in fp if ln.strip()]


def merge_parts(part_a, part_b, out_dir):
    with open(os.path.join(part_a, 'plan-set-name')) as fp:
        name_a = fp.read().strip()
    with open(os.path.join(part_b, 'plan-set-name')) as fp:
        name_b = fp.read().strip()
    if name_a != name_b:
        sys.stderr.write('plan-pack.py: mismatched set names: %s vs %s\n' % (name_a, name_b))
        return 1

    with open(os.path.join(part_a, 'plan-reads')) as fp:
        reads_a = fp.read()
    with open(os.path.join(part_b, 'plan-reads')) as fp:
        reads_b = fp.read()
    if reads_a != reads_b:
        sys.stderr.write('plan-pack.py: plan-reads differ between parts\n')
        return 1

    all_a = set(read_lines(os.path.join(part_a, 'plan-targets-all')))
    all_b = set(read_lines(os.path.join(part_b, 'plan-targets-all')))
    if not all_a:
        sys.stderr.write('plan-pack.py: empty plan-targets-all\n')
        return 1
    if all_a != all_b:
        sys.stderr.write('plan-pack.py: plan-targets-all differ between parts: %s vs %s\n'
                         % (sorted(all_a - all_b), sorted(all_b - all_a)))
        return 1

    built_a = set(read_lines(os.path.join(part_a, 'plan-targets-built')))
    built_b = set(read_lines(os.path.join(part_b, 'plan-targets-built')))
    missing = sorted(all_a - (built_a | built_b))
    if missing:
        sys.stderr.write('plan-pack.py: plan target(s) not covered by either pair: %s\n' % ', '.join(missing))
        return 1

    os.makedirs(out_dir, exist_ok=True)
    seen = {}
    for label, part in (('part-a', part_a), ('part-b', part_b)):
        src_dir = os.path.join(part, 'plan-set')
        if not os.path.isdir(src_dir):
            continue
        for entry in sorted(os.listdir(src_dir)):
            if not entry.endswith('.lisp'):
                continue
            if entry in seen:
                sys.stderr.write('plan-pack.py: overlap in plan-set: %s (in both %s and %s)\n'
                                 % (entry, seen[entry], label))
                return 1
            seen[entry] = label
            shutil.copy2(os.path.join(src_dir, entry), os.path.join(out_dir, entry))

    print('plan-pack: merged %d plan-set file(s) covering all %d target(s) for %s'
          % (len(seen), len(all_a), name_a))
    return 0


def check_lost(last_dir, new_dir, lost_out, xspe_dir='', last_sha='', new_sha='', summary_path=''):
    res = subprocess.run(
        [sys.executable, os.path.join(HERE, 'plan-lost.py'), last_dir, new_dir],
        capture_output=True, text=True)
    if res.returncode != 0:
        sys.stderr.write(res.stderr or 'plan-pack.py: plan-lost.py failed\n')
        return res.returncode

    with open(lost_out, 'w') as fp:
        fp.write(res.stdout)

    lines = [ln for ln in res.stdout.splitlines() if ln.strip()]
    if not lines:
        print('every plan of %s is there' % (last_sha[:9] if last_sha else 'last'))
        return 0

    msg = '%d plan(s) that %s had are lost:\n%s\n' % (
        len(lines), last_sha[:9] if last_sha else 'last', '\n'.join('- ' + ln for ln in lines))
    sys.stdout.write(msg)
    if summary_path:
        with open(summary_path, 'a') as fp:
            fp.write(msg)

    if not (xspe_dir and last_sha and new_sha):
        sys.stderr.write('plan-pack.py: plans lost and no xspe repo given to check ISA diff\n')
        return 1

    diff = subprocess.run(
        ['git', '-C', xspe_dir, 'diff', '--quiet', last_sha, new_sha, '--', 'src/isa', 'src/isel/guest-*.lisp'],
        capture_output=True, text=True)
    if diff.returncode == 0:
        err = 'plans lost with the same ISA/guest definitions\n'
        sys.stderr.write(err)
        if summary_path:
            with open(summary_path, 'a') as fp:
                fp.write(err)
        return 1
    if diff.returncode == 1:
        print('ISA/guest definitions changed between %s and %s; keeping lost list' % (last_sha[:9], new_sha[:9]))
        return 0
    sys.stderr.write('plan-pack.py: git diff failed (%d): %s\n' % (diff.returncode, diff.stderr))
    return diff.returncode


def main(argv=None):
    p = argparse.ArgumentParser(description='Merge 2-pair plan sets and guard against lost plans')
    sub = p.add_subparsers(dest='cmd', required=True)

    m = sub.add_parser('merge')
    m.add_argument('part_a')
    m.add_argument('part_b')
    m.add_argument('out_dir')

    c = sub.add_parser('check-lost')
    c.add_argument('last_dir')
    c.add_argument('new_dir')
    c.add_argument('lost_out')
    c.add_argument('--xspe-dir', default='')
    c.add_argument('--last-sha', default='')
    c.add_argument('--new-sha', default='')
    c.add_argument('--summary', default=os.environ.get('GITHUB_STEP_SUMMARY', ''))

    args = p.parse_args(argv)
    if args.cmd == 'merge':
        return merge_parts(args.part_a, args.part_b, args.out_dir)
    if args.cmd == 'check-lost':
        return check_lost(args.last_dir, args.new_dir, args.lost_out,
                          xspe_dir=args.xspe_dir, last_sha=args.last_sha,
                          new_sha=args.new_sha, summary_path=args.summary)
    return 2


if __name__ == '__main__':
    sys.exit(main())
