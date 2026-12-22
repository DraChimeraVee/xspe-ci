# xspe-ci

A trial (2026-12-22): the light check of every machine of `scarletnx/xspe` on GitHub's machines instead of ours.

- `machines.yml`: main with the given pull requests merged in, through `tools/ci/check-machines.py`. By hand: `gh workflow run machines.yml -f prs="3851 3867" -f tag=x`.
- `tests.yml`: golden tests of xspe at one public commit, dealt out to up to 10 machines (`run-list.py`). agent-tools' `shared-test.py` starts it and
  reads the one artifact `results`; by hand it is no use without its list.
- `machines.yml` has two jobs: the machines, and the machines with their recompiler (`rec-cases.py` puts the longest first). Each case goes
  through ctil's run cache, so a run does only the cases that load something that changed.
- `windows.yml`: one lowered library test on a Windows machine (`lib-list.py` finds its files), and `win32.c` compiled for Windows 98 SE.
  By hand: `gh workflow run windows.yml -f sha=<commit> -f tag=x`.
- `ctil-key.sh`, `.github/actions/ctil`: the ctil that all use, built once for the same sources.
- No secrets, no games, firmware or keys. Kits, GPU runs and anything that needs a user's files stay on our own machines.
- `gh run list` shows what a run took.
