# EnvBench (Python) evaluation — the tool on all 329 repositories

Task: `TASK_envbench_evaluation.md`. Dataset: the Python subset of EnvBench (Eliseeva et al., arXiv:2503.14443), 329 repositories,
each pinned to one commit. Run: Docker `linux/amd64`, kiste `Qwen3.6-35B-A3B-MLX-8bit`, seed 42, the six levers (era levers off),
**all 329 repositories (no sampling)**, one run, one machine, tag `envbench_py_main` (plus a 7-repository retry, §4).
The EnvBench code and tests were committed and pushed earlier (commit `72ee2a2`, while the run was unfinished). This file, the retry
lists, the variance lists/script/tests (§10A) and `run_envbench.sh` are **not** committed. This file is the draft of the third-evaluation section of Chapter 6. Nothing has
been compiled into the thesis.

## 0. In plain words

- EnvBench asks one question per repository: after the environment is set up, does the type checker **pyright** still report an
  import it cannot find (`reportMissingImports`)? Zero such reports means the repository passes.
- On all 329 repositories the tool makes **104 pass (31.6 %)**. Of these, **96 were repaired** by the tool and **8 already passed
  before it did anything**. The 95 % interval for the plain proportion is 26.8–36.8 %.
- The EnvBench paper's best Python result is **22 of 329 (6.69 %)** (Bash Agent with GPT-4o). **This is not a like-for-like
  comparison and the thesis must not present it as a win**: I score the environment the tool built *in place*, not a setup script
  replayed in EnvBench's own image, I use a different (open-weights) model and a larger step budget, and 8 repositories pass with
  nothing done under my check (§9, §10). The number is a measurement of this tool on this benchmark under this scoring, nothing more.
- The tool is much better at *reducing* the problem than at *finishing* it: on the 323 repositories where both counts exist the
  median number of missing imports falls from **53 to 2**, and **95 of the 224 attempted failures end with 5 or fewer missing
  imports**. A pass needs zero.
- The failures are not all of one kind. About a fifth of the failures (49 of 224) are repositories where the tool installed nothing
  at all; 43 repositories are left with only the repository's own modules or generated files unresolved (installing cannot fix
  those); the rest are real packages the tool did not manage to install in the budget.
- A re-run of one repository for diagnosis gave a different result from the main run (167 missing imports left in the main run, 6
  in the re-run), so **single-run variation from the model's sampling is real and is not covered by the confidence interval** (§10).
- Cost: about 10.6 model calls and 48,000 tokens per repository on average (15.8 M tokens, 3,494 model calls for the 329), about
  6 minutes of worker time per repository (median 3.7 minutes).
- Things to verify before this goes into the thesis are listed in §12.

## 1. Dataset and scoping

| Item | Value |
|---|---|
| Dataset | EnvBench (Eliseeva et al., arXiv:2503.14443), Hugging Face `JetBrains-Research/EnvBench`, split `python_baseline_failure` |
| Hugging Face revision | `d1e96e6b10335cad40ac7b4f709f46a2c579765a` |
| EnvBench code read | `github.com/JetBrains-Research/EnvBench` at commit `1ba2695018080df3a3606b100fc1dbfad96ea115` |
| Repositories | **329 Python** (matches the paper and README); one pinned commit each |
| Fingerprint | SHA-256 over `repository@commit` lines, sorted: `3e204dc13b28a5c84a0ea8d962a92ecaa7cf226585dd9d1071f46eeb964113ec` |
| Prepared list | `evaluation/samples/envbench_py_all.csv` (+ `.meta.json`, `.fetch_check.json`), built by `evaluation/envbench_prepare.py` |
| pyright | version 1.1.414, baked into the run image (`docker/Dockerfile.envbench`), so the check is offline and fixed |
| Scoping | **Python subset only.** EnvBench's JVM subset (Java/Kotlin, 665 of its 994 repositories) is out of scope for a Python-only tool and was not run. |

