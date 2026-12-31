#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""test-ctil-key.py: verify ctil-key.sh and far.Tree.ctil_key() agree, change on real ctil inputs, and stay stable on unrelated files."""
import os, subprocess, sys, tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import far


def git(repo, *args):
    return subprocess.run(
        ['git', '-C', repo, '-c', 'user.name=t', '-c', 'user.email=t@localhost', '-c', 'commit.gpgsign=false', *args],
        check=True, capture_output=True, text=True,
    ).stdout


def write(repo, rel, text):
    p = os.path.join(repo, rel)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, 'w') as f:
        f.write(text)


def keys(repo):
    sh = subprocess.run(['sh', os.path.join(HERE, 'ctil-key.sh')], cwd=repo, check=True, capture_output=True, text=True).stdout.strip()
    py = far.Tree(repo).ctil_key()
    assert len(sh) == 32 and sh == py, f'ctil-key.sh ({sh}) != far.Tree.ctil_key ({py})'
    return sh


def commit(repo, rel, text, msg):
    write(repo, rel, text)
    git(repo, 'add', rel)
    git(repo, 'commit', '-qm', msg)


def build_repo(root):
    files = {
        'CMakeLists.txt': 'cmake_minimum_required(VERSION 3.28)\nadd_subdirectory(tools/ctil)\n',
        'tools/ci/check-machines.py': '# stub\n',
        'cpmfile.json': '{"deps": []}\n',
        'tools/btil/src/main.c': '#include "ctilpool.h"\n#include "bans.h"\nint main(void) { return 0; }\n',
        'tools/ctil/CMakeLists.txt': (
            '# comment mentioning cmake/kit.cmake and cmake/planset.cmake\n'
            'set(ctil_id_files ${CMAKE_CURRENT_SOURCE_DIR}/resolute/common/ctilrt.h '
            '${CMAKE_CURRENT_SOURCE_DIR}/resolute/common/ctilpool.h)\n'
            'set(ctil_engine_lisp_satcore ${PROJECT_SOURCE_DIR}/src/isel/satcore.lisp)\n'
            'string(APPEND _kp_m "SCRIPT|${PROJECT_SOURCE_DIR}/cmake/grvspv.lisp\\n")\n'
            'add_custom_command(COMMAND cmake -P ${PROJECT_SOURCE_DIR}/cmake/ctilid.cmake)\n'
            'add_custom_command(COMMAND cmake -P ${PROJECT_SOURCE_DIR}/cmake/isplans.cmake)\n'
            'include(${PROJECT_SOURCE_DIR}/cmake/rsp.cmake)\n'
        ),
        'tools/ctil/host.cmake': 'include(${PROJECT_SOURCE_DIR}/cmake/buildcc.cmake)\n',
        'tools/ctil/host/CMakeLists.txt': 'project(ctil_host LANGUAGES C)\n',
        'tools/ctil/lisp/prelude.lisp': '(defpackage :cl)\n',
        'tools/ctil/c/eval.c': 'int ctil_eval(void) { return 0; }\n',
        'tools/ctil/src/eval.lisp': '(defun ev (x) x)\n',
        'tools/ctil/resolute/common/ctilrt.h': '#include "charset.h"\n',
        'tools/ctil/resolute/common/ctilpool.h': '#define CTIL_POOL 1\n',
        'tools/ctil/resolute/common/charset.h': '#define CHARSET 1\n',
        'tools/ctil/resolute/vulkan/bans.h': '#define BANS 1\n',
        'tools/ctil/resolute/vulkan/present.c': 'void present(void) {}\n',
        'tools/ctil/resolute/unix/unix.c': 'void unix_main(void) {}\n',
        'tools/ctil/resolute/window/winsdl.c': 'void winsdl(void) {}\n',
        'cmake/buildcc.cmake': '# buildcc\n',
        'cmake/buildmodel.cmake': '# buildmodel\n',
        'cmake/compilercheck.cmake': '# compilercheck\n',
        'cmake/costauto.cmake': '# costauto\n',
        'cmake/ctilcache.cmake': '# ctilcache\n',
        'cmake/ctilid.cmake': '# ctilid\n',
        'cmake/grvspv.lisp': '(load "src/isa/spirv/emit.lisp")\n',
        'cmake/hostcpu.c': 'int main(void) { return 0; }\n',
        'cmake/hostcpu.cmake': '# hostcpu\n',
        'cmake/hostisa.cmake': '# hostisa\n',
        'cmake/isplans.cmake': '# isplans\n',
        'cmake/kit.cmake': 'set(KIT_SRCS src/os/horizon/service/nvdrv.lisp src/present/vkcache.lisp)\n',
        'cmake/planset.cmake': '# planset\n',
        'cmake/rsp.cmake': '# rsp\n',
        'cmake/xccid.cmake': '# xccid\n',
        'src/isel/satcore.lisp': '(defun sat () t)\n',
        'src/isa/spirv/emit.lisp': '(defun emit-spv () t)\n',
        'src/os/horizon/service/nvdrv.lisp': '(defun nvdrv () nil)\n',
        'src/present/vkcache.lisp': '(defun vkcache () nil)\n',
        'src/sys/n64/rdpgrv.lisp': '(defun rdp () nil)\n',
    }
    for rel, text in files.items():
        write(root, rel, text)
    git(root, 'init', '-q')
    git(root, 'remote', 'add', 'origin', 'https://github.com/scarletnx/xspe')
    git(root, 'add', '.')
    git(root, 'commit', '-qm', 'base')
    git(root, 'update-ref', 'refs/remotes/origin/main', 'HEAD')


