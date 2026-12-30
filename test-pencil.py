#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""pencil.py's deal and index, on made-up machines."""
import importlib.util
import json
import sys
import tempfile
from pathlib import Path

sys.dont_write_bytecode = True
spec = importlib.util.spec_from_file_location('pencil', Path(__file__).with_name('pencil.py'))
pencil = importlib.util.module_from_spec(spec)
spec.loader.exec_module(pencil)


def check(what, ok):
    if not ok:
        raise SystemExit(f'test-pencil: {what}')


machines = [{'machine': f'm{i}', 'mode': 'hle'} for i in range(20)] + [{'machine': 'a/slow', 'mode': 'lle'}]
times = {f'm{i}': 10 + i for i in range(19)} | {'a/slow': 500}  # m19 has none
jobs = pencil.deal(machines, times)
check('at most six jobs', len(jobs) <= pencil.JOBS)
check('the longest is alone', jobs[0] == [machines[-1]])
check('each machine once', sorted(m['machine'] for j in jobs for m in j) == sorted(m['machine'] for m in machines))
loads = [sum(times.get(m['machine'], 19) for m in j) for j in jobs[1:]]
check(f'the others are even: {loads}', max(loads) - min(loads) <= 30)
check('no time known at all still deals', len(pencil.deal(machines, {})) == pencil.JOBS)

with tempfile.TemporaryDirectory() as tmp:
    out = Path(tmp)
    for name in ('m0', 'a-slow'):
        (out / f'{name}.json').write_text(json.dumps({'title': name.upper()}))
    (out / 'secs-m0.json').write_text(json.dumps({'m0': 3.5}))
    (out / 'follow-add.json').write_text('{}')
    three = [machines[0], machines[-1], machines[1]]
    facts = lambda machine, mode: {'kind': 'home'} if machine == 'm0' else {}
    data = pencil.index(out, three, '0123456789abcdef', facts)
    check('a missing machine: not complete', data['complete'] is False and data['missing'] == ['m1'])
    check('the files are the page\'s', [k['file'] for k in data['kits']] == ['data/m0.json', 'data/a-slow.json'])
    check('what is not known is left out', 'kind' not in data['kits'][1] and 'seconds' not in data['kits'][1])
    check('the follows', data['follows'] == ['data/follow-add.json'])
    check('the times come back', pencil.known_times(out / 'index.json', None) == {'m0': 3.5})
    check('all there: complete', pencil.index(out, three[:2], '0', facts)['complete'] is True)
with tempfile.TemporaryDirectory() as tmp:
    tree = Path(tmp) / 'xspe'
    (tree / 'tools/pencil').mkdir(parents=True)
    # a kit.py that writes its JSON, and fails for one machine
    (tree / 'tools/pencil/kit.py').write_text(
        "import sys, pathlib\n"
        "if sys.argv[-3] == 'bad': raise SystemExit(1)\n"
        "pathlib.Path(sys.argv[-1]).with_suffix('.json').write_text('{}')\n"
        "if sys.argv[-3] == 'big': raise SystemExit(1)\n")
    out = Path(tmp) / 'out'
    shard = [{'machine': m, 'mode': 'hle'} for m in ('x/one', 'bad', 'two', 'big')]
    check('a failed machine fails the job', pencil.draw(tree, Path('ctil'), out, shard) == 1)
    check('the others are drawn', (out / 'x-one.json').exists() and (out / 'two.json').exists())
    check('times of those alone', sorted(json.loads((out / 'secs-x-one.json').read_text())) == ['big', 'two', 'x/one'])
print('test-pencil: ok')
