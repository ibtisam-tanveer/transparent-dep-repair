# Run metadata for new runs: status note (2026-12-08)

Result rows, pass counts and headline figures are unchanged; rebuilding the ledger from the saved runs
gives byte-identical `run_log.csv` and `RUN_LOG.md`.

## What a new run records
| Field | Where | Note |
|---|---|---|
| Start, end, wall clock, active time | `<tag>.sessions.jsonl` | a resumed run keeps one ledger row with a "paused/resumed" note |
| Time the computer slept | same (`awake_s`) | noted in the ledger when 60 s or more |
| Workers, command | same | |
| Git commit, dirty flag, changed files | same | looks at `code/` only |
| Model requested, server host | same | never the key |
| Server's model list entry | same | |
| `model` and `system_fingerprint` of the responses, with counts | `<tag>.served_models.log` | ledger column `model_version` |
| How the run ended | session end record | also "stopped by SIGTERM" / "stopped by SIGHUP"; `nohup` still works |

## What the university server (kiste) reveals
Checked with one small real request: the response echoes `Qwen3.6-35B-A3B-MLX-8bit` and has **no
`system_fingerprint`**; the model list says only `owned_by: omlx`. Its `created` value is the time of the request, so it
is no longer recorded. **The exact model build behind the earlier and future kiste runs cannot be established from the
server.** The thesis should name the model as requested and say this.

## For the SAIA run
Set `OPENAI_BASE_URL`, `OPENAI_MODEL` and `OPENAI_API_KEY`. The kiste token is not sent to another host. The records
then show the SAIA host and whatever its responses and model list report; what that is has not been tried yet.
`run_envbench.sh` now checks the server set in the shell, not only the one in `.env`.

## Also fixed
`run_log.py backfill` would have listed 16 files of the EnvBench replay folder as runs (a fault of the replay work).
The committed ledger never contained them.

## Checks
All 38 test modules: pass (`SKIP_NETWORK_TESTS=1`). The CI command on a clean copy without `.env`, Python 3.12: pass.
`tests/test_run_metadata.py` is new and added to `.github/workflows/tests.yml`. Python 3.10 only runs on GitHub.

## Limits
- A hard kill (`kill -9`, power loss) still leaves no end record; the response log survives.
- As before, killing the main process does not stop repository workers that are already running.
- A real evaluation run has not been made with these changes; do the first SAIA sample as that check.
- The `datasets/` folder is untracked; it is outside `code/`, so it does not affect the dirty flag.
