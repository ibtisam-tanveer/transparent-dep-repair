# EnvBench replay validation: an approximate, like-for-like re-score of the 104 passes

Status: run 2026-12-06 (re-runs the same day).
Task: `TASK_envbench_replay_validation.md`. Nothing here changes the in-place headline (104/329 = 31.6 %, `ENVBENCH_RESULTS.md`).

## 0. In plain words

The in-place 31.6 % scores the environment the tool built *in my image*. EnvBench scores differently: a setup **script** is run
from scratch in **their** image, then pyright counts missing imports. This task turned what the tool did on each of its 104
passing repositories into such a script, ran every script through EnvBench's own evaluation code in EnvBench's own image, and
re-scored.

**This is an approximate reconstruction, not an exact replay.** The saved results record the interpreter, the declared
dependency files and the agent's installs with their pinned versions, but not the versions the *declared* installs resolved
to, not their indirect dependencies, and not whether each single install worked (§8). Everything below is read with that in mind.

## 1. The result

| Scoring | Passes | Of 329 | Note |
|---|---:|---:|---|
| Paper, best configuration (Bash Agent, GPT-4o) | 22 | 6.69 % | different model, agent and budget |
| This tool, **in place** (headline, unchanged) | 104 | 31.61 % | my image, environment checked where it was built |
| This tool, **replayed from scratch in my image** | 101, **103** after one re-run | 30.70 %, **31.31 %** | EnvBench's harness; the 2 repositories that ran out of time passed with a 3,600 s limit |
| This tool, **replayed from scratch in EnvBench's image** | **103** | **31.31 %** | the like-for-like figure (approximate) |
| same, counting only repositories finished within 600 s | 97 | 29.48 % | emulation threat to validity, §4 |

