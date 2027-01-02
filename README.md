# xspe-ci

## For everybody who works on xspe: `far.py`

Runs the tools and golden tests of your tree of xspe on GitHub's machines, with your local commits and edits, without a push. Needs git, python3 and `gh auth login`.
Your own fork gives you your own runners and needs no right here:

1. `gh repo fork DraChimeraVee/xspe-ci --clone`, then once in the browser: your fork, tab Actions, "I understand my workflows, go ahead and enable them".
   (`plans.yml` has a timetable; GitHub leaves it off in a fork, and it can stay so.)
2. `export FAR_REPO=YOU/xspe-ci`, and in your tree of xspe, which has a remote that is `scarletnx/xspe`:

```
python3 PATH/TO/xspe-ci/far.py -- tools/ci/check-machines.py gba:sw
python3 PATH/TO/xspe-ci/far.py --tests '^eval_' --at COMMIT
```

The answer is the command's output and exit code; 125 means that it could not run. `--list FILE` runs many commands at once, `--help` says the rest.
Time: 45 to 60 s for a run beside the work itself, 25 s more for tests; the first run of new ctil sources builds ctil, about 100 s, then your fork keeps it.
Not every golden test goes there: one that needs a kit, a card or a generated file is named as "NOT RUN".
Everything in a run (the bundle, the commands, the output) is public.

## The workflows

A trial (2026-12-22): the light check of every machine of `scarletnx/xspe` on GitHub's machines instead of ours.

- `machines.yml`: main with the given pull requests merged in, through `tools/ci/check-machines.py`. By hand: `gh workflow run machines.yml -f prs="3851 3867" -f tag=x`.
- `tests.yml`: golden tests of xspe at one public commit, dealt out to up to 5 machines at once (`run-list.py`). agent-tools' `shared-test.py` starts it and
  reads the one artifact `results`; by hand it is no use without its list. Tests that are ctil on the tree's own files need ctil alone; every other one goes
  to a part with a configured build tree (`.github/actions/tree`, `tree.sh`, Ubuntu 26.04 with clang 23 and Mesa's drawn GPU) and runs through xspe's own
  `tools/ci/run-tests.py` (`run-tree.py`). `tests-not-there` names the tests that cannot run on these machines, with the reason.
- `tree.yml`: the kept build. Every hour, when the sources of xspe's main changed, it builds what those tests read and keeps ccache's files, ctil's runs and
  the searches as the cache that each such part begins with (`tree-key.sh` names it); the newest three stay.
- `sweep.yml`: commands of xspe's own tools (`tools/ci/*`, ctil) at one commit, with what is not pushed yet on top as a git bundle; a list goes
  out to up to 10 machines (`run-commands.py`); `golden.py` is its command for golden tests. By hand: `gh workflow run sweep.yml -f sha=<commit> -f list='tools/ci/access-sweep.py gba'`.
- `machines.yml` also lets xspe's menu read the tree (`menu-reads.sh`, 25 seconds: subleq, nx, ps3): the menu configures a kit with a reader of its own, which knows
  only the CMake commands that it was taught. `FAIL menu: ...` is the tree's fault; `FAIL menu, not by the tree: ...` the runner's.
- `machines.yml` has five jobs: the cards and platforms, the recompilers (`rec-cases.py` puts the longest first), and every machine in every mode in three
  parts (the machines name their modes themselves; a tree from before that leaves the three empty). Each case goes
  through ctil's run cache, so a run does only the cases that load something that changed.
- `windows.yml`: one lowered library test on a Windows machine (`lib-list.py` finds its files), and `win32.c` compiled for Windows 98 SE.
  By hand: `gh workflow run windows.yml -f sha=<commit> -f tag=x`.
- `mac.yml`: a kit built on a Mac (Apple Silicon) at one commit, and the tests of Metal and AIR that only a Mac can run. Its GPU is the one
  of Apple's virtual machines. By hand: `gh workflow run mac.yml -f sha=<commit> -f machine=nx -f gpu=mtl -f tag=x`.
- `dx12.yml`: one Direct3D 12 test program on a Windows machine, on WARP (no card), its summary naming the adapter that it took. By hand:
  `gh workflow run dx12.yml -f sha=<commit>` for `present_dx12_gpu`; another test by `-f test= -f like= -f last=` (the workflow's head says how).
- `plans.yml`: the plan searches of the kits in `plan-machines.txt` at one public commit, for x86-64-v3 and v4, znver4 and znver5, as the assets of a
  release `plans-<commit>`; xspe's `XSPE_PLAN_SET=auto` takes them and proves each plan again. Every half hour, and by `gh workflow run plans.yml -f
  main=true` after a landing, for the kits that xspe's main has reached since their last set. `kit-plans.sh` searches, `plan-set.py` packs and lists,
  `plan-lost.py` finds what a set lost, `plan-reads.py` lists the files it was searched from, a second machine builds from the set
  (`plans-kit.yml`: both for one kit), and `plan-publish.sh` publishes it. By hand: `gh workflow run plans.yml -f machines="ps3:hle ps3:mle"`.
  For a group that is about to land: `gh workflow run plans.yml -f sha=<its commit> -f base=<main's commit>`: the kits that base..sha reaches, for
  x86-64-v3, published as they are checked; the job "the landing may go" says when. `plan-watch.py` waits, publishes as sets come and chooses how
  many kits run at once. A base older than sha's merge base with main reaches more kits than the group does.
- `nightly.yml`: each night at 05:00 UTC the tests of one machine of `nightly-machines.txt` (the date says whose turn it is) at main's head,
  through `tests.yml`, plus full build-and-link checks (`nightly-kit.sh`, without running) of three non-PC kits (`horizon-nx`, `lv2-n64`,
  `android-n64`). `nightly.py` keeps the red ones in one comment on xspe's issue 4338, with the first red commit of what is newly red.
  A newly red test is run once more
  before the search (green then: not steady, listed apart), and a listed red that a night sees green is taken off whatever machine
  reported it. `nightly-only-there` names tests that are red only here. The workflow writes nothing to xspe: `python3 nightly.py --post`, on a machine
  with `gh` logged in, puts the last night's comment on the issue (post from the same account each time, it edits that account's comment).
  Its test is `test-nightly.py`.
- `ctil-key.sh`, `.github/actions/ctil`: the ctil that all use, built once for the same sources.
- No secrets, no games, firmware or keys. Kits, GPU runs and anything that needs a user's files stay on our own machines.
- `gh run list` shows what a run took.
