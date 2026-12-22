#!/bin/sh
# SPDX-License-Identifier: GPL-3.0-or-later
# ctil-key.sh: what the ctil of the xspe tree in this folder is made from, as one hash: the folders of its C and its build, and each
# source that those CMake files name (its engines are lowered from Lisp of src/core, src/isel and src/isa)
P=$(git grep -hoE 'src/[A-Za-z0-9_/.-]+\.(lisp|c|h)' HEAD -- tools/ctil/CMakeLists.txt tools/ctil/host.cmake 'cmake/*.cmake' 'cmake/*.lisp' | sort -u)
git ls-tree -r HEAD -- tools/btil tools/ctil cmake CMakeLists.txt cpmfile.json $P | sha256sum | cut -c1-32
