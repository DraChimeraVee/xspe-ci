#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""rec-cases.py CHECK-MACHINES.PY: the recompiler's cases of that tree as its arguments, the longest first.

The cases are the tree's own list (DEFAULT_CASES), so a new one is never left out; SECONDS only orders them, and one that it
does not know goes first. With the longest first no CPU is left alone with one at the end."""
import importlib.util
import sys

# of a run on a machine here (4 CPUs, 2026-12-22)
SECONDS = {
    'ps3:sw+rec-a64': 71, 'nx:sw+rec': 57, 'ps2:sw+rec': 53, 'n64:sw+rec': 52, 'md:sw+rec': 30,
    'gba:sw+rec': 29, 'ps1:sw+rec': 27, 'sms:sw+rec': 20, 'ps3:sw+rec': 18, 'gba:sw+lv2+rec': 16,
    'gc:vk+rec': 15, 'psp:sw+rec': 14,
}

sys.dont_write_bytecode = True
spec = importlib.util.spec_from_file_location('check_machines', sys.argv[1])
cm = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cm)
cases = ['%s:%s' % c[:2] for c in cm.DEFAULT_CASES if '+rec' in c[1]]
if not cases:
    sys.exit('FAIL rec-cases: the tree names no case with +rec')
print(' '.join(sorted(cases, key=lambda c: -SECONDS.get(c, 1e9))))
