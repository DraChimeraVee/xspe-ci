#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""plan-secs.py KEPT: the seconds that the plan searches of the search cache KEPT took (each entry's last line has its own),
summed for each instruction set, with the instructions that took the most. Of an instruction that several runs searched, the last
run's: entries more than 20 minutes apart are two runs'. An entry whose seconds are this machine's uptime when it was written had
no start time (xspe's core/bits.lisp, *keep-clock*): counted, not summed. One that an earlier run wrote cannot be told so: the
first instruction of a search may hold such a number."""
import collections
import os
import re
import sys

boot = next(int(l.split()[1]) for l in open('/proc/stat') if l.startswith('btime'))
entries, unclear = [], 0      # (when, set, instruction, seconds)
for e in os.scandir(sys.argv[1]):
    if not re.fullmatch(r'[0-9a-f]{64}\.lisp', e.name):
        continue
    text = open(e.path, errors='replace').read()
    took = re.search(r'\n; [0-9a-f]{16} \S+ \S+ (\d+) s\n', text)
    names = set(re.findall(r'(?:^\(\(\(|^\(COMMON-LISP:NIL \(|^\(NIL \()(ISA\.[A-Z0-9]+::[^\s()]+)', text)) or \
        set(re.findall(r'\((ISA\.[A-Z0-9]+::[^\s()]+) \(\d+ ', text))
    if took is None or len(names) != 1:
        continue        # a search of many instructions at once, or none of an instruction
    when = e.stat().st_mtime
    if abs(when - boot - int(took[1])) <= 2:
        unclear += 1
        continue
    entries.append((when, *names.pop().split('::'), int(took[1])))
last, run, found = 0, 0, {}     # (set, instruction) -> [run, seconds]
for when, isa, insn, took in sorted(entries):
    run, last = run + (when - last > 1200), when
    one = found.setdefault((isa, insn), [run, 0])
    if one[0] != run:
        one[:] = [run, 0]
    one[1] += took
sums = collections.defaultdict(collections.Counter)
for (isa, insn), (_, took) in found.items():
    sums[isa][insn] = took
for isa, by in sorted(sums.items(), key=lambda x: -sum(x[1].values())):
    all_, part, n = sum(by.values()), 0, 0
    for _, s in by.most_common():
        if part >= 0.9 * all_:
            break
        part, n = part + s, n + 1
    print('%s: %d instructions, %d s; 90 %% of it in %d: %s' % (
        isa[4:], len(by), all_, n, ', '.join('%s %d' % x for x in by.most_common(24) if x[1])))
if unclear:
    print('%d entries without a start time are left out' % unclear)
