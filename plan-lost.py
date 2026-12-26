#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""plan-lost.py OLD NEW: what has a plan in the set's folder OLD and none in the folder NEW, one a line, nothing when nothing is lost:
"file name", an instruction with no plan any more, or "file name where F=1 G=0 (3 of 16)", one that has lost cases: values of its fields for
which some variant's guards held in OLD and none's do in NEW, the first of them, and how many of those that were asked.

A set's file is a list of plans, ((name (cost (guard...) body)...)...), and after it the notes of what has none (xspe's
src/isel/autopair.lisp). A case is planned when a variant's guards hold and no (:static test a b) of its body comes to NIL there. The values
asked of a field are those that its guards compare it with, their neighbours, 0 and 1; a test that is not of numbers is asked both ways."""
from functools import reduce
import itertools
import operator
import os
import random
import re
import sys

sys.setrecursionlimit(100000)
TOKEN = re.compile(r'[\s\']*(?:(#\d+=)|(#\d+#)|("(?:[^"\\]|\\.)*")|([()])|([^\s()"\']+))')
MOST = 20000    # the most cases asked of one instruction; of more, a choice that is the same every time


def read(path):
    """the file's first list: lists as lists, one list where the file shares it; numbers as int; names without their package"""
    text, labels, stack, pending = open(path).read(), {}, [[]], None
    at = 0
    while True:
        m = TOKEN.match(text, at)
        if m is None:
            break
        at = m.end()
        label, ref, string, paren, atom = m.groups()
        if label:
            pending = label[1:-1]
            continue
        if paren == ')':
            stack.pop()
            if len(stack) == 2:    # the plans have ended, what follows are the notes
                break
            continue
        x = labels[ref[1:-1]] if ref else string if string else [] if paren else atom
        if atom:
            x = int(atom) if re.fullmatch(r'[-+]?\d+', atom) else atom.upper() if atom[0] == ':' else atom.split(':')[-1].upper()
        if pending is not None:
            labels[pending] = x
            pending = None
        stack[-1].append(x)
        if paren:
            stack.append(x)
            if len(stack) == 2 and re.match(r'\s*(?:COMMON-LISP:)?NIL', text[at:at + 20]):
                return []    # no plans at all
    return stack[0][0][0] if stack[0] and stack[0][0] else []


class Memo:
    """what is worked out once for a list that is shared"""

    def __init__(self):
        self.key, self.hole, self.keep = {}, {}, []

    def text(self, x):
        """a number that is the same for equal lists of one Memo"""
        if not isinstance(x, list):
            return x
        if id(x) not in self.hole:
            k = tuple(('l', self.text(y)) if isinstance(y, list) else ('a', y) for y in x)
            self.hole[id(x)] = self.key.setdefault(k, len(self.key))
            self.keep.append(x)
        return self.hole[id(x)]


def holes(x, memo):
    """X's (:static test a b) alone: True (it has a plan), False (none), ('if', test, a, b), ('all', ...)"""
    if not isinstance(x, list) or not x:
        return True
    if id(x) in memo:
        return memo[id(x)]
    memo[id(x)] = True
    if x[0] == ':STATIC' and len(x) >= 3:
        a, b = [False if y == 'NIL' or y == [] else holes(y, memo) for y in (x[2], x[3] if len(x) > 3 else 'NIL')]
        r = True if a is True and b is True else ('if', x[1], a, b)
    elif x[0] == ':LEAF':
        r = True
    else:
        parts = [h for h in (holes(y, memo) for y in x) if h is not True]
        r = True if not parts else parts[0] if len(parts) == 1 else ('all', *parts)
    memo[id(x)] = r
    return r


def byte(b, v):
    return (v >> b[1]) & ((1 << b[0]) - 1)


LOGIC = {'AND', 'OR', 'NOT', 'IF'}
COMPARE = {'=': lambda a, b: a == b, '/=': lambda a, b: a != b, 'EQL': lambda a, b: a == b, '<': lambda a, b: a < b, '>': lambda a, b: a > b,
           '<=': lambda a, b: a <= b, '>=': lambda a, b: a >= b}
TESTS = {'ZEROP': lambda a: a == 0, 'PLUSP': lambda a: a > 0, 'ODDP': lambda a: a % 2 == 1, 'EVENP': lambda a: a % 2 == 0,
         'LOGBITP': lambda k, a: a >> k & 1 == 1, 'LOGTEST': lambda a, b: a & b != 0}
NUMBER = {'+': lambda *a: sum(a), '-': lambda a, *b: a - sum(b) if b else -a, '*': lambda *a: reduce(operator.mul, a, 1),
          'LOGAND': lambda *a: reduce(operator.and_, a, -1), 'LOGIOR': lambda *a: reduce(operator.or_, a, 0),
          'LOGXOR': lambda *a: reduce(operator.xor, a, 0), 'BIT-AT': lambda a, k: a >> k & 1, 'BYTE': lambda n, p: (n, p), 'LDB': byte,
          'ASH': lambda a, k: a << k if k >= 0 else a >> -k, 'MOD': lambda a, b: a % b}


def numeric(x):
    """is X a term of numbers and fields that this script can work out?"""
    if isinstance(x, list):
        return bool(x) and x[0] in NUMBER and all(numeric(y) for y in x[1:])
    return isinstance(x, int) or not (x[0] in ':"' or x in ('NIL', 'T'))


