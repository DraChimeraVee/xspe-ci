#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""run-commands.py --part K --out DIR [--ctil BIN]: part K of the commands in $LIST, in the xspe tree of this folder.

$LIST is one command a line (all of them part 0), or base64 of xz of json: {"commands": [[word...]...], "parts": [[N...]...], "seconds": S, "ctil": true}. A command is
a script of the tree's tools/ci, with python3 before it or not, ctil, or golden (golden.py beside this file); nothing else is run. In a word @CTIL@ is BIN (ctil-bin/ctil) and @ROOT@ the tree's folder; a script that has
an option --ctil gets it when the command does not say it. Two at once on a machine of four CPUs: a sweep is two evaluators.

DIR gets, for each command, N.out, N.err and N.json: {"command", "exit", "seconds"}; exit 124 is one that took over S seconds. Exit 0 when every
command of the part ran, whatever it answered: the caller judges. With "ctil", part 0 gives the ctil back too, as DIR/ctil: the caller has no ctil of
these sources yet."""
import argparse, base64, concurrent.futures, json, lzma, os, re, shlex, shutil, signal, subprocess, sys, time

ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
ap.add_argument('--part', type=int, required=True)
ap.add_argument('--out', required=True)
ap.add_argument('--ctil', default='ctil-bin/ctil')
a = ap.parse_args()
text, ctil = os.environ['LIST'].strip(), os.path.abspath(a.ctil)
if re.fullmatch(r'[A-Za-z0-9+/=\s]+', text) and base64.b64decode(text)[:6] == b'\xfd7zXZ\0':
    job = json.loads(lzma.decompress(base64.b64decode(text)))
else:
    job = {'commands': [shlex.split(l) for l in text.splitlines() if l.strip() and not l.lstrip().startswith('#')]}
    job['parts'] = [list(range(len(job['commands'])))]
seconds = job.get('seconds', 3600)


def words(command):
    """COMMAND as it is run, or None when it is not one of the tree's tools"""
    c = [w.replace('@CTIL@', ctil).replace('@ROOT@', os.getcwd()) for w in command]
    if c and c[0] in ('ctil', ctil):
        return [ctil] + c[1:]
    if c and c[0] == 'golden':
        return [sys.executable, os.path.join(os.path.dirname(os.path.abspath(__file__)), 'golden.py'), '--ctil', ctil] + c[1:]
    if c and c[0] in ('python3', 'python'):
        c = c[1:]
    if not c or not re.fullmatch(r'(\./)?tools/ci/[\w.-]+\.(py|sh)', c[0]) or not os.path.isfile(c[0]):
        return None
    if "'--ctil'" in open(c[0], encoding='utf-8').read() and not any(w.split('=')[0] == '--ctil' for w in c):
        c += ['--ctil', ctil]
    return [sys.executable if c[0].endswith('.py') else 'bash'] + c


def one(n):
    command, t = job['commands'][n], time.time()
    c, base = words(command), os.path.join(a.out, str(n))
    with open(base + '.out', 'wb') as out, open(base + '.err', 'wb') as err:
        if c is None:
            err.write(b'run-commands: refused, not a script of tools/ci, ctil nor golden: %s\n' % shlex.join(command).encode())
            code = 126
        else:
            p = subprocess.Popen(c, stdin=subprocess.DEVNULL, stdout=out, stderr=err, start_new_session=True)
            try:
                code = p.wait(seconds)
            except subprocess.TimeoutExpired:
                os.killpg(p.pid, signal.SIGKILL)
                p.wait()
                err.write(b'run-commands: stopped after %d s\n' % seconds)
                code = 124
    r = {'command': shlex.join(command), 'exit': code if code >= 0 else 128 - code, 'seconds': round(time.time() - t, 1)}
    with open(base + '.json', 'w') as f:
        json.dump(r, f)
    return n, r


os.makedirs(a.out, exist_ok=True)
if job.get('ctil') and a.part == 0:
    shutil.copy(ctil, a.out)
rows = []
with concurrent.futures.ThreadPoolExecutor(max(1, os.cpu_count() // 2)) as pool:
    for n, r in pool.map(one, job['parts'][a.part]):
        print('::group::exit %d, %.1f s: %s' % (r['exit'], r['seconds'], r['command']))
        for kind in ('out', 'err'):
            said = open(os.path.join(a.out, '%d.%s' % (n, kind)), encoding='utf-8', errors='replace').read()
            print(said[-20000:], end='' if said.endswith('\n') or not said else '\n')
        print('::endgroup::', flush=True)
        rows.append('| %d | %.1f | `%s` |' % (r['exit'], r['seconds'], r['command'].replace('|', '\\|')))
if os.environ.get('GITHUB_STEP_SUMMARY'):
    with open(os.environ['GITHUB_STEP_SUMMARY'], 'a') as f:
        f.write('\n'.join(['| exit | seconds | command |', '|---|---|---|', *rows]) + '\n')
