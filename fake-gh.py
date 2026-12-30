#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""The gh that the tests of plan-publish.sh run: releases are folders of $FAKE_REL, a ref or a commit is a file of $FAKE_REL/git.
FAKE_FAIL=NAME: the download of the asset NAME fails, as a network that is down does."""
import hashlib, json, os, shutil, sys

rel = os.environ['FAKE_REL']
git = os.path.join(rel, 'git')
args = sys.argv[1:]


def after(flag):
    return args[args.index(flag) + 1]


def done(text=None):
    if text is not None:
        print(text)
    sys.exit(0)


if args[0] == 'release':
    verb, tag = args[1], os.path.join(rel, args[2])
    if verb == 'view':
        if not os.path.isdir(tag):
            sys.exit(1)
        done('\n'.join(sorted(os.listdir(tag))) if '--json' in args else None)
    if verb == 'create':
        os.makedirs(tag, exist_ok=True)
        done()
    if verb == 'download':
        src = os.path.join(tag, after('-p'))
        if after('-p') == os.environ.get('FAKE_FAIL') or not os.path.exists(src):
            sys.exit(1)
        shutil.copyfile(src, after('-O'))
        done()
    if verb == 'upload':
        os.makedirs(tag, exist_ok=True)
        with open(os.path.join(rel, 'uploads'), 'a') as log:
            for f in args[3:]:
                if f != '--clobber':
                    shutil.copyfile(f, os.path.join(tag, os.path.basename(f)))
                    log.write(args[2] + ' ' + os.path.basename(f) + '\n')
        done()
if args[0] == 'api':
    os.makedirs(git, exist_ok=True)
    fields = dict(a.split('=', 1) for i, a in enumerate(args) if i and args[i - 1] == '-f')
    path = next(a for a in args[1:] if a.startswith('repos/'))
    if path.endswith('/git/commits'):
        sha = hashlib.sha1(fields['message'].encode()).hexdigest()
        with open(os.path.join(git, sha), 'w') as fp:
            fp.write(fields['message'])
        done(sha)
    if '/git/commits/' in path:
        with open(os.path.join(git, path.rsplit('/', 1)[1])) as fp:
            done(fp.read())
    if '/commits/' in path:
        done('t' * 40)
    ref = os.path.join(git, 'ref-' + (fields['ref'][5:] if 'ref' in fields else path.split('/git/ref')[1].lstrip('s/')).replace('/', '-'))
    if path.endswith('/git/refs'):
        if os.path.exists(ref):
            sys.stderr.write('Reference already exists (HTTP 422)\n')
            sys.exit(1)
        with open(ref, 'w') as fp:
            fp.write(fields['sha'])
        done('{}')
    if not os.path.exists(ref):
        sys.exit(1)
    if '-X' in args:
        os.remove(ref)
        done()
    with open(ref) as fp:
        done(fp.read())
sys.exit('fake-gh.py: ' + ' '.join(args))
