#!/bin/bash
# EnvBench Python subset: the six levers (era levers off), Docker linux/amd64 with the pyright image, seed 42.
# usage: run_envbench.sh <tag> <sample (0 = all)> <workers> [extra run_eval args]
# Resumes from evaluation/results/<tag>.done_repos.txt when the same tag is used again.
cd "$(dirname "$0")/.."
TAG="$1"; SAMPLE="$2"; WORKERS="$3"; shift 3
# The model server is on the university network (VPN needed off campus). Without it every repository fails at its
# first model call within seconds and the run "finishes" with only errors -- refuse to start instead.
# Same precedence as the tool: a variable already set in the shell (even empty) wins over .env.
if [ -n "${OPENAI_BASE_URL+set}" ]; then
  BASE_URL="$OPENAI_BASE_URL"
else
  BASE_URL=$(grep -E '^OPENAI_BASE_URL=' .env 2>/dev/null | head -1 | cut -d= -f2- | tr -d '"'"'"'')
fi
if [ -n "$BASE_URL" ]; then
  CODE=$(curl -sS -m 15 -o /dev/null -w '%{http_code}' "$BASE_URL" 2>/dev/null)
  if [ "$CODE" = "000" ] || [ -z "$CODE" ]; then
    echo "model server not reachable ($(echo "$BASE_URL" | sed -E 's#(https?://[^/]+).*#\1#')): check the network (the university server needs the VPN), then start again" >&2
    exit 3
  fi
fi
SIX="downgrade,conda_fallback,system_deps,interpreter_down,bounded_fallback,code_forward"
export REPAIR_TOOL_RUNTIME_IMAGE=repair-tool-runtime-envbench:1-linux-amd64
export REPAIR_TOOL_RUN_TIMEOUT=400
export REPAIR_TOOL_NO_EDIT=envbench_check.py
exec ../.venv/bin/python evaluation/run_eval.py --failures-csv evaluation/samples/envbench_py_all.csv \
  --sample "$SAMPLE" --seed 42 --tag "$TAG" --runtime docker --workers "$WORKERS" --levers "$SIX" \
  --per-file-budget-minutes 20 --max-steps-per-file 150 "$@"
