#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""plan-matrix.py MACHINES CPUS: the jobs of plans.yml as a matrix, {"include": [{"machine", "mode", "cpu"}...]}. MACHINES: names as in
plan-machines.txt with spaces between, or empty for all of that file's; CPUS: a json array."""
import json, os, re, sys

here = os.path.dirname(os.path.abspath(__file__))
names = sys.argv[1].split() or [l.strip() for l in open(os.path.join(here, 'plan-machines.txt')) if l.strip() and not l.startswith('#')]
cpus = json.loads(sys.argv[2])
bad = [x for x in names if not re.fullmatch(r'[a-z0-9]+(:[a-z]+)?', x)] + [c for c in cpus if not re.fullmatch(r'[a-z0-9-]+', c)]
if bad:
    sys.exit('plan-matrix.py: no machine or processor: %s' % ' '.join(bad))
jobs = [{'machine': n.partition(':')[0], 'mode': n.partition(':')[2], 'cpu': c} for n in names for c in cpus]
if not 0 < len(jobs) <= 256:
    sys.exit('plan-matrix.py: %d jobs, and GitHub takes 1 to 256 in a matrix' % len(jobs))
print(json.dumps({'include': jobs}))