The split name matters: these 329 are the Python repositories that EnvBench's own deterministic baseline script **could not**
configure (the paper's filter for a "genuine configuration challenge"). They are therefore harder than a random Python repository.

The repositories are untrusted code. The list was downloaded by hand into a separate directory outside the repository; every
repository is fetched into a temporary directory, copied into a Docker container, and executed only there. The language model
stays on the host.

## 2. How a repository becomes a target

EnvBench scores a Python repository like this (read in `evaluation/scripts/python_build.sh` and `evaluation/main.py`): after the
setup script has run in a fresh container, run `python -m pyright /data/project --level error --outputjson`, count the
diagnostics whose rule is `reportMissingImports`, and call the repository a success when the exit code is 0 and the count is 0.

The existing harness repairs a *file that fails when run*. To reuse it unchanged, the EnvBench check is made that file:

- `evaluation/envbench_check.py` is copied into the repository root as `envbench_check.py` and is the repository's single target.
  Running it runs **the same pyright command** (`pyright <repo> --level error --outputjson --pythonpath <the environment's python>`)
  and counts the same rule. It exits 0 when the count is zero and 1 otherwise; exit 3 means the check itself could not run.
- When it fails, it prints the unresolved modules (most frequent first) and ends with a short exception line
  (`ModuleNotFoundError: No module named 'x' [EnvBench check: N missing-import diagnostics, M modules]`), so the agent loop
  can treat it like any failing script: name the missing module, look the package up, install it, run the check again.
- Modules the repository itself provides (a directory or `.py` file of that name anywhere in the repository) are not named as
  packages to install, because installing one of that name would shadow the repository's own code.
- The agent is **not allowed to edit** the check file (`REPAIR_TOOL_NO_EDIT=envbench_check.py`).
- "Fixed" therefore means exactly: **EnvBench's check finds no missing import in the environment the tool built.**

Repositories are fetched as one pinned commit (`pinned:<40-hex sha>:<github url>`; a blob-less shallow fetch that keeps a one-commit
`.git`, so the harness's default era cap — reactive installs are not newer than the repository's last commit date — still works).
Where a repository has more than 500 media files a lean checkout omits them (e.g. `microsoft/torchgeo`, `johnsnowlabs/nlu`); where
GitHub no longer serves a commit the Hugging Face archive is used (squashed to one commit, date kept). GitHub still served
327 of 329 pinned commits when checked.

Changes made to the existing code to support this (all covered by `tests/test_envbench.py`, 33 offline tests): the `pinned:` source,
injection of the check, three opt-in environment switches in `repair_tool/runtime.py` (image override, a longer per-run timeout,
protection of the check file), and a copy that skips dangling symlinks in `repair_tool/venv_manager.py`.

## 3. The model, levers and budgets

| Item | Value |
|---|---|
| Model | kiste `Qwen3.6-35B-A3B-MLX-8bit` (open weights, on the host); the EnvBench paper's best result uses GPT-4o |
| Levers on | `downgrade, conda_fallback, system_deps, interpreter_down, bounded_fallback, code_forward` |
| Era levers | off (a separate variant can be run later). The harness's default era cap on reactive installs (to the repository's last commit date) is baseline behaviour and stays on. |
| Seed | 42 (no sampling here, so it only fixes the processing order) |
| Step cap | 150 tool calls per repository. The first attempt used 30 and was stopped (§4): the cap counts tool calls, not model turns, and the model can batch several calls in one turn, so 30 tool calls understated the tool. EnvBench's 30 iterations are model turns. |
| Time budget | 20 min × 1 target file × container scale 3.0 = **60 min** of working time per repository, plus a kill buffer (hard limit about 3 h 20 min) |
| Per-run timeouts | 400 s × 3.0 = 1,200 s for one run of the check; pyright's own timeout 1,100 s |
| Stuck detection | stop after 3 steps without progress (default) |
| Workers | 3 in parallel (the retry: 1) |
| Platform | Docker `linux/amd64` on an Apple-silicon machine (emulated), image `repair-tool-runtime-envbench:1-linux-amd64` (id `sha256:4df064013f91…`) |
| Environment | the container runs as a non-root user; system packages can only come through the conda route (`system_deps`) |

The run configuration, the SHA-256 of every run-critical file and the exact command are recorded in
`evaluation/results/envbench_py_main.config.json` (git head `25a2f2d…` when the run started; the files' hashes are unchanged in the
later commit `72ee2a2`).

## 4. What was run, and what was not

- **Main run, `envbench_py_main`:** all 329 repositories, started 2026-11-18. The run was paused and resumed several times (18, 19,
  21, 23 and 24 November); each resume skipped the repositories already finished and redid the ones that were mid-run. The code,
  image and settings did not change between resumes. Result rows: 329 (325 attempted at that point; 4 had stopped on a model-call
  failure).
- **Retry, `envbench_py_retry`:** the 7 repositories that ended for technical reasons, one worker at a time. 4 stopped on
  "LLM call failed: the response contained no choices" (`fonttools/fontbakery`, `naomiproject/naomi`, `johnsnowlabs/nlu`,
  `astropy/regions`), 2 had pyright crash (exit 247, probably memory with three workers in parallel: `theislab/cellrank`,
  `microsoft/torchgeo`), and 1 had its check file missing (`skrub-data/skrub`, see below). **The retry produced no new pass.**
  Six now ran to the end of the loop; `johnsnowlabs/nlu` stopped on the model-call failure again. Where a repository appears in both
  files the retry row is used.
- **Left as they are** (not retried): `ciscotestautomation/genieparser` (a very large repository; pyright did not finish within
  1,100 s under emulation) and `nschloe/meshio` (needs a commercial licence key at import). Both stay in the 329 as failures.
- **`skrub-data/skrub`, a side result:** the tool runs a repository's Binder `postBuild` script after setup, and skrub's
  (`.binder/postBuild`) does `find . -delete` on the whole working directory, which removes the check file. A single re-run with
  `--no-postbuild` (tag `envbench_py_skrub_nopostbuild`; EnvBench's own scoring never runs `postBuild`) fails too (105 missing
  imports down to 5). So this does not change the headline, and the headline keeps the pre-declared configuration.
- **A first attempt with a step cap of 30 (22 repositories, `envbench_py_cap30_aborted`) was stopped and discarded.** It is kept in
  the results directory only as a record. It is not part of any number here.
- **Not run:** the JVM subset; an era-levers variant; the replay of a setup script in EnvBench's image (§9); several runs per
  repository.
- **Failures counted as failures, in the denominator.** A repository that did not run counts as not passed; nothing was dropped.
  The final state is 328 attempted and 1 not run (`johnsnowlabs/nlu`).

## 5. Definition of success

