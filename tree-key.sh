#!/bin/sh
# SPDX-License-Identifier: GPL-3.0-or-later
# tree-key.sh MACHINE: the name of the kept build of the xspe tree in this folder for the tests of MACHINE (.github/workflows/tree.yml):
# tree-keep1-MACHINE-<its ctil's sources>-<all that a build reads>, then -done, or -<the run> while searches are missing. The nearest one is that of
# the same ctil, by prefix.
m=$(printf %s "${1:?machine}" | tr -c 'a-z0-9_.-' _)
echo "tree-keep1-$m-$(sh "$(dirname "$0")/ctil-key.sh" | cut -c1-16)-$(git ls-tree -r HEAD -- src tests tools cmake CMakeLists.txt cpmfile.json | sha256sum | cut -c1-16)"