def known(x):
    if isinstance(x, list) and len(x) == 3 and x[0] == 'MEMBER':
        return numeric(x[1]) and isinstance(x[2], list) and all(isinstance(y, int) for y in x[2])
    return isinstance(x, list) and x and x[0] in {**COMPARE, **TESTS} and all(numeric(y) for y in x[1:])


def value(x, case):
    return NUMBER[x[0]](*(value(y, case) for y in x[1:])) if isinstance(x, list) else x if isinstance(x, int) else case[x]


def holds(x, case, memo):
    if x == 'NIL' or x == 'T' or x == []:
        return x == 'T'
    if isinstance(x, list) and x[0] in LOGIC:
        a = x[1:]
        if x[0] == 'AND':
            return all(holds(y, case, memo) for y in a)
        if x[0] == 'OR':
            return any(holds(y, case, memo) for y in a)
        if x[0] == 'NOT':
            return not holds(a[0], case, memo)
        return holds(a[1] if holds(a[0], case, memo) else a[2] if len(a) > 2 else 'NIL', case, memo)
    if known(x):
        if x[0] == 'MEMBER':
            return value(x[1], case) in x[2]
        a = [value(y, case) for y in x[1:]]
        if x[0] in COMPARE:
            return all(COMPARE[x[0]](p, q) for p, q in zip(a, a[1:]))
        return TESTS[x[0]](*a)
    return case[('test', memo.text(x))]


def terms(x):
    return [y for z in x[isinstance(x[0], str):] for y in terms(z)] if isinstance(x, list) and x else [] if x == [] else [x]


def ask(x, fields, memo):
    """what X's value depends on, into FIELDS: a field's values to ask, a test that is no comparison of numbers as itself"""
    if not isinstance(x, list) or not x:
        if isinstance(x, str) and x not in ('NIL', 'T'):
            fields.setdefault(('test', memo.text(x)), {False, True})
        return
    if x[0] in LOGIC:
        for y in x[1:]:
            ask(y, fields, memo)
    elif known(x):
        t = terms(x)
        names, numbers = {y for y in t if isinstance(y, str)}, {y for y in t if isinstance(y, int) and y >= 0}
        bits = any(op in str(x) for op in ('BIT-AT', 'LOGBITP', 'BYTE', 'LOGTEST', 'LOGAND'))
        ask_ = set(numbers) | ({1 << n for n in numbers if n < 32} if bits else set()) | ({2} if len(names) > 1 else set())
        most = (1 << max(ask_ | {1}).bit_length()) - 1
        for f in names:
            fields.setdefault(f, {0, 1}).update(v for n in ask_ for v in (n - 1, n, n + 1) if 0 <= v <= most)
    else:
        fields.setdefault(('test', memo.text(x)), {False, True})


def tests_of(h):
    if isinstance(h, tuple):
        if h[0] == 'if':
            yield h[1]
        for y in h[1:]:
            yield from tests_of(y)


def planned(variants, case, memo):
    def whole(h):
        if isinstance(h, bool):
            return h
        if h[0] == 'all':
            return all(whole(y) for y in h[1:])
        return whole(h[2] if holds(h[1], case, memo) else h[3])
    return any(all(holds(g, case, memo) for g in guards) and whole(h) for guards, h in variants)


def variants(entry, memo):
    """((guards, holes)...) of an instruction's entry"""
    seen = {}
    return [(v[1] if isinstance(v[1], list) else [], holes(v[2:], seen)) for v in entry[1:] if isinstance(v, list) and len(v) > 2]


def lost_cases(old, new, memo):
    """None, or (the first case lost, how many, of how many)"""
    old, new = variants(old, memo), variants(new, memo)
    fields = {}
    for guards, h in old + new:
        for g in guards:
            ask(g, fields, memo)
        for t in tests_of(h):
            ask(t, fields, memo)
    names = sorted(fields, key=str)
    sizes, all_ = [sorted(fields[n]) for n in names], 1
    for s in sizes:
        all_ *= len(s)
    if all_ <= MOST:
        cases = itertools.product(*sizes)
    else:
        rnd = random.Random(1)
        cases = (tuple(rnd.choice(s) for s in sizes) for _ in range(MOST))
    n, count, first = 0, 0, None
    for c in cases:
        case, n = dict(zip(names, c)), n + 1
        if planned(old, case, memo) and not planned(new, case, memo):
            count, first = count + 1, first or case
    if first is None:
        return None
    where = ' '.join('%s=%d' % x for x in first.items() if isinstance(x[0], str)) or 'a test of another kind differs'
    return where, count, n


def main(old, new):
    for n in sorted(os.listdir(old)):
        memo = Memo()
        a = {e[0]: e for e in read(os.path.join(old, n))}
        b = {e[0]: e for e in read(os.path.join(new, n))} if os.path.isfile(os.path.join(new, n)) else {}
        for x in sorted(a):
            if x not in b:
                print(n, x)
            elif memo.text(a[x]) != memo.text(b[x]):
                lost = lost_cases(a[x], b[x], memo)
                if lost:
                    print('%s %s where %s (%d of %d)' % (n, x, *lost))


if __name__ == '__main__':
    main(*sys.argv[1:3])