Three definitions are reported for every dataset in this thesis; here they coincide or do not apply:

| Definition | For EnvBench | Value |
|---|---|---|
| **EnvBench-metric (primary):** the check finds zero `reportMissingImports` | exactly EnvBench's pass rule, applied in place | **104/329 = 31.61 %** |
| **Import-resolved** (the original import error is gone, other errors allowed) | identical by construction: the only thing the check tests is imports | 104/329 |
| **Strict (the program runs to the end)** | not applicable: the repositories are not run, only analysed | n/a |

The denominator is the **whole list of 329**. For a full list this is a plain proportion; the 95 % Wilson interval is shown for
reference only (26.8–36.8 %) and treats the 329 as a sample of a wider population of repositories. Among the 328 attempted:
104/328 = 31.7 % (26.9–36.9 %). The interval does **not** cover run-to-run variation of the model (§10).

## 6. Results

### 6.1 Outcome buckets (all 329)

| Bucket | Repositories | Share |
|---|---|---|
| passed — repaired by the tool | 96 | 29.2 % |
| passed as is (nothing needed) | 8 | 2.4 % |
| failed — missing third-party imports remain | 178 | 54.1 % |
| failed — only repository-local or generated imports left | 43 | 13.1 % |
| failed — other (`meshio` licence key; `skrub` postBuild) | 2 | 0.6 % |
| failed — the check could not run (`genieparser`, pyright timed out) | 1 | 0.3 % |
| not run (`nlu`, model-call failure) | 1 | 0.3 % |

The 8 repositories that pass as is: `conda-forge/staged-recipes`, `eastsidepreparatoryschool/epschedule`, `google/yapf`,
`mov-cli/mov-cli`, `scott-griffiths/bitstring`, `zostera/django-bootstrap3`, `-bootstrap4`, `-bootstrap5`. They are in the
"baseline failure" list because EnvBench's own script failed on them in its own image; in my environment they have no
unresolved import. This is a visible sign that the two scorings are not the same thing (§9).

### 6.2 Progress on the missing-import count

On the 323 repositories where both a first and a last count exist, the tool **reduced the count in 254**; median **53 → 2**.
**159 of those 254 are still not passing.** 95 of the 224 attempted failures end with five or fewer missing imports. Pass rate by
the size of the problem the tool started with:

| Missing imports at the start | Repositories | Passed | Share |
|---|---|---|---|
| 0 | 8 | 8 | 100 % |
| 1–10 | 42 | 24 | 57 % |
| 11–50 | 104 | 40 | 38 % |
| 51–200 | 97 | 22 | 23 % |
| more than 200 | 75 | 9 | 12 % |