Pass rule (EnvBench's own `evaluation/main.py` + `scripts/python_build.sh`): the container exits 0 **and** pyright reports 0
`reportMissingImports`. The denominator stays **329**; the 225 repositories the tool failed were not replayed and count as failures.

Of the 104 recorded passes, **103 survived** in EnvBench's image and **1 dropped** (§2). Survivors / 329 = **31.31 %**,
one repository (0.3 points) below the in-place figure.

## 2. What survived and what dropped

| | Count | Repositories |
|---|---:|---|
| Survived in EnvBench's image | 103 | includes all 8 "passed as is" and the 4 whose Python was lowered |
| Dropped | 1 | `flask-middleware/flask-security` |

**Why `flask-security` dropped** (same in both images, so it is not about the image). Its declared install is
`pip install /data/project`. EnvBench's wrapper creates a `build_output/` folder inside the repository *before* the script
runs; setuptools then finds two top-level folders (`build_output`, `flask_security`), cannot choose, and the build fails
(`Multiple top-level packages discovered in a flat-layout: ['build_output', 'flask_security']`). Without that install the
repository's own dependencies are missing: **16 missing imports** (`passlib` ×9, `flask_principal` ×6, `importlib_resources` ×1).
In place there was no `build_output/` folder. This is a real property of EnvBench's wrapper, not of my reconstruction, but a
script written for that wrapper (installing from a copy) would avoid it.

Its first attempt, in both images, failed for a different reason: a Docker-Desktop permission error on the repository
checkout (a Mac artefact of the fallback download, §8). That is not a configuration result; the table above uses its re-run.

No repository dropped because of a package "that needed my image's state", a conda/system dependency or a version that left
PyPI. 24 of the 104 scripts logged at least one failing step (`[replay] FAILED: ...`) and the repository still passed; the
20 whose declared-dependency step is recorded as failed in the original run all pass in EnvBench's image.

## 3. With and without code-edit-dependent passes

Only one pass involved a code edit: `qiboteam/qibocal` (it wrapped `import inotify` in `try/except`).
EnvBench's own approaches do not edit code, so this pass is flagged.

| Variant | qibocal in EnvBench's image | qibocal in my image |
|---|---|---|
| script with the recorded edit | pass (229 s) | pass (263 s) |
| **script without the edit** | **pass (200 s)** | **pass (155 s)** |

The edit is not needed in the replay (why was not investigated), so the rate is the same **with and
without** it: **103/329 = 31.31 %**. Excluding `qibocal` altogether would give 102/329 = 30.9 %.

## 4. Timeouts, reported separately

The harness runs on an Apple-silicon Mac with the `linux/amd64` image emulated, which is slower than native.
**A timeout here is not a failure to configure.** Facts:

- EnvBench's harness does not enforce 600 s strictly: it stops *reading logs* at 600 s but then waits up to 600 s more, and it never
  kills the container. A repository finishing at 1,000 s is scored as a pass.
- **EnvBench's image:** no repository timed out. Six passes took longer than 600 s:
  `diofant/diofant` 1,227 s, `bioimage-io/spec-bioimage-io` 1,092 s, `emdgroup/baybe` 1,127 s, `Mirascope/mirascope` 1,073 s,
  `facebookresearch/hydra` 816 s, `pydmd/pydmd` 664 s. Counting only those finished within 600 s gives 97/329 = 29.48 %.
- **My image:** two repositories hit the harness's own give-up (`Mirascope/mirascope` 1,282 s, `emdgroup/baybe` 1,206 s). Re-run
  once with a 3,600 s limit, **both passed** (1,350 s and 1,144 s). So these were emulation and time limit, not configuration.
  One container had to be killed by my watchdog after the harness stopped waiting.
- Median time per passing repository: 114 s (EnvBench's image), 111 s (mine).

## 5. The scoring is not vacuous: a negative control

Eight of the passing repositories were run through the same harness in EnvBench's image with a script that creates the
interpreter but installs **nothing** (the control is generated by `replay_script.control_inputs`). All eight failed the check:

| Repository | Missing imports |
|---|---:|
| gpflow/gpflow | 459 |
| vertica/verticapy | 603 |
| qiboteam/qibocal | 636 |
| pasqal-io/pulser | 311 |
| diofant/diofant | 222 |
| jazzband/wagtailmenus | 174 |
| posit-dev/great-tables | 115 |
| nonebot/nonebot2 | 87 |

So the 103 passes come from the installs, not from the check being unable to fail.

## 6. Both pyright versions

- **EnvBench's own pyright run** (the wrapper runs `pip install pyright` into the environment the script built, then
  `python -m pyright`): pyright reported **1.1.414** for 103 repositories and **1.1.368** for `vertica/verticapy` (not checked why;
  probably its own dependencies provide pyright). 1.1.414 is also the version of my in-place check, so the two coincide in this run.
- **Side measurement with pyright 1.1.414** (separate environment, so the environment under test is untouched): 96 repositories
  gave a count, **all equal to the official count**; 7 were skipped on purpose because the script had already used 300 s; 1 was
  unavailable. For verticapy the two versions agree.
- EnvBench's image has pyright **1.1.402** preinstalled, but the wrapper installs pyright into the replay environment, so that
  copy is not what scores. A third version (1.1.402) was not measured.

## 7. Special cases, flagged

| Case | What was done | Result (EnvBench's image) |
|---|---|---|
| `qiboteam/qibocal` code edit | edit applied in the main run; separate variant without it | pass either way (§3) |
| `wind-python/windpowerlib` `postBuild` | repository's `binder/postBuild` run from the project, as before (it succeeded then) | pass |
| `econ-ark/hark` `postBuild` | same script (it **failed** in the original run, and fails again; recorded, not hidden) | pass |
| `google/yapf` on Python 3.7 | EnvBench's image has no 3.7 (pyenv 3.8-3.13), so conda `python=3.7`; pip there is too old for the date limit, so its installs are **not date-limited** (the script says so) | pass |
| 4 repositories whose Python was lowered during the run | script built on the lowered interpreter from the start (3.11) | all 4 pass |
| 4 repositories with a blank install record (package name not recorded) | that step is written as a comment "NOT REPRODUCED", never guessed | all 4 pass |
| `jupyter/qtconsole` (`environment.yml`) | its pip entries are read from the repository file by the harness; the record does not hold them, so not replayed | pass |
| 6 repositories with conda fallback / system packages | conda installs with the recorded package names (versions not recorded, not date-limited) | all 6 pass |
| 8 "passed as is" | script = interpreter + declared dependency files, no agent actions | all 8 pass |

## 8. Every difference from EnvBench's exact setup (threats to validity)

1. **Approximate reconstruction.** Versions the declared installs resolved to, indirect dependencies, each install's success and
   exact conda versions were not recorded; they are reconstructed, not replayed.
2. **Date limit.** Every pip install is limited to releases published by 2026-11-24T23:59:59Z (end of the run week, 18-24 November)
   with `pip --uploaded-prior-to`; one cutoff for all repositories, not each repository's own run time. Not applied to conda installs,
   nor to `google/yapf`.
3. **Failing commands are tolerated** in the scripts (the original run tolerated them); EnvBench's wrapper would stop at the first error.
4. **Interpreter from conda-forge** (`python=X.Y`, latest patch), as in my image, not EnvBench's pyenv builds.
5. **Image.** `ghcr.io/jetbrains-research/envbench-python`, tag `latest` pulled 2026-12-06, image ID
   `sha256:84ce9883484e67a023e870e9a95fe46eec4e9e4564a66161abbb5665a22490f0` (the amd64 variant; the tag floats, so it may not be the image behind the paper). Ubuntu 22.04, root, default Python 3.13.2.
   "My image" is `repair-tool-runtime-envbench` plus `jq`, working directory `/data/project`, and **root** (the in-place run used a non-root user).
6. **Emulation.** `linux/amd64` under emulation on Apple silicon (Docker Desktop 29.8.2, 8 GB, 12 CPUs), two repositories at a time; §4.
7. **Harness code** is EnvBench's `evaluation/main.py` at commit `1ba2695018080df3a3606b100fc1dbfad96ea115`, unmodified. Around it:
   shallow checkouts of the pinned commits instead of full clones (so its downloader reused them), checkouts made user-writable
   (Docker Desktop on macOS refuses the wrapper's `chmod -R 777 .` on git's read-only files), and a watchdog for stragglers.
   `flask-security` (commit no longer on GitHub) came from EnvBench's own Hugging Face fallback.
8. **pyright** unpinned (as in EnvBench); §6.
9. **Only passes were replayed.** Repositories the tool failed count as failures, so 31.31 % is a lower bound on what a script from the same
   tool would score in EnvBench's image.
10. **One replay per repository,** no repeats, so no variance estimate; PyPI and conda contents on the day of the replay matter (conda not date-limited).
11. **The comparison with the paper's 6.69 % is now like-for-like in the scoring procedure only.** Model (Qwen3.6-35B-A3B vs GPT-4o), agent loop,
    step budget and run count still differ (`ENVBENCH_RESULTS.md` §9).

## 9. The honest reading

The number holds. Replayed from scratch in EnvBench's own image, 103 of the tool's 104 recorded passes survive:
**31.3 % of 329**, against 31.6 % in place. So the in-place scoring does **not** explain the gap to the paper's 6.69 %. What does is not tested here: the candidates are what
the tool does (installing and verifying packages one at a time against the check), the model and the budget. The caveats: this is an approximate reconstruction of the setups, produced by a tool that iterates against the same
check; it is a single replay under emulation; and it re-scores only the passes. It supports a defensible like-for-like figure of about **31 %**, not an exact one.

It also answers a question left open in `ENVBENCH_RESULTS.md` §12 (item 12): the 8 "passed as is" repositories, which failed EnvBench's
own baseline script, pass in EnvBench's own image with the tool's declared-dependency setup. So for these 8 the baseline failure is not
because they cannot be configured in that image.

## 10. A paragraph to fold into `ENVBENCH_RESULTS.md` §9 later

> **Replay validation (2026-12-06).** The tool's recorded setups for its 104 passes were rewritten as setup scripts (interpreter,
> declared dependency files, the agent's pinned installs in order; installs limited to releases up to 24 November) and run from
> scratch through EnvBench's own evaluation code in EnvBench's published image (linux/amd64, emulated). 103 of the 104 passed the
> check (exit 0, zero `reportMissingImports`), i.e. 103/329 = 31.3 %, against 31.6 % in place; the one drop (`flask-security`) is
> caused by the `build_output/` folder EnvBench's wrapper creates in the repository. The replay is an approximate reconstruction, not
> an exact replay: declared-install versions, indirect dependencies and exact conda versions were not recorded. A control that installs
> nothing fails all eight repositories tried, so the check can fail. The scoring procedure is now comparable with the paper's 6.69 %;
> the model, agent loop and budget still are not.

## 11. Reproduction and files

```bash
cd code
../.venv/bin/python evaluation/envbench_replay.py generate     # 105 scripts + manifest (offline)
../.venv/bin/python evaluation/envbench_replay.py run ours   --out evaluation/results/envbench_replay/ours
../.venv/bin/python evaluation/envbench_replay.py run theirs --out evaluation/results/envbench_replay/theirs
../.venv/bin/python evaluation/envbench_replay.py table        # per-repository table + headline counts
```

Needs Docker, their image, a Python environment for their harness (`evaluation/results/envbench_replay/venv`, packages: gitpython,
huggingface_hub, hydra-core, docker, jsonlines, pandas, tqdm, python-dotenv, requests, omegaconf) and their code checked out at the pinned commit.

| File | What |
|---|---|
| `evaluation/replay_script.py` | the script generator (and the negative control) |
| `evaluation/envbench_replay.py` | runs EnvBench's harness, scores, writes the table |
| `docker/Dockerfile.replay_ours` | my image plus `jq` and the working directory |
| `tests/test_replay_script.py`, `tests/test_envbench_replay.py` | offline tests (generation, scoring, watchdog rule, merge) |
| `../docs/envbench_replay_per_repo.csv` | per repository: in place, my image, EnvBench's image, times, flags, pyright |
| `evaluation/results/envbench_replay/` | (gitignored) scripts, per-repository harness output, `scores.json`, the run records (`*.sessions.jsonl`) |

The run records name the commit (`2667a5d` plus 12 uncommitted files under `code/` at the time), the image IDs, workers, timeouts and Docker
version; there is no model, so the model fields say "not applicable". These runs are not rows of `docs/RUN_LOG.md`.
