#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""The steps of .github/workflows/pencil.yml: deal the machines to the jobs, draw a job's machines, make the page's index.

  pencil.py deal [--previous index.json] [--secs pencil-secs.tsv] MACHINES.json   print the jobs' lists as JSON
  pencil.py draw XSPE CTIL OUT SHARD.json                                          draw each machine of one job
  pencil.py index XSPE OUT MACHINES.json COMMIT                                    write OUT/index.json

MACHINES.json is what xspe's tools/pencil/kit.py --list prints. OUT holds what the page reads in its data/ folder."""
import argparse
import importlib.util
import json
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

JOBS = 6  # runners this takes at once: the plan searches are what everybody waits for


def base(machine):
    return machine.replace('/', '-')


def known_times(previous, secs):
    """machine -> seconds: the last run's (its index.json), else the table's"""
    out = {}
    if secs and Path(secs).is_file():
        for line in Path(secs).read_text().splitlines():
            if line and not line.startswith('#'):
                machine, s = line.split()
                out[machine] = float(s)
    if previous and Path(previous).is_file():
        try:
            kits = json.loads(Path(previous).read_text())['kits']
            out.update({k['kit']: float(k['seconds']) for k in kits if 'seconds' in k})
        except (ValueError, KeyError, TypeError) as e:
            print(f'pencil: {previous} is not read ({e!r}): the times are those of {secs}', file=sys.stderr)
    return out


def deal(machines, times, jobs=JOBS):
    """at most JOBS lists: the longest machine alone, the others each to the job that has the least so far"""
    middle = statistics.median(times.values()) if times else 1.0
    unknown = [m['machine'] for m in machines if m['machine'] not in times]
    if unknown:
        print(f'pencil: no time known for {len(unknown)} machines, each taken as {middle:.0f} s: {" ".join(unknown)}',
              file=sys.stderr)
    cost = lambda m: times.get(m['machine'], middle)
    order = sorted(machines, key=lambda m: (-cost(m), m['machine']))
    lists = [[order[0]]] + [[] for _ in range(jobs - 1)]
    for m in order[1:]:
        min(lists[1:], key=lambda l: sum(map(cost, l))).append(m)
    lists = [l for l in lists if l]
    for n, l in enumerate(lists):
        print(f'pencil: job {n}: {len(l)} machines, {sum(map(cost, l)):.0f} s by the known times', file=sys.stderr)
    return lists


def draw(xspe, ctil, out, shard):
    out.mkdir(parents=True, exist_ok=True)
    secs, failed = {}, []
    for m in shard:
        name, t0 = base(m['machine']), time.monotonic()
        print(f'::group::{m["machine"]} {m["mode"]}', flush=True)
        c = subprocess.run([sys.executable, str(xspe / 'tools/pencil/kit.py'), '--ctil', str(ctil), '--timeout', '2400',
                            m['machine'], m['mode'], str(out / f'{name}.svg')])
        print('::endgroup::', flush=True)
        # the JSON is the product and kit.py writes it first: a picture over the site's page size leaves the machine drawn
        drawn = (out / f'{name}.json').is_file()
        if c.returncode and drawn:
            print(f'::warning::pencil: {m["machine"]} {m["mode"]}: kit.py exited {c.returncode} with its JSON written')
        if not drawn:
            failed.append(m['machine'])
            print(f'::error::pencil: {m["machine"]} {m["mode"]}: kit.py exited {c.returncode}')
        else:
            secs[m['machine']] = round(time.monotonic() - t0, 1)
        (out / f'secs-{base(shard[0]["machine"])}.json').write_text(json.dumps(secs))  # what is done stays, should the job be stopped
    return 1 if failed else 0


def reader(xspe):
    """(machine, mode) -> the CMake facts of one kit that the page takes, by check-machines' own resolve"""
    spec = importlib.util.spec_from_file_location('check_machines', xspe / 'tools/ci/check-machines.py')
    cm = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(cm)

    def facts(machine, mode):
        with tempfile.TemporaryDirectory(prefix='pencil-') as tmp:
            script = Path(tmp) / 'resolve.cmake'
            leaf = machine.split('/')[-1]
            script.write_text(cm.RESOLVE_CMAKE + f'\nstring(TOUPPER "{leaf}" _family)\nfile(WRITE "${{OUT}}.vars" '
                              '"maker=${XSPE_MACHINE_MAKER}\\nkind=${XSPE_MACHINE_KIND}\\nguests=${XSPE_GUESTS}\\n'
                              'boards=${XSPE_${_family}_MODELS}\\n")\n', encoding='utf-8')
            mdir, _, why = cm.resolve(xspe, 'cmake', Path(tmp), script, machine, f'auto+{mode}+default', 240)
            if why:
                print(f'pencil: {machine} {mode}: no facts of it: {why}', file=sys.stderr)
                return {}
            v = dict(line.split('=', 1) for line in (mdir / 'files.txt.vars').read_text().splitlines())
        for key in ('guests', 'boards'):
            v[key] = [w for w in v[key].split(';') if w]
        return {key: value for key, value in v.items() if value}  # what the tree does not say is left out
    return facts


def index(out, machines, commit, facts):
    """the page's data/index.json (tools/pencil/web/app.js): a kit's files, with names relative to the page"""
    secs = {}
    for f in sorted(out.glob('secs-*.json')):
        secs.update(json.loads(f.read_text()))
    kits, missing = [], []
    for m in machines:
        machine, mode, name = m['machine'], m['mode'], base(m['machine'])
        try:
            drawn = json.loads((out / f'{name}.json').read_text(encoding='utf-8'))
        except (OSError, ValueError) as e:
            print(f'pencil: {machine}: no picture ({type(e).__name__})', file=sys.stderr)
            missing.append(machine)
            continue
        # one mode is drawn a machine, and only a drawn one is offered
        kits.append({'kit': machine, 'mode': mode, 'modes': [mode], 'title': drawn['title'], **facts(machine, mode),
                     'file': f'data/{name}.json', **({'seconds': secs[machine]} if machine in secs else {})})
    data = {'commit': commit[:10], 'complete': bool(kits) and not missing, 'kits': kits,
            'follows': [f'data/{f.name}' for f in sorted(out.glob('follow-*.json'))], 'missing': missing}
    (out / 'index.json').write_text(json.dumps(data, indent=1) + '\n', encoding='utf-8')
    print(f'pencil: {len(kits)} of {len(machines)} machines; missing: {" ".join(missing) or "none"}')
    return data


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest='step', required=True)
    p = sub.add_parser('deal')
    p.add_argument('--previous')
    p.add_argument('--secs')
    p.add_argument('machines', type=Path)
    p = sub.add_parser('draw')
    for a in ('xspe', 'ctil', 'out', 'shard'):
        p.add_argument(a, type=Path)
    p = sub.add_parser('index')
    for a in ('xspe', 'out', 'machines'):
        p.add_argument(a, type=Path)
    p.add_argument('commit')
    args = ap.parse_args()
    if args.step == 'deal':
        print(json.dumps(deal(json.loads(args.machines.read_text()), known_times(args.previous, args.secs))))
        return 0
    if args.step == 'draw':
        return draw(args.xspe.resolve(), args.ctil.resolve(), args.out.resolve(), json.loads(args.shard.read_text()))
    data = index(args.out, json.loads(args.machines.read_text()), args.commit, reader(args.xspe.resolve()))
    if not data['kits']:
        raise SystemExit('pencil: no machine was drawn: the asset of the run before stays')
    return 0


if __name__ == '__main__':
    sys.exit(main())
