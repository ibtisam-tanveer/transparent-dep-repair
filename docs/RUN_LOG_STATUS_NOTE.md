# Run-log ledger: status note (2026-12-05)

## Back-filled
91 saved runs plus 2 merged "headline" views (93 rows): GigaScience 70, EnvBench 17, HG2.9K 4, ad-hoc URL runs 2.
Status: 55 recorded, 13 invalid, 9 superseded, 8 smoke, 3 final, 2 partly invalid, 1 aborted, 2 composite.
Left out: `kiste_smoke_v5_merged` (a merge of two runs). Nothing was re-run.

Per-repository files (`docs/per_repo/`): `pilot_docker_v4`, `pilot_host_v3`, `hg2k_main`, `hg2k_retry`, `hg2k_headline`,
`envbench_py_main`, `envbench_py_retry`, `envbench_py_skrub_nopostbuild`, `envbench_py_rerun49`,
`envbench_py_rerun49_nevergrad`, `envbench_py_var_run1/2/3`, `envbench_py_headline`.

## What is known and what is "unknown" (of the 91 runs)

| Field | Known | Note |
|---|---|---|
| model string | 91 | requested name; for resumed runs, the last session's metadata |
| model version / server date | 0 | never recorded |
| end time | 0 | never recorded |
| wall-clock time | 5 | all from write-ups: both final pilots, `era_off6`, `era_on7`, `true_C9` |
| workers | 12 | 6 from EnvBench config files, 6 from write-ups |
| git commit | 6 | the EnvBench config files only |
| per-repository time | 18 | pilots and the lever / era experiments did not record it |
| model calls and tokens | 83 | partial in several early runs; the coverage column says how many repositories |
| levers | 73 | the earliest runs predate levers |

## Things the ledger shows that are worth knowing
- **Headline cost is the merged view.** EnvBench: 3,494 calls as written = main with retried rows replaced. Everything spent
  was 3,452 (main) + 109 (retry) = 3,561. HG2.9K: 4,723 written; spent 4,708 + 27 = 4,735.
- `hg2k_main.hg2k_summary.json` covers the main file only (4,708 calls); `HG2K_RESULTS.md` reports the merged view.
- **EnvBench main:** started on commit `25a2f2d` with harness files not yet committed; all 7 recorded file hashes match `72ee2a2`.
- **Variance runs:** 2 of 10 recorded files are not as in `f91b2ba`. `envbench_variance.py` matches `895482a`; the recorded
  version of `run_envbench.sh` matches no commit.
- No mismatch between the ledger, the per-repository files, the raw rows, the analysis scripts and the write-up figures checked.

## Not done / not tested
- Reading the model list from the live server (`GET /models`) is tested only with a fake response.
- `tests.test_run_log` runs in `.github/workflows/tests.yml`; the check against the real saved runs is skipped there,
  because the raw results are local only.
- `code/evaluation/samples/demo_one.csv` (4 December, input of the `demo_live` run) is untracked and not part of this task.
