# Transparency report: `qiboteam/qibocal`

Dataset: **envbench**. Source: recorded result row only; nothing was re-run.

## A. Summary

- **Result:** passed - repaired by the tool.
- **Success definition:** EnvBench's own rule, scored in the environment the tool built: pyright reports zero `reportMissingImports` diagnostics.
- **Missing-import diagnostics:** 636 at the start, 0 at the end.
- **Fix actions recorded:** 20
- **Grounding (axis 1):** 2 model-proposed, 18 registry-grounded
- **Verification (axis 2):** 1 verified, 19 unverified
- **Confidence labels:** 2 low, 17 medium, 1 high
- **Weakest link (lowest confidence):** action 11, `lower_python` - llm_proposed x unverified -> **low**.
- **Accepted fix (last verified action, as in `analyze_results.py`):** action 20, `install_package inotify==0.2.10`, confidence high.

## B. Fix actions

| # | Action | Grounding | Verification | Confidence | Flag | Recorded detail |
|---|---|---|---|---|---|---|
| 1 | `install_package numpy==2.0.0` | metadata_grounded | unverified | medium | be aware | - |
| 2 | `install_package qibolab==0.1.7` | metadata_grounded | unverified | medium | be aware | - |
| 3 | `install_package plotly==5.22.0` | metadata_grounded | unverified | medium | be aware | - |
| 4 | `install_package scipy==1.14.0rc2` | metadata_grounded | unverified | medium | be aware | - |
| 5 | `install_package qibo==0.2.8` | metadata_grounded | unverified | medium | be aware | - |
| 6 | `install_package pytest==8.2.2` | metadata_grounded | unverified | medium | be aware | - |
| 7 | `install_package scikit-learn==1.5.0` | metadata_grounded | unverified | medium | be aware | - |
| 8 | `install_package pandas==2.2.2` | metadata_grounded | unverified | medium | be aware | - |
| 9 | `install_package (package not recorded: unknown)` | metadata_grounded | unverified | medium | be aware | - |
| 10 | `install_package (package not recorded: unknown)` | metadata_grounded | unverified | medium | be aware | - |
| 11 | `lower_python` | llm_proposed | unverified | low | DEFINITELY CHECK | python 3.12 -> 3.11 via conda; ok=True; rebuilt the environment on Python 3.11 (was 3.12); reinstalled the repo's declared dependencies and replayed 7 of your e |
| 12 | `edit_code` | llm_proposed | unverified | low | DEFINITELY CHECK | edit: 'import inotify' -> 'try:\n    import inotify\nexcept ImportError:\n    pass' |
| 13 | `install_package curio==1.6` | metadata_grounded | unverified | medium | be aware | - |
| 14 | `install_package onnxruntime==1.18.0` | metadata_grounded | unverified | medium | be aware | - |
| 15 | `install_package recommonmark==0.7.0` | metadata_grounded | unverified | medium | be aware | - |
| 16 | `install_package skl2onnx==1.17.0` | metadata_grounded | unverified | medium | be aware | - |
| 17 | `install_package sphinx==7.3.7` | metadata_grounded | unverified | medium | be aware | - |
| 18 | `install_package numpy<2.0.0` | metadata_grounded | unverified | medium | be aware | - |
| 19 | `install_package pandas<2.0.0` | metadata_grounded | unverified | medium | be aware | - |
| 20 | `install_package inotify==0.2.10` | metadata_grounded | verified | high | - | - |

## C. What to check

**Definitely check (2)**

| # | Action | Grounding | Verification | Confidence | Why flagged |
|---|---|---|---|---|---|
| 11 | `lower_python` | llm_proposed | unverified | low | model-proposed, unverified |
| 12 | `edit_code` | llm_proposed | unverified | low | model-proposed, unverified |

**Be aware (17)**

| # | Action | Grounding | Verification | Confidence | Why flagged |
|---|---|---|---|---|---|
| 1 | `install_package numpy==2.0.0` | metadata_grounded | unverified | medium | unverified |
| 2 | `install_package qibolab==0.1.7` | metadata_grounded | unverified | medium | unverified |
| 3 | `install_package plotly==5.22.0` | metadata_grounded | unverified | medium | unverified |
| 4 | `install_package scipy==1.14.0rc2` | metadata_grounded | unverified | medium | unverified |
| 5 | `install_package qibo==0.2.8` | metadata_grounded | unverified | medium | unverified |
| 6 | `install_package pytest==8.2.2` | metadata_grounded | unverified | medium | unverified |
| 7 | `install_package scikit-learn==1.5.0` | metadata_grounded | unverified | medium | unverified |
| 8 | `install_package pandas==2.2.2` | metadata_grounded | unverified | medium | unverified |
| 9 | `install_package (package not recorded: unknown)` | metadata_grounded | unverified | medium | unverified |
| 10 | `install_package (package not recorded: unknown)` | metadata_grounded | unverified | medium | unverified |
| 13 | `install_package curio==1.6` | metadata_grounded | unverified | medium | unverified |
| 14 | `install_package onnxruntime==1.18.0` | metadata_grounded | unverified | medium | unverified |
| 15 | `install_package recommonmark==0.7.0` | metadata_grounded | unverified | medium | unverified |
| 16 | `install_package skl2onnx==1.17.0` | metadata_grounded | unverified | medium | unverified |
| 17 | `install_package sphinx==7.3.7` | metadata_grounded | unverified | medium | unverified |
| 18 | `install_package numpy<2.0.0` | metadata_grounded | unverified | medium | unverified |
| 19 | `install_package pandas<2.0.0` | metadata_grounded | unverified | medium | unverified |

1 action(s) at confidence high are not listed.

---

### How to read this report

Each action has two recorded axes - **grounding** (registry-backed or the model's own proposal) and **verification** (a passing check followed it, or not). The confidence label is derived from them:

| grounding | verification | confidence label |
|---|---|---|
| registry-grounded | verified | high |
| registry-grounded | unverified | medium |
| model-proposed | verified | medium-high |
| model-proposed | unverified | low |

`verified` is set by the agent loop when the project's check (`run_target`, `verify`, or the downgrade search) passes after the action; every environment-changing action made since the last `verify` call is then marked verified together. It does not say that this particular action was the one needed, and `unverified` does not say the action was wrong: it means no passing check followed it. `verified` can only be set when a check passes, so in a project that did not finish nothing is verified (`repair_tool/agent.py`, lines 616-650).

The label is a fixed table over the two recorded axes (`_CONFIDENCE` in `repair_tool/agent.py`). It is a structured, provenance-based confidence, not a calibrated probability: it has not been tested against the actual correctness of fixes.

Flags:

- **definitely check**: confidence `low` (model-proposed and unverified), or any axis `unknown` (the label cannot be assessed).
- **be aware**: confidence `medium` (registry-grounded, but no passing check followed it) or `medium-high` (verified, but it is the model's own proposal).
- **no flag**: confidence `high` (registry-grounded and verified).