(3 repositories have no start count: `nlu` (not run), `genieparser` (pyright timed out) and `skrub` (the check file was deleted
by the repository's own `postBuild` before it ever ran).)

### 6.3 Why the 224 attempted failures failed

- **49 repositories: the tool installed nothing at all** (47 stopped on no-progress, 1 on the step cap; median 9 model calls,
  median 119 missing imports at the start). Many of these end on `pytest` (17 repositories name `pytest` as the first unresolved
  module). A diagnostic re-run of one of them (`python-openapi/openapi-core`) went from 167 to 6 missing imports with installs of
  pytest, flask, django, falcon, starlette, aiohttp and others; the main run on the same repository stayed at 167. So at least part
  of this group is the model stopping early by chance, not a property of the repository (§10).
- **43 repositories: only repository-local or relative imports are unresolved** (final exception `ImportError`; the check names
  nothing installable). Installing a package cannot fix these. I did not look at what the modules are beyond that.
- **178 repositories: third-party modules still unresolved** (final exception `ModuleNotFoundError`). The most frequent first-named
  modules at the end: `pytest` 17, `torch` 6, `git` 4, `StringIO` 4, `numpy` 4, `sublime` 3, `django` 3, `Queue` 3, `backports` 3.
  `StringIO` and `Queue` are Python 2 standard-library names; `sublime`, `bpy` and `jnius` belong to host applications. The
  reading is by name only.
- **Large repositories:** the pass rate falls with the size of the problem (§6.2), and the largest ones are slow to check under
  emulation (`theislab/cellrank`: 6,610 s and no pass; `genieparser`: pyright did not finish).

### 6.4 Interpreter the tool ended on

| Python | Repositories | Passed |
|---|---|---|
| 3.12 (the image default) | 312 | 102 |
| 3.11 | 4 | 1 |
| 3.10 | 4 | 0 |
| 3.9 | 4 | 0 |
| 3.8 | 3 | 0 |
| 3.7 | 2 | 1 |

The interpreter ladder moved only 17 repositories off the default, and the strata are too small to say anything about them. The
interpreter lever contributed 4 of the 96 repairs (§7). I used only the repository name and commit from the dataset entries, so
there is no stratification by a "required Python version" here.

### 6.5 Declared dependency file the setup started from

| File(s) | Repositories | Passed |
|---|---|---|
| `pyproject.toml` only | 114 | 41 (36 %) |
| `setup.py` only | 58 | 10 (17 %) |
| `requirements.txt` only | 44 | 13 (30 %) |
| `docs/requirements.txt` + `pyproject.toml` | 24 | 11 |
| none found | 5 | 1 |

(The full table of combinations is in the analysis output.) Repositories that only have a `setup.py` do worst; that is a pattern
worth a sentence, not a finding.

## 7. Provenance and confidence of the fixes

For the 96 repaired repositories (the 8 that passed as is have no fix action):

| Measure | Value |
|---|---|
| Fix actions in total | 717 |
| **Registry-grounded** (the package name was resolved from package-registry metadata) | **633 (88.3 %)** |
| **Model-proposed** (the model's suggestion, not checked against a registry) | **84 (11.7 %)** |
| Repositories whose every action was registry-grounded | 69 of 96 (71.9 %) |
| Lowest confidence over a repository's actions | high 61, medium-high 11, medium 12, low 12 |
| Tools used (repositories) | `install_package` 96, `lower_python` 4, `edit_code` 1, `downgrade_search` 1 |
| Levers that acted (repositories) | `conda_fallback` 5, `interpreter_down` 4, `system_deps` 1, `downgrade` 1 |

The thesis's point (Chapter 1) is not the rate but what the report says about each fix: here nine in ten fix actions are
registry-grounded and the 12 % that are the model's proposals are labelled as such.

One case needs a look before it is quoted: in the repaired `qiboteam/qibocal` there is one `edit_code` action (wrapping
`import inotify` in a try/except, low confidence, unverified). The pass came from the later registry-grounded, verified install of
`inotify==0.2.10`. The edit's target was not checked (§12).

## 8. Cost

| Measure | Value |
|---|---|
| Model calls | 3,494 in total; mean 10.6, median 11, max 32 per repository |
| Tokens | 15,767,673 in total; mean 47,926, median 39,184, max 438,503 per repository |
| Worker time per repository | mean 380 s, median 220 s, max 8,911 s; 125,125 s (34.8 h) in total |
| Calls per repaired repository | mean 6.6 (median 5, max 21) |
| Calls per unrepaired repository | mean 12.8 (median 12, max 32) |
| Stop reasons | fixed 96, no-progress 213, step cap 9, model stopped 2, no action needed 8 |

EnvBench's Bash Agent gets 30 iterations (model turns). The tool used 10.6 model calls on average (median 11, maximum 32), so the
loop was nowhere near a limit in most cases; the usual end is the stuck-detection (213 of 329), not the budget. Elapsed (wall-clock) time was several days because the run was paused and resumed many times
and the three workers share one laptop.

## 9. Comparison with the EnvBench paper (Table 1, Python)

| Approach | Passed | pass@1 | Source |
|---|---|---|---|
| Zero-shot LLM, GPT-4o-mini | 15/329 | 4.56 % | Eliseeva et al., arXiv:2503.14443v1, Table 1 |
| Installamatic Agent, GPT-4o-mini | 9/329 | 2.74 % | same |
| Installamatic Agent, GPT-4o | 16/329 | 4.86 % | same |
| Zero-shot LLM, GPT-4o | 18/329 | 5.47 % | same |
| Bash Agent, GPT-4o-mini | 18/329 | 5.47 % | same |
| Bash Agent, GPT-4o (best reported) | 22/329 | 6.69 % | same |
| **This tool**, six levers, Qwen3.6-35B-A3B, one run | **104/329** | **31.61 %** | this run (in-place scoring; see below) |

(The paper's baseline script sets up 62 of the Python repositories that reached it, 15.9 %; the 329 are those it could not set up.)

**Why this cannot be read as "the tool is five times better than the best published result":**

1. **Different scoring.** EnvBench has the model write a setup script and replays that script in a fresh container of its own
   image (Ubuntu 22.04, root, pyenv 3.8–3.13, conda, poetry, uv, build tools); pyright then checks the result. I let the tool
   build an environment in my image (non-root user, Python 3.12 default) and run pyright against that environment in place. A tool
   that can install packages *directly* has an easier job than one that must produce a script that does it from scratch.
2. **Different model, different budget.** Qwen3.6-35B-A3B on a different agent loop, up to 150 tool calls, against GPT-4o with 30
   iterations and a 300 s per-command timeout.
3. **Different pyright.** 1.1.414, fixed; EnvBench installs pyright unpinned at evaluation time.
4. **A "baseline failure" list that is not entirely unconfigurable under my check:** 8 repositories need nothing.
5. **One run.** The paper states no number of runs per configuration: Table 1 gives no standard deviation and Section 4.1 defines
   pass@1 only as "a binary measure of success" (checked 2026-12-01 over the whole arXiv v1 HTML text; see §12 item 1). The
   comparison therefore sets my single run against a figure whose own run count is unknown.
6. **No replay validation.** I did not turn the tool's installs into a setup script and replay it in EnvBench's image.

What the comparison does support: on a benchmark where the best published agent configures about one repository in fifteen under
its scoring, a tool that installs and verifies packages one at a time reaches zero missing imports in about one in three under a
more generous scoring, and ends a further 95 repositories within five missing imports. Whether the gap survives a replay in
EnvBench's image is the open question.

## 10. Honest reading

- **The result is a measurement under a particular scoring, not a record.** The gap to the paper is large enough to be interesting
  and the differences in §9 are large enough that I would not put the two in one bar chart without the caveats next to it.
- **The result has single-run variance that the interval does not show.** The same repository ended at 167 missing imports in the
  main run and at 6 in a diagnostic re-run under the same configuration. With 49 repositories on which the tool installed nothing,
  a second run could move the headline by a few points either way. One run with one seed is what was done; several runs per
  repository would be the proper fix and would multiply the cost by the number of runs. The follow-up in §10A measured part of
  this: a second attempt on the 47 no-install repositories gives at most +2 passes (106/329 = 32.2 %, an upper bound), and three
  more runs of a 30-repository sample keep the pass count at 7–8. The headline stays 104/329.
- **The tool is strong at the common case and weak at the large case.** Pass rate falls from 57 % (1–10 missing imports at the
  start) to 12 % (more than 200). The biggest repositories are also the ones that are slow to check under emulation.
- **Many "failures" are close.** 95 of the 224 failures end with five or fewer missing imports; most of them are a handful of
  packages or repository-local modules away from zero. A pass criterion of "zero" is strict.
- **Some failures are not packaging problems.** Python 2 standard-library names, host-application modules (Sublime, Blender),
  generated code, and a licence-protected package (`meshio`'s `optimesh`) cannot be fixed by an install.
- **Some failures are the harness's, not the tool's.** `genieparser` (pyright timeout under emulation), `skrub` (postBuild wipes the
  repository), `nlu` (model-call failure twice) are infrastructure or scale limits. They stay counted as failures.
- **It does not affect the thesis's claim.** The claim is about transparency: what each fix says about where it came from and how
  sure the tool is. 88 % of the fix actions here are registry-grounded and labelled.
- **Relation to the other two evaluations.** On the GigaScience notebooks about two-thirds of the failures were outside what
  dependency repair can fix (the GigaScience evaluation; `TODO` cite the exact section and figure). Whether that share is specific
  to scientific notebooks, or a more general property of dependency repair, is an open question — see HG2.9K §7; EnvBench cannot
  speak to it, since its check tests only imports and nothing here is out of scope by construction. On HG2.9K (single-file gists) the
  tool resolves 33.0 % (43.8 % on the Python 3 part). EnvBench is repository-scale, which is the setting the tool was built for.
- **The grounding / knowledge-graph experiment has a clean baseline here.** The same 329 repositories, seed and command with
  a new tag give the "ours" line for "ours vs ours+grounding": `evaluation/run_envbench.sh <new_tag> 0 3`. Only the lever or
  knowledge-graph setting should differ.

## 10A. Run-to-run variance and the 49 no-install repositories

Task: `TASK_envbench_variance.md`. **The headline does not change: 104/329 = 31.6 %.** Everything below is a follow-up on the
same configuration (six levers, seed 42, Docker, model, budgets, `--max-steps-per-file 150`; the command differs only in list and
tag — `evaluation/envbench_variance.py record-config` stores each command next to its results). Model-side randomness is not
controlled by the seed (the seed fixes sampling and ordering, not the model's answers), so a repeated run can differ.

### In plain words

- Part A asked: "if the 49 repositories on which the tool installed nothing are given a second attempt, does it still do nothing?"
  Answer: about half the time. Of the 46 that ran, 23 did something the second time (2 now pass, 21 end with fewer missing
  imports), 23 again did nothing. Giving up early is therefore partly chance, not only a property of the repository.
- Part B asked: "if the same 30 repositories are run three more times, do the passes stay the same?" Answer: mostly. 7 of the 30
  passed in all three runs, 21 in none, 2 in some runs only. The pass count per run was 8, 7, 8 (main run: 8).
- Together: the single-run headline is a fair figure, but a repeat run would move it by a few repositories, not by tens of points.
  This is counts on small, non-random samples; it is **not** a confidence interval for the 329.

### Part A — second attempt on the repositories that installed nothing

List: the 49 attempted failures with zero fix actions (`envbench_py_nothing49.csv`); the re-run list leaves out `skrub` (its own
postBuild script deletes the working directory, deterministic) and `genieparser` (pyright cannot finish under emulation),
47 repositories (`envbench_py_nothing49_rerun.csv`). Tag `envbench_py_rerun49`, one attempt each.

| Outcome of the second attempt | Repositories |
|---|---|
| now **pass** (`benadida/helios-server` 158 → 0, `uriyyo/fastapi-pagination` 306 → 0) | 2 |
| missing-import count **reduced**, not passing | 21 |
| did something, count not reduced | 0 |
| **still did nothing** | 23 |
| did not run | 1 (`facebookresearch/nevergrad`) |

- Median missing imports left: **122 → 33** (first attempt → second attempt).
- `nevergrad` did not run twice: the first attempt ended on a connection error (VPN), the separate re-run
  (`envbench_py_rerun49_nevergrad`) after 626 s on "LLM call failed: the response contained no choices" — the same message that
  stopped `nlu` twice. Counted as not run, not as a result.
- **Upper bound, not the headline.** Adding the 2 newly passing repositories to the 104 gives 106/329 = 32.2 %. This is the best of
  two attempts on the failures only, and an upper bound: the repositories were chosen because the first attempt went badly, so a
  second attempt looks better by chance alone (regression to the mean). The 104 passes were not re-run, so no pass could turn into
  a failure here; Part B is what shows that direction.
- One odd row: `hazyresearch/meerkat` went from 87 to 358 missing imports with zero fix actions (and stayed at 358 in all three
  Part B runs). The check itself or the environment differed between the main run and later runs; not investigated (`TODO verify`).
- Per-repository table: `analyze-a` output (`evaluation/results/envbench_py_rerun49.variance_a.json`); the large movers were
  `getsentry/sentry-python` 587 → 15, `rollbar/pyrollbar` 539 → 6, `ourresearch/oadoi` 215 → 14, `elifesciences/elife-bot` 265 → 1,
  `python-openapi/openapi-core` 167 → 5, `spec-first/connexion` 35 → 1, `google-deepmind/acme` 1047 → 348.

### Part B — three more runs of 30 repositories

Sample (`envbench_py_variance30.csv`, seeded, stratified by the main-run outcome, **not random**): 3 large (more than 200 missing at
the start), 6 "installed nothing", 7 near misses (1–5 missing at the end), 8 passed, 6 other failures. Excluded beforehand:
`genieparser`, `nlu`, `skrub`, `cellrank`, `meshio` (known infrastructure limits) and every repository that took more than 1800 s in
the main run (they would not fit three more times in the time available). The sample is therefore biased towards repositories
that finish quickly. Tags `envbench_py_var_run1/2/3`.

| Run | Passed (of 30) |
|---|---|
| run 1 | 8 |
| run 2 | 7 |
| run 3 | 8 |
| main run (same 30) | 8 |

Per repository, in how many of the 3 runs it passed: **3 of 3: 7**, 2 of 3: 0, 1 of 3: 2 (`menpo/menpo`, `psf/pyperf`), **0 of 3: 21**.

- pass@1, mean over the 3 runs: 23/90 = **25.6 %** of this sample; pass@3 (at least one run): 9/30 = 30.0 %. These describe this
  sample only.
- **Two-sided reading.** Of the 8 repositories that passed in the main run, 7 passed in all three further runs and one
  (`mopidy/mopidy`: 59, 1, 1 missing) in none — so passes can be lost as well as gained. Of the 22 that failed in the main run, 2
  passed in one run each (2 of 66 repository-runs = 3 %). Across the four runs the pass count stays at 7–8; losses and gains
  roughly cancel on this sample.
- **Where the variance sits.** Most of it is not pass/fail but the number of missing imports at the end: for example
  `kevinmusgrave/pytorch-metric-learning` 1 / 199 / 2 / 2 (main / runs 1–3), `qiboteam/qibo` 5 / 5 / 102 / 102,
  `ethereum/py-evm` 7 / 7 / 103 / 7, `gazzolalab/miv-os` 1 / 18 / 1 / 1, `mopidy/mopidy` 0 / 59 / 1 / 1. A big jump with few actions
  usually means one install step failed or was skipped in that run.
- **"Installs nothing" is stochastic.** In the 6 "installed nothing" repositories the tool did nothing in 11 of 18 repository-runs;
  `elifesciences/elife-bot` (265 missing in the main run) ended at 1 in all three runs, `acme` and `quacc` did something in one run
  of three. None of the six passed in any run.
- **Four cells ended on a model-server error and count as not passed:** `qiboteam/qibo` run 2, `oarriaga/paz` run 2 and
  `diefenbach/django-lfs` run 2 ("Request timed out", about 600–1060 s each), `menpo/menpo` run 3 ("the response contained no
  choices"). They are not model variance but server behaviour; `menpo` is one of the two flippers (0, 2, 245 missing) and its run-3
  cell is one of these errors, so it still flips (1 of 2 error-free runs) — `pyperf` flips with no error (2, 2, 0). Without the
  four cells pass@1 would be 23/86 = 26.7 %.
- Per-stratum passes over all runs: repaired 21 of 24, near miss 1 of 21, large 1 of 9, installed-nothing 0 of 18, other failure 0
  of 18 (`evaluation/results/envbench_py_var_run1.variance_b.json`).

### Caveats

- 30 and 47 repositories are counts; do not read percentages from them as precise rates, and do not extrapolate to 329.
- The sample is selected by the main-run outcome, so the share of passers in it (8 of 30) is not the share in the dataset.
- One more run per repository was never done on the 104 passers or on the remaining failures; the claim "a repeat changes the
  headline by a few repositories" rests on Part A (+2 of 47, upper bound) and Part B (±1–2 of 30).
- A first attempt of Parts A and B was **invalid**: the university VPN was off, every repository failed at its first model call
  within seconds ("Connection error"), and the harness still reported "0 errored". Those files were moved to
  `evaluation/results/invalid_no_llm_connection/` and redone; the launcher now checks the model server and refuses to start if
  it cannot be reached. One later `nevergrad` row had the same cause and is the re-run above.
- Not done: the optional exploratory §4 of the task (raise the no-progress limit on about ten of the 49). Not run, not planned
  unless asked.

## 11. Reproduction

```bash
# 1. dataset (outside the repository), pinned revision
curl -L -o ../datasets/envbench_data/python_baseline_failure.jsonl \
  https://huggingface.co/datasets/JetBrains-Research/EnvBench/resolve/d1e96e6b10335cad40ac7b4f709f46a2c579765a/splits/python_baseline_failure.jsonl
python evaluation/envbench_prepare.py --dataset-file ../datasets/envbench_data/python_baseline_failure.jsonl \
  --hf-revision d1e96e6b10335cad40ac7b4f709f46a2c579765a --code-commit 1ba2695018080df3a3606b100fc1dbfad96ea115
# 2. image
docker build --platform linux/amd64 -f docker/Dockerfile.envbench -t repair-tool-runtime-envbench:1-linux-amd64 .
# 3. the run (resumes from its checkpoint when the same tag is used again)
evaluation/run_envbench.sh envbench_py_main 0 3
# 4. the analysis (several result files can be merged; the last row for a repository wins)
python evaluation/analyze_envbench.py evaluation/results/envbench_py_main.jsonl evaluation/results/envbench_py_retry.jsonl
```

(Step 2 assumes the base image `repair-tool-runtime:1-linux-amd64` exists; see `docker/`.)

## 12. For the author: what to verify, and what is still `TODO verify`

Checked against the EnvBench code and paper during this task: the pass rule (exit code 0 and zero `reportMissingImports`
diagnostics, read in `evaluation/scripts/python_build.sh`, `evaluation/main.py`, `analysis/analyze_results.py`), the Bash Agent's 30
iterations / 300 s command / 600 s container limits, and the six Python rows of Table 1.

Still open:

*Verification pass 2026-12-01.* Items 1–5 were checked against the arXiv v1 HTML text of the paper (read in full, in two parts, through
a page reader; the PDF itself could not be text-extracted here), the arXiv abstract page, the GitHub README, and the Hugging Face API
(commit list and file listings per revision). Quotes are short and exact.

1. **The 6.69 % configuration and the run count.** *Verified:* Table 1, Python columns (pass@1): Zero-shot GPT-4o 5.47 % (18/329),
   Zero-shot GPT-4o-mini 4.56 % (15/329), Installamatic GPT-4o 4.86 % (16/329), Installamatic GPT-4o-mini 2.74 % (9/329),
   **Bash Agent GPT-4o 6.69 % (22/329)**, Bash Agent GPT-4o-mini 5.47 % (18/329); Section 5 calls the Bash Agent with GPT-4o "the
   best-performing" approach. *Run count: not stated.* Table 1 has no standard deviation or run count, Section 4.1 says only
   "pass@1, a binary measure of success", and nothing in the main text or Appendices A–D mentions runs, seeds or repetitions (the
   only resampling is a bootstrap in Appendix D for the 30 expert-script repositories, not for the LLM baselines). The caveat in
   "Why this cannot be read…" item 5 stays; what is verified is that the paper does not say. My pass rule was read from the code
   earlier (see above), not from the paper's text.
2. **Dataset revision.** *Partly verified.* The paper names no dataset revision, release date or Hugging Face commit, so a
   formal match to the paper is not possible. What can be shown: the file I used for the 329 repositories,
   `splits/python_baseline_failure.jsonl`, has the same blob id (`e0bb4aadac…`) and size (30,626 bytes) at the first revision
   (`101bfae4`, 10 Feb 2025), at the revision of 19 Mar 2025 (`cf5388d3`, the day after arXiv v1 of 18 Mar) and at `d1e96e6`
   (6 May 2025, the current head). The later commits only add `python_baseline_failure_train/test.jsonl` and edit the README. So the
   repository list itself did not change after the paper appeared.
3. **Venue.** *Corrected: it is a workshop.* The arXiv abstract page, Comments field: "Accepted at the DL4Code workshop at ICLR'25"
   (only v1 exists; no journal reference). The GitHub README's BibTeX: `booktitle = ICLR 2025 Third Workshop on Deep Learning for Code`.
   The earlier note that the PDF header reads "Published as a conference paper at ICLR 2025" (in `references.bib`) is the ICLR style
   line and is not a contradiction; I did not re-open the PDF. Cite it as the DL4C workshop at ICLR 2025.
4. **The arithmetic 391 − 62 = 329.** *Verified in the paper, with one inference.* Section 3.3: 2,590 Python repositories cloned,
   "we retain 743 repositories for Python", "we obtain 391 repositories for Python", the Python baseline script "sets up 62
   repositories (15.9%)", and "After filtering out these unprocessable repositories, as well as those successfully configured by the
   baseline scripts, we obtain a final dataset of 329 Python repositories and 665 JVM repositories." 391 − 62 = 329 exactly, so no
   Python repository was dropped as unprocessable. The paper also says "we were unable to process 3 repositories" without saying which
   language; the JVM arithmetic (977 − 309 − 3 = 665) fits them being JVM, which is my inference, not a statement in the paper. The
   word "reached" is not in the paper; it is the wording of my analysis script, and what it counts (the 62) is as above.
5. **pyright version.** *Not pinned in the paper.* Section 3.1: "we run a popular static analysis tool pyright … and count the
   number of reported errors related to missing dependencies (specifically, of reportMissingImports type)". Appendix A.2 lists
   "pyright for static analysis" among the preinstalled tools (next to pyenv 3.8–3.13, Poetry, uv, pipenv, conda). No version, install
   method or interpreter for pyright is given. "EnvBench installs pyright unpinned" rests on my reading of their code, not on the paper.
   Whether another version would change the counted diagnostics is **not tested**; the caveat stays.
6. **No replay validation.** A fair comparison needs the tool's installs turned into a setup script and run in EnvBench's image.
   Not done.
7. **Single-run variance.** Partly measured in §10A (Part A: 47 repositories, Part B: 30 repositories × 3 runs); both are small,
   non-random samples. A full second run of all 329 would be the proper spread; not done.
8. **The `edit_code` action in `qiboteam/qibocal`** (§7): check which file the edit touched and that the protection of the check
   file held.
9. **The 17 repositories ending on `pytest`:** the reading is by name; one was re-traced, the others were not.
10. **`johnsnowlabs/nlu`:** stopped twice on "LLM call failed: the response contained no choices"; the cause is unknown (not
    investigated). Counted as not passed.
11. **`genieparser` and `cellrank`:** very slow to check under emulation. A native (non-emulated) run could change them.
12. **The 8 "pass as is" repositories:** the reason they failed EnvBench's baseline in its own image and pass here was not investigated.
13. **The citation** for "two-thirds out of scope" (§10) needs the exact section of the GigaScience evaluation.
14. `.github/workflows/tests.yml` lists test modules explicitly and does not include `tests.test_hg2k` or `tests.test_envbench`;
    add them if you want CI to run the new tests (full suite last run: 657 tests OK, 21 skipped, offline).
15. SWE-rebench (a related benchmark the task file mentions) was not used.
16. **"LLM call failed: the response contained no choices" and "Request timed out"** (`nlu` twice, `nevergrad`, `menpo` run 3;
    timeouts on `qibo`, `paz`, `django-lfs`): cause not investigated (model-server load? context length? an empty reply?). Counted
    as not passed / not run. A server-side look at the log of the model server could settle it.
17. **`hazyresearch/meerkat` 87 → 358 missing imports with no fix action** (§10A): unexplained difference between the main run and
    all later runs; `TODO verify` whether the environment or the check changed.
18. **`mopidy/mopidy`** passes in the main run and fails in all three Part B runs (59, 1, 1 missing): `TODO verify` whether the main
    pass was a lucky install order or something that depends on timing (e.g. a package index state).
19. Part B's sample is not random and excludes slow repositories; §10A's figures are counts, not an estimate for the 329.
20. The harness reports "0 errored" even when every repository fails on a connection error (§10A); only the launcher's new check
    protects against it. Worth a line in the thesis's threats-to-validity section.
21. `.github/workflows/tests.yml` also lacks `tests.test_envbench_variance` (10 offline tests); not added.

## 13. Files

| File | Content |
|---|---|
| `evaluation/envbench_prepare.py` | builds the list and its fingerprint; `--check-fetch` tests every pinned commit |
| `evaluation/samples/envbench_py_all.csv`, `.meta.json`, `.fetch_check.json` | the 329-repository list, its fingerprint, the fetch check |
| `evaluation/samples/envbench_py_retry.csv`, `envbench_py_skrub.csv` | the retry list (7) and the `skrub` side run (1) |
| `evaluation/samples/envbench_py_nothing49.csv` (+ `.meta.json`; sha256 `18a6191dee9c29894b977626cf7af2bc5c67c4df76ae56c00c5bc2d2f803af14`) | the 49 attempted failures with no fix action (Part A list) |
| `evaluation/samples/envbench_py_nothing49_rerun.csv` (+ `.meta.json`; sha256 `42268cf3d9b525e3eadfe2d71728346bde1e5debfd0e0000c6e85243abbe3652`) | the 47 of them that were re-run (`skrub`, `genieparser` left out) |
| `evaluation/samples/envbench_py_variance30.csv` (+ `.meta.json`; sha256 `ed0f90b1693fb0719e73b08fc1495ba1cedf2c6711812cf6e92951b38c49cd21`) | the 30-repository seeded, stratified Part B sample; strata and exclusions are in the `.meta.json` |
| `evaluation/samples/envbench_py_nevergrad_rerun.csv` (file sha256 `2e4fc9ea17fcf3afe30a019c12010640c41f109821f9c123295002d8b23ad74e`) | the single-repository re-run of `nevergrad` |
| `evaluation/envbench_variance.py`, `tests/test_envbench_variance.py` | builds the lists, records each run's command, analyses Part A and Part B; 10 offline tests |
| `evaluation/results/envbench_py_rerun49*`, `envbench_py_rerun49_nevergrad*`, `envbench_py_var_run1/2/3*` | raw rows, checkpoints, config of the follow-up runs (gitignored); `*.variance_a.json`, `*.variance_b.json` are the analysis outputs; `invalid_no_llm_connection/` holds the quarantined VPN-off attempts |
| `evaluation/envbench_source.py` | pinned fetch (GitHub, lean checkout, Hugging Face fallback) and check injection |
| `evaluation/envbench_check.py` | EnvBench's check as the target |
| `evaluation/analyze_envbench.py` | success definition, buckets, strata, provenance, cost, comparison table |
| `evaluation/run_envbench.sh` | the launcher (six levers, seed 42, Docker, resume by tag) |
| `docker/Dockerfile.envbench` | the run image plus pyright |
| `repair_tool/runtime.py`, `repair_tool/venv_manager.py`, `evaluation/run_eval.py` | the opt-in switches, the dangling-symlink fix, the `pinned:` routing |
| `tests/test_envbench.py` | 33 offline tests |
| `evaluation/results/envbench_py_main.*`, `envbench_py_retry.*`, `envbench_py_skrub_nopostbuild.*`, `envbench_py_cap30_aborted.*` | raw rows, checkpoints, config and metadata of the runs (gitignored); `envbench_py_main.envbench_summary.json` is the analysis output |
