#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""plan-lost.py OLD NEW: the instructions that have a plan in the set's folder OLD and none in the folder NEW, one "file name" a line; nothing when
none is lost. A set's file is a list of plans, ((name variant...)...), and after it the notes of what has none (xspe's src/isel/autopair.lisp)."""
import os, re, sys

TOKEN = re.compile(r'"(?:[^"\\]|\\.)*"|\(|\)|[^\s()"]+')


def planned(path):
    """the names that head the entries of the file's first list: a form's third level of lists, up to where the second one ends"""
    names, depth, head = set(), 0, False
    with open(path) as f:
        for m in TOKEN.finditer(f.read()):
            t = m[0]
            if t == '(':
                depth += 1
                head = depth == 3
            elif t == ')':
                depth -= 1
                head = False
                if depth == 1:
                    break
            elif t.startswith('#') and t.endswith('='):
                continue  # a label of what follows
            elif head:
                names.add(t)
                head = False
            elif depth == 1:
                break  # no list of plans: NIL
    return names


old, new = sys.argv[1:3]
for n in sorted(os.listdir(old)):
    p = os.path.join(new, n)
    for x in sorted(planned(os.path.join(old, n)) - (planned(p) if os.path.isfile(p) else set())):
        print(n, x)
