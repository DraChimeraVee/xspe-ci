#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""plan-set.py KEPT OUT NAME [KEY=VALUE...]: the kept searches of xspe in the folder KEPT as one set: OUT/NAME.tar.xz and OUT/NAME.list.

NAME.list: lines "# KEY VALUE" (what the set was searched for, and what is left out), then one "name<TAB>size<TAB>sha256" for each search, by name.
The same searches give the same bytes: no time, owner or folder of this machine is in the archive.
Left out: sat-*, the solver's own answers. Whoever takes a set proves its plans again, and a solver's answer from elsewhere would be believed."""
import collections, hashlib, io, os, re, sys, tarfile

kept, out, name, facts = sys.argv[1], sys.argv[2], sys.argv[3], [x.split('=', 1) for x in sys.argv[4:]]
NAMES = re.compile(r'(?:[0-9a-f]{64}|[a-z][a-z0-9-]*-[0-9A-F]{16})\.lisp')  # a pair's plans, and an analysis' (cached-search-eval)
entries, left = [], collections.Counter()
for n in sorted(os.listdir(kept)):
    if NAMES.fullmatch(n):
        with open(os.path.join(kept, n), 'rb') as f:
            entries.append((n, f.read()))
    else:
        left['the solver\'s answers' if n.startswith('sat-') else 'other files'] += 1
if not entries:
    sys.exit('plan-set.py: no kept search in ' + kept)
os.makedirs(out, exist_ok=True)
with open(os.path.join(out, name + '.list'), 'w') as f:
    for k, v in facts + [['searches', len(entries)], ['bytes', sum(len(b) for _, b in entries)]] + [['left-out', '%d, %s' % (c, k)] for k, c in sorted(left.items())]:
        f.write('# %s %s\n' % (k, v))
    for n, b in entries:
        f.write('%s\t%d\t%s\n' % (n, len(b), hashlib.sha256(b).hexdigest()))
with tarfile.open(os.path.join(out, name + '.tar.xz'), 'w:xz', format=tarfile.USTAR_FORMAT) as t:
    for n, b in entries:
        i = tarfile.TarInfo(n)
        i.size, i.mode = len(b), 0o644
        t.addfile(i, io.BytesIO(b))
print('%s: %d searches, %d KB, %d KB packed; left out: %s' % (name, len(entries), sum(len(b) for _, b in entries) // 1024,
      os.path.getsize(os.path.join(out, name + '.tar.xz')) // 1024, dict(left) or 'nothing'))
