#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""plan-set.py DIR OUT NAME [KEY=VALUE...]: the plans that a build of xspe wrote in DIR (XSPE_PLAN_SET_OUT) as one set: OUT/NAME.tar.xz and OUT/NAME.list.

NAME.list: lines "# KEY VALUE" (what the set was searched for), then "name<TAB>size<TAB>sha256" for each search's file, by name, and last the
archive's own. The same plans give the same bytes: no time, owner or folder of this machine is in the archive. Whoever takes a set proves its plans
again; the solver's own answers are in none, for they would be believed. A kit with nothing to search has a NAME.list with "# searches 0" alone."""
import hashlib, io, os, re, sys, tarfile

kept, out, name, facts = sys.argv[1], sys.argv[2], sys.argv[3], [x.split('=', 1) for x in sys.argv[4:]]
NAMES = re.compile(r'[a-z0-9]+(?:-[a-z0-9]+)*\.lisp')
entries = []
for n in sorted(os.listdir(kept)):
    if not NAMES.fullmatch(n):
        sys.exit('plan-set.py: %s in %s is no search\'s file' % (n, kept))
    with open(os.path.join(kept, n), 'rb') as f:
        entries.append((n, f.read()))
os.makedirs(out, exist_ok=True)
if not entries:
    with open(os.path.join(out, name + '.list'), 'w') as f:
        f.writelines('# %s %s\n' % (k, v) for k, v in facts + [['searches', 0]])
    sys.exit(print('%s: this kit has no plans to search' % name))
with tarfile.open(os.path.join(out, name + '.tar.xz'), 'w:xz', format=tarfile.USTAR_FORMAT) as t:
    for n, b in entries:
        i = tarfile.TarInfo(n)
        i.size, i.mode = len(b), 0o644
        t.addfile(i, io.BytesIO(b))
with open(os.path.join(out, name + '.tar.xz'), 'rb') as f:
    packed = f.read()
with open(os.path.join(out, name + '.list'), 'w') as f:
    for k, v in facts + [['searches', len(entries)]]:
        f.write('# %s %s\n' % (k, v))
    for n, b in entries + [(name + '.tar.xz', packed)]:
        f.write('%s\t%d\t%s\n' % (n, len(b), hashlib.sha256(b).hexdigest()))
print('%s: %d searches, %d KB, %d KB packed' % (name, len(entries), sum(len(b) for _, b in entries) // 1024, len(packed) // 1024))