def main():
    failed = []
    def check(name, ok, detail=''):
        print('%s %s%s' % ('ok  ' if ok else 'FAIL', name, '' if ok else f': {detail}'))
        if not ok:
            failed.append(name)

    with tempfile.TemporaryDirectory(prefix='ctil-key-test-') as td:
        repo = os.path.join(td, 'xspe')
        build_repo(repo)
        base = keys(repo)
        check('ctil-key.sh matches far.Tree.ctil_key on base tree', bool(base))

        # 1. Unrelated files MUST NOT change the key
        unrelated = [
            'src/os/horizon/service/nvdrv.lisp',
            'src/present/vkcache.lisp',
            'src/sys/n64/rdpgrv.lisp',
            'cmake/kit.cmake',
            'cmake/planset.cmake',
            'tools/ctil/resolute/unix/unix.c',
            'tools/ctil/resolute/window/winsdl.c',
            'tools/ctil/resolute/vulkan/present.c',
            'cpmfile.json',
        ]
        for rel in unrelated:
            commit(repo, rel, open(os.path.join(repo, rel)).read() + '\n/* edit */\n', f'edit {rel}')
            k = keys(repo)
            check(f'unchanged on unrelated {rel}', k == base, f'{k} != {base}')

        # 2. Real ctil inputs MUST change the key
        real_inputs = [
            'tools/btil/src/main.c',
            'tools/ctil/CMakeLists.txt',
            'tools/ctil/c/eval.c',
            'tools/ctil/src/eval.lisp',
            'tools/ctil/lisp/prelude.lisp',
            'tools/ctil/resolute/common/ctilrt.h',
            'tools/ctil/resolute/common/ctilpool.h',
            'tools/ctil/resolute/common/charset.h',
            'tools/ctil/resolute/vulkan/bans.h',
            'cmake/ctilid.cmake',
            'cmake/grvspv.lisp',
            'cmake/compilercheck.cmake',
            'src/isel/satcore.lisp',
            'src/isa/spirv/emit.lisp',
        ]
        prev = base
        for rel in real_inputs:
            commit(repo, rel, open(os.path.join(repo, rel)).read() + '\n# edit\n', f'edit {rel}')
            k = keys(repo)
            check(f'changes on real input {rel}', k != prev, f'key stayed {k}')
            prev = k

        # 3. Dynamically tracks a newly included header from resolute/vulkan
        commit(repo, 'tools/ctil/resolute/vulkan/newgpupick.h', '#define NEW_GPU 1\n', 'add unused header')
        k_unused = keys(repo)
        check('unchanged when new unreferenced resolute header is added', k_unused == prev, f'{k_unused} != {prev}')
        commit(repo, 'tools/btil/src/main.c', open(os.path.join(repo, 'tools/btil/src/main.c')).read() + '\n#include "newgpupick.h"\n', 'include newgpupick.h')
        prev = keys(repo)
        commit(repo, 'tools/ctil/resolute/vulkan/newgpupick.h', '#define NEW_GPU 2\n', 'edit included newgpupick.h')
        k_used = keys(repo)
        check('dynamically tracks newly #include-d resolute header', k_used != prev, f'key stayed {k_used}')

        # 4. Minimal tree (like test-far.py World.tree) works cleanly
        mini = os.path.join(td, 'mini')
        write(mini, 'tools/ci/check-machines.py', '# stub\n')
        write(mini, 'tools/ctil/CMakeLists.txt', 'src/core/types.lisp\n')
        git(mini, 'init', '-q')
        git(mini, 'remote', 'add', 'origin', 'https://github.com/scarletnx/xspe')
        git(mini, 'add', '.')
        git(mini, 'commit', '-qm', 'mini')
        git(mini, 'update-ref', 'refs/remotes/origin/main', 'HEAD')
        check('minimal tree matches between sh and py', bool(keys(mini)))

    # Optional real xspe tree parity check when path given on CLI
    if len(sys.argv) > 1:
        k_real = keys(sys.argv[1])
        check(f'real repo parity ({sys.argv[1]})', bool(k_real))

    sys.exit(bool(failed))


if __name__ == '__main__':
    main()
