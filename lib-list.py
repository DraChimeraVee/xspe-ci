#!/usr/bin/env python3
"""The Lisp files of one lowered test of xspe's library, in their load order, one a line: core, lib, then the files named.

  lib-list.py OUT FILE...     (the xspe tree is the current folder)

src/files.cmake is a kit's. tools/ci/check-machines.py reads it with cmake -P for each machine, with stand-ins for what a build makes; that
script is taken as it is for one small machine, and the two lists of it that every library test is made of are written out."""
import importlib.util, os, subprocess, sys, tempfile

src, out, files = os.getcwd(), sys.argv[1], sys.argv[2:]
spec = importlib.util.spec_from_file_location('cm', os.path.join(src, 'tools/ci/check-machines.py'))
cm = importlib.util.module_from_spec(spec)
sys.modules['cm'] = cm
spec.loader.exec_module(cm)
with tempfile.TemporaryDirectory() as d:
    script = os.path.join(d, 'list.cmake')
    lists = os.path.join(d, 'lists')
    with open(script, 'w') as f:
        f.write(cm.RESOLVE_CMAKE + '\nif(NOT XSPE_CORE OR NOT XSPE_LIB)\n    message(FATAL_ERROR "src/files.cmake gives no XSPE_CORE or no XSPE_LIB")\nendif()\n'
                'string(JOIN "\\n" lists ${XSPE_CORE} ${XSPE_LIB})\nfile(WRITE "%s" "${lists}\\n")\n' % lists)
    subprocess.run(['cmake', '-DSRC=' + src, '-DBIN=' + d, '-DMACHINE=gba', '-DGPU=sw', '-DOUT=' + os.path.join(d, 'all'), '-P', script], check=True)
    names = open(lists).read().split()
missing = [x for x in names if d in x]
if missing:
    sys.exit('lib-list: made by a build, not in the tree: ' + ' '.join(missing))
with open(out, 'w') as f:
    f.write(''.join(x + '\n' for x in names + [os.path.join(src, x) for x in files]))
print('lib-list: %d files' % (len(names) + len(files)))
