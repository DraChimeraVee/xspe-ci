#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""plan-matrix.py MACHINES CPUS [SECONDS]: the jobs of plans.yml as a matrix, {"include": [{"machine", "mode", "cpu", "pair1", "pair2"}...]}.
MACHINES: names as in plan-machines.txt with spaces between, or empty for all of that file's; CPUS: a json array. SECONDS: "set<TAB>seconds"
lines, plan-publish.sh's seconds.tsv. With it the longest search is first: GitHub starts the jobs in this order, and a long one that starts late
is what the run waits for. A set that it does not have comes before those that it has, as it may be the longest; without the file the order is
plan-machines.txt's. The x86-64-v3 jobs come before all others, longest first among themselves: a landing waits for them alone."""
import fnmatch, json, os, re, sys

here = os.path.dirname(os.path.abspath(__file__))
catalog, pairs_of = [], {}
for raw in open(os.path.join(here, 'plan-machines.txt')):
    line = raw.strip()
    if not line or line.startswith('#'):
        continue
    cols = line.split()
    name = cols[0]
    if len(cols) not in (1, 3):
        sys.exit('plan-matrix.py: %s must have 0 or 2 pair names: %s' % (name, line))
    catalog.append(name)
    if len(cols) == 3:
        pairs_of[name] = (cols[1], cols[2])

A64_CATALOG = {'ps3:hle', 'ps3:mle', 'n64', 'gc', 'wii', 'wiiu', 'x360', 'nx:mle'}
explicit_machines = bool(sys.argv[1].split())
names = sys.argv[1].split() or catalog
cpus = json.loads(sys.argv[2])
bad = [x for x in names if not re.fullmatch(r'[a-z0-9]+(:[a-z]+)?', x)] + [c for c in cpus if not re.fullmatch(r'[a-z0-9.-]+', c)]
if bad:
    sys.exit('plan-matrix.py: no machine or processor: %s' % ' '.join(bad))
jobs = []
for n in names:
    machine, _, mode = n.partition(':')
    for c in cpus:
        if c.startswith('arm'):
            if not explicit_machines and n not in A64_CATALOG:
                continue
            p1, p2 = ('ppca64', 'spua64') if n.startswith('ps3:') else ('', '')
        else:
            p1, p2 = pairs_of.get(n, ('', ''))
        jobs.append({'machine': machine, 'mode': mode, 'cpu': c, 'pair1': p1, 'pair2': p2})
if not 0 < len(jobs) <= 256:
    sys.exit('plan-matrix.py: %d jobs, and GitHub takes 1 to 256 in a matrix' % len(jobs))
took = {}
if len(sys.argv) > 3 and os.path.exists(sys.argv[3]):
    took = {n: int(s) for n, s in (l.split() for l in open(sys.argv[3]))}


def seconds(j):
    name = '%s-%s-%s' % (j['machine'], j['mode'] or '*', j['cpu'])  # no mode is the machine's own, which the set's name has
    return max((s for n, s in took.items() if fnmatch.fnmatchcase(n, name)), default=float('inf'))


print(json.dumps({'include': sorted(jobs, key=lambda j: (j['cpu'] != 'x86-64-v3', -seconds(j)))}))
