# Transparency report: `textext/textext`

Dataset: **envbench**. Source: recorded result row only; nothing was re-run.

## A. Summary

- **Result:** passed - repaired by the tool.
- **Success definition:** EnvBench's own rule, scored in the environment the tool built: pyright reports zero `reportMissingImports` diagnostics.
- **Missing-import diagnostics:** 17 at the start, 0 at the end.
- **Fix actions recorded:** 6
- **Grounding (axis 1):** 1 model-proposed, 5 registry-grounded
- **Verification (axis 2):** 5 verified, 1 unverified
- **Confidence labels:** 1 medium, 1 medium-high, 4 high
- **Weakest link (lowest confidence):** action 5, `install_package gi` - metadata_grounded x unverified -> **medium**.
- **Accepted fix (last verified action, as in `analyze_results.py`):** action 6, `install_package PyGObject==3.47.0.dev0`, confidence medium-high.

## B. Fix actions

#### Action 1: `install_package Pillow==10.2.0`

- **Grounding:** registry-grounded - the package name was confirmed to exist on PyPI by a registry lookup earlier in the run.
- **Verification:** verified - the project's check passed after this action (together with the others pending at that moment).
- **Confidence:** high  (grounding x verification)
- **Flag:** no flag
- **Version source recorded:** `era_capped`
- **Reason recorded:** none in the result row (the model's own wording is in the transcript, which this report does not read).

#### Action 2: `install_package lxml==5.1.0`

- **Grounding:** registry-grounded - the package name was confirmed to exist on PyPI by a registry lookup earlier in the run.
- **Verification:** verified - the project's check passed after this action (together with the others pending at that moment).
- **Confidence:** high  (grounding x verification)
- **Flag:** no flag
- **Version source recorded:** `era_capped`
- **Reason recorded:** none in the result row (the model's own wording is in the transcript, which this report does not read).

#### Action 3: `install_package pytest==8.0.1`

- **Grounding:** registry-grounded - the package name was confirmed to exist on PyPI by a registry lookup earlier in the run.
- **Verification:** verified - the project's check passed after this action (together with the others pending at that moment).
- **Confidence:** high  (grounding x verification)
- **Flag:** no flag
- **Version source recorded:** `era_capped`
- **Reason recorded:** none in the result row (the model's own wording is in the transcript, which this report does not read).

#### Action 4: `install_package inkex==1.3.0`

- **Grounding:** registry-grounded - the package name was confirmed to exist on PyPI by a registry lookup earlier in the run.
- **Verification:** verified - the project's check passed after this action (together with the others pending at that moment).
- **Confidence:** high  (grounding x verification)
- **Flag:** no flag
- **Version source recorded:** `era_capped`
- **Lever recorded:** `conda_fallback`
- **Detail recorded:** pip build failed -> conda: specs=['inkex'] ok=True 

#### Action 5: `install_package gi`

- **Grounding:** registry-grounded - the package name was confirmed to exist on PyPI by a registry lookup earlier in the run.
- **Verification:** unverified - no passing check followed this action.
- **Confidence:** medium  (grounding x verification)
- **Flag:** be aware (unverified)
- **Version source recorded:** `unconstrained`
- **Reason recorded:** none in the result row (the model's own wording is in the transcript, which this report does not read).

#### Action 6: `install_package PyGObject==3.47.0.dev0`

- **Grounding:** model-proposed - the package name was not confirmed by a registry lookup earlier in the run.
- **Verification:** verified - the project's check passed after this action (together with the others pending at that moment).
- **Confidence:** medium-high  (grounding x verification)
- **Flag:** be aware (model-proposed)
- **Version source recorded:** `era_capped`
- **Lever recorded:** `conda_fallback`
- **Detail recorded:** pip build failed -> conda: specs=['pygobject'] ok=True 

## C. What to check

**Definitely check (0)**

None.

**Be aware (2)**

| # | Action | Grounding | Verification | Confidence | Why flagged |
|---|---|---|---|---|---|
| 5 | `install_package gi` | metadata_grounded | unverified | medium | unverified |
| 6 | `install_package PyGObject==3.47.0.dev0` | llm_proposed | verified | medium-high | model-proposed |

4 action(s) at confidence high are not listed.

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
