# EnvBench replay validation: status note (2026-12-07)

Full write-up: `code/ENVBENCH_REPLAY_RESULTS.md`. Per-repository table: `docs/envbench_replay_per_repo.csv`.
An **approximate reconstruction**, not an exact replay.

## Result
| | Passes | Of 329 |
|---|---:|---:|
| Paper, best (Bash Agent, GPT-4o) | 22 | 6.69 % |
| Tool, in place (headline, unchanged) | 104 | 31.61 % |
| Tool, replayed in my image (after one long re-run of 2 timeouts) | 103 | 31.31 % |
| **Tool, replayed in EnvBench's image** | **103** | **31.31 %** |
| same, only repositories finished within 600 s | 97 | 29.48 % |

- **Survived 103, dropped 1.** The drop, `flask-security`, fails in both images: EnvBench's wrapper creates `build_output/` in the
  repository, which breaks its `pip install` (setuptools flat-layout discovery); 16 missing imports follow.
- **With / without code edits:** same, 103/329. The one edit (`qibocal`) is not needed (passes without it in both images).
- **Timeouts (reported separately, emulation):** none in EnvBench's image, but 6 passes took 664-1,227 s. In my image 2 hit the harness's give-up
  (1,206 s, 1,282 s); re-run once at 3,600 s both passed.
- **Negative control:** a script installing nothing fails all 8 repositories tried (87-636 missing imports each), so the check can fail.
- **Both pyright versions:** their run used 1.1.414 (verticapy: 1.1.368); side measurement with 1.1.414 equals the official count in all 96 measured.
  EnvBench's preinstalled 1.1.402 does not score (the wrapper installs pyright into the replay environment).

## Special cases flagged
`qibocal` edit; the two `postBuild` repositories (`windpowerlib` succeeded before and now; `hark` failed before and now); `yapf` on Python 3.7
(conda, installs not date-limited); 4 lowered-Python repositories; 4 blank install records (written as "NOT REPRODUCED"); `qtconsole`'s
`environment.yml` not replayed. All of these pass.

## Built
Key fix (`repair_tool/credentials.py`, used by `agent.py`, `llm.py`, `run_log.py`; the kiste token never goes to another host);
`evaluation/replay_script.py` (generator, negative control); `evaluation/envbench_replay.py` (harness runner, scoring, table, watchdog);
`run_log.start_replay_session` (start/end record without a model); `docker/Dockerfile.replay_ours`; tests `test_credentials`,
`test_replay_script`, `test_envbench_replay`, additions to `test_run_log`.

## Not done / limits
- Only the 104 passes were replayed; failures count as failures (a lower bound).
- One replay per repository; no variance. PyPI/conda state on 2026-12-06 matters (conda not date-limited).
- The three new test modules run in `.github/workflows/tests.yml`; the check against the real saved run is skipped
  there, because the raw results are local only.
- The SAIA-readiness items (launcher preflight reads only `.env`; dirty-tree flag from the untracked `demo_one.csv`; response `model` /
  `system_fingerprint` capture; signal handling) are **not** done; only the key bug and the replay record were.
- The replay runs are not rows of `docs/RUN_LOG.md` (they are not repair runs); their records are in the gitignored results folder.
- The reconstruction's differences from EnvBench's exact setup are listed in §8 of the results file (root user, floating image tag, emulation,
  conda-forge interpreters, shallow checkouts, permission workaround, date limit one cutoff for all).
