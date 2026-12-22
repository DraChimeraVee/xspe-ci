# xspe-ci

A trial (2026-12-22): the light check of every machine of `scarletnx/xspe` on GitHub's machines instead of ours. Private while we try it.

- `machines.yml`: main with the given pull requests merged in, through `tools/ci/check-machines.py`. By hand: `gh workflow run machines.yml -f prs="3851 3867" -f tag=x`.
- No secrets, no games, firmware or keys. Kits, GPU runs and anything that needs a user's files stay on our own machines.
- A free account has 2,000 minutes a month for private repositories. `gh run list` shows what a run took.
