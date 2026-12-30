#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""plan-matrix.py MACHINES CPUS [SECONDS]: the jobs of plans.yml as a matrix, {"include": [{"machine", "mode", "cpu"}...]}. MACHINES: names as in
plan-machines.txt with spaces between, or empty for all of that file's; CPUS: a json array. SECONDS: "set<TAB>seconds" lines, plan-publish.sh's
seconds.tsv. With it the longest search is first: GitHub starts the jobs in this order, and a long one that starts late is what the run waits for.
A set that it does not have comes before those that it has, as it may be the longest; without the file the order is plan-machines.txt's.
The x86-64-v3 jobs come before all others, longest first among themselves: a landing waits for them alone."""
import fnmatch, json, os, re, sys

here = os.path.dirname(os.path.abspath(__file__))
names = sys.argv[1].split() or [l.strip() for l in open(os.path.join(here, 'plan-machines.txt')) if l.strip() and not l.startswith('#')]
cpus = json.loads(sys.argv[2])
bad = [x for x in names if not re.fullmatch(r'[a-z0-9]+(:[a-z]+)?', x)] + [c for c in cpus if not re.fullmatch(r'[a-z0-9-]+', c)]
if bad:
    sys.exit('plan-matrix.py: no machine or processor: %s' % ' '.join(bad))
jobs = [{'machine': n.partition(':')[0], 'mode': n.partition(':')[2], 'cpu': c} for n in names for c in cpus]
if not 0 < len(jobs) <= 256:
    sys.exit('plan-matrix.py: %d jobs, and GitHub takes 1 to 256 in a matrix' % len(jobs))
took = {}
if len(sys.argv) > 3 and os.path.exists(sys.argv[3]):
    took = {n: int(s) for n, s in (l.split() for l in open(sys.argv[3]))}


def seconds(j):
    name = '%s-%s-%s' % (j['machine'], j['mode'] or '*', j['cpu'])  # no mode is the machine's own, which the set's name has
    return max((s for n, s in took.items() if fnmatch.fnmatchcase(n, name)), default=float('inf'))


print(json.dumps({'include': sorted(jobs, key=lambda j: (j['cpu'] != 'x86-64-v3', -seconds(j)))}))
