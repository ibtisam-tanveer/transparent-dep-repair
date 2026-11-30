"""Transparency report -- TASK_transparency_report.md (the RQ3 deliverable).

Turns the provenance the tool already records for every fix action into a readable page per project:

    python evaluation/transparency_report.py evaluation/results/envbench_py_main.jsonl [more files of the SAME run]
        [--dataset auto|envbench|hg2k|notebooks] [--project owner/name] [--scope repaired|attempted]
        [--out DIR] [--html]

It READS result rows and nothing else: no repair is executed, no model is called, no network is touched. Every number is
taken from the fields the analysers (`analyze_envbench.py`, `analyze_hg2k.py`) already use -- `fix_actions[*].grounding`,
`.verification`, `.confidence` -- and the totals over a whole results file are checked against those analysers
(`reconcile`). A field that is absent or empty is printed as "unknown"; nothing is guessed, filled in or softened.

The two axes are kept apart on purpose (grounding x verification -> confidence label); the confidence label is a fixed
table over those two recorded values (`repair_tool/agent.py`, `_CONFIDENCE`). It is a structured, provenance-based label,
not a calibrated probability of correctness.
"""

from __future__ import annotations

import argparse
import html
import json
import os
import re
import sys
from collections import Counter

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from evaluation import analyze_envbench as ae  # noqa: E402
from evaluation import analyze_hg2k as ah  # noqa: E402

UNKNOWN = "unknown"
CONF_RANK = ah.CONF_RANK  # low < medium < medium-high < high
CONF_ORDER = ("low", "medium", "medium-high", "high")

TIER_CHECK = "definitely check"
TIER_AWARE = "be aware"
TIER_OK = "ok"

# What the recorded values mean, taken from repair_tool/agent.py (the code that sets them) -- not from the rows.
GROUNDING_TEXT = {
    "metadata_grounded": "registry-grounded",
    "llm_proposed": "model-proposed",
    "kg_grounded": "knowledge-graph-grounded",
    "deterministic": "deterministic",
}
GROUNDING_SOURCE = {
    ("install_package", "metadata_grounded"): "the package name was confirmed to exist on PyPI by a registry lookup earlier in the run",
    ("install_package", "llm_proposed"): "the package name was not confirmed by a registry lookup earlier in the run",
    ("downgrade_search", "metadata_grounded"): "the candidate versions come from PyPI's release history and the result is the project's own check",
    ("lower_python", "llm_proposed"): "the model chose to change the interpreter",
    ("edit_code", "llm_proposed"): "the model rewrote repository code; no classical tool backs a code edit",
}

VERIFIED_MEANING = (
    "`verified` is set by the agent loop when the project's check (`run_target`, `verify`, or the downgrade search) passes "
    "after the action; every environment-changing action made since the last `verify` call is then marked verified together. "
    "It does not say that this particular action was the one needed, and `unverified` does not say the action was wrong: it "
    "means no passing check followed it. `verified` can only be set when a check passes, so in a project that did not "
    "finish nothing is verified (`repair_tool/agent.py`, lines 616-650)."
)
CONFIDENCE_TABLE = (
    "| grounding | verification | confidence label |\n|---|---|---|\n"
    "| registry-grounded | verified | high |\n| registry-grounded | unverified | medium |\n"
    "| model-proposed | verified | medium-high |\n| model-proposed | unverified | low |"
)
CONFIDENCE_NOTE = (
    "The label is a fixed table over the two recorded axes (`_CONFIDENCE` in `repair_tool/agent.py`). It is a structured, "
    "provenance-based confidence, not a calibrated probability: it has not been tested against the actual correctness of fixes."
)
TIER_RULES = (
    "- **definitely check**: confidence `low` (model-proposed and unverified), or any axis `unknown` (the label cannot be assessed).\n"
    "- **be aware**: confidence `medium` (registry-grounded, but no passing check followed it) or `medium-high` (verified, but it "
    "is the model's own proposal).\n"
    "- **no flag**: confidence `high` (registry-grounded and verified)."
)

SUCCESS = {
    "envbench": "EnvBench's own rule, scored in the environment the tool built: pyright reports zero `reportMissingImports` diagnostics.",
    "hg2k": "the strict rule of HG2K_RESULTS.md: the gist's script runs to exit code 0 in the built environment (row field `fixed`).",
    "notebooks": "the row's `fixed` flag: the project's own check passed after the repair.",
}
BUCKET_TEXT = {
    "fixed_by_tool": "passed - repaired by the tool", "passed_as_is": "passed - nothing to repair",
    "ran_as_is": "passed - nothing to repair",
    "fixed_with_code_edit": "passed - repaired by the tool (with a code edit)",
    "fixed_environment_only": "passed - repaired by the tool (environment only)",
    "unfixed_missing_imports_remain": "failed - missing imports remain",
    "unfixed_only_local_or_generated": "failed - only repository-local or generated modules are left",
    "unfixed_worker_timeout": "failed - the per-repository time cap was reached",
    "unfixed_check_could_not_run": "failed - the check itself could not run",
    "unfixed_check_timed_out": "failed - the check timed out",
    "unfixed_other": "failed - other", "not_run": "not run",
}


# ----------------------------------------------------------------------------------------------------------- loading
def load_merged(paths: list[str]) -> dict[str, dict]:
    """One row per project; with several files the LAST row for a project wins (as in the analysers)."""
    rows: dict[str, dict] = {}
    for path in paths:
        for row in ah.load_rows(path):
            rows[row["repository"]] = row
    return rows


def detect_dataset(rows) -> str:
    sample = list(rows)[:50]
    if any(os.path.basename(str(r.get("notebook_path") or "")) == "envbench_check.py" for r in sample):
        return "envbench"
    if any("gist" in str(r.get("clone_url") or "").lower() or "gist" in str(r.get("repository") or "").lower() for r in sample):
        return "hg2k"
    return "notebooks"


# ------------------------------------------------------------------------------------------------ one action, one row
def _text(value) -> str:
    return value.strip() if isinstance(value, str) and value.strip() else UNKNOWN


def action_view(a: dict, idx: int = 0) -> dict:
    """The recorded fields of one fix action, with every missing value shown as 'unknown'."""
    tool = _text(a.get("tool"))
    grounding = _text(a.get("grounding"))
    verification = _text(a.get("verification"))
    confidence = _text(a.get("confidence"))
    refused = bool(a.get("refused"))
    if tool == "install_package":
        pkg = a.get("resolved_package")
        what = f"install_package {pkg}" if isinstance(pkg, str) and pkg.strip() else "install_package (package not recorded: unknown)"
    else:
        what = tool
    view = {
        "idx": idx, "tool": tool, "what": what, "grounding": grounding, "verification": verification, "confidence": confidence,
        "refused": refused, "refusal_reason": a.get("refusal_reason") or "", "lever": a.get("lever") or "",
        "detail": a.get("lever_detail") or "", "version_source": a.get("version_source") or "",
        "edit_preview": a.get("edit_preview") or [],
    }
    view["tier"], view["flags"] = tier_of(view)
    return view


def tier_of(v: dict) -> tuple[str, list[str]]:
    """Which list an action belongs to, and which recorded axes caused it. Refused actions changed nothing: no flag."""
    if v["refused"]:
        return TIER_OK, []
    flags = []
    if v["grounding"] == "llm_proposed":
        flags.append("model-proposed")
    if v["verification"] == "unverified":
        flags.append("unverified")
    for axis in ("grounding", "verification", "confidence"):
        if v[axis] == UNKNOWN:
            flags.append(f"{axis} unknown")
    if v["confidence"] == "low" or v["confidence"] == UNKNOWN or UNKNOWN in (v["grounding"], v["verification"]):
        return TIER_CHECK, flags
    if v["confidence"] in ("medium", "medium-high"):
        return TIER_AWARE, flags
    if v["confidence"] == "high":
        return TIER_OK, []
    return TIER_CHECK, flags + [f"unrecognised confidence '{v['confidence']}'"]


def lowest_confidence(views: list[dict]) -> dict | None:
    live = [v for v in views if not v["refused"]]
    if not live:
        return None
    return min(live, key=lambda v: CONF_RANK.get(v["confidence"], -1))


def accepted_fix(views: list[dict]) -> dict | None:
    """The last verified action -- the 'accepted fix' of analyze_results.py."""
    return next((v for v in reversed(views) if v["verification"] == "verified"), None)


# ------------------------------------------------------------------------------------------------------ one project
def classify_project(row: dict, dataset: str) -> dict:
    """Outcome of the project, from the analyser of the dataset (so the report cannot disagree with it)."""
    if dataset == "envbench":
        c = ae.classify(row)
        repaired = c["bucket"] == "fixed_by_tool"
        passed = c["pass"]
        extra = {"missing_initial": c["issues_initial"], "missing_final": c["issues_final"]}
    elif dataset == "hg2k":
        c = ah.classify(row, None)
        repaired = c["fixed"] and c["bucket"] != "ran_as_is"
        passed = c["fixed"]
        extra = {}
    else:
        skipped = ah.not_attempted_reason(row)
        passed = bool(row.get("fixed")) and not skipped
        as_is = bool(row.get("passed_without_agent_action"))
        c = {"bucket": "not_run" if skipped else ("passed_as_is" if passed and as_is else ("fixed_by_tool" if passed else "unfixed_other")),
             "skipped": skipped, "stop_reason": row.get("stop_reason") or ""}
        repaired = passed and not as_is
        extra = {}
    return {"bucket": c["bucket"], "passed": passed, "repaired": repaired, "skipped": c.get("skipped") or "",
            "stop_reason": c.get("stop_reason") or row.get("stop_reason") or "", **extra}


def summarise(row: dict, dataset: str) -> dict:
    views = [action_view(a, i) for i, a in enumerate(row.get("fix_actions") or [], 1)]
    live = [v for v in views if not v["refused"]]
    outcome = classify_project(row, dataset)
    return {
        "project": row["repository"], "dataset": dataset, "outcome": outcome, "views": views,
        "n_actions": len(views), "n_refused": len(views) - len(live),
        "grounding": Counter(v["grounding"] for v in views),            # includes refused actions, like the analysers
        "confidence": Counter(v["confidence"] for v in views if v["confidence"] != UNKNOWN),
        "n_confidence_unknown": sum(1 for v in views if v["confidence"] == UNKNOWN),
        "verification": Counter(v["verification"] for v in views),
        "lowest": lowest_confidence(views), "accepted": accepted_fix(views),
        "check": [v for v in views if v["tier"] == TIER_CHECK],
        "aware": [v for v in views if v["tier"] == TIER_AWARE],
        "min_confidence": (min((v["confidence"] for v in views if v["confidence"] != UNKNOWN), key=lambda c: CONF_RANK.get(c, -1))
                           if any(v["confidence"] != UNKNOWN for v in views) else ""),
    }


def _fmt_counter(counter: Counter, order=None) -> str:
    keys = [k for k in (order or []) if k in counter] + sorted(k for k in counter if k not in (order or []))
    return ", ".join(f"{counter[k]} {k}" for k in keys) if counter else "none"


def _grounding_counts(s: dict) -> str:
    return ", ".join(f"{s['grounding'][k]} {GROUNDING_TEXT.get(k, k)}" for k in sorted(s["grounding"])) or "none"


def _action_line(v: dict) -> str:
    return f"`{v['what']}`" if v["what"] != UNKNOWN else "an action of unknown kind"


def render_action(i: int, v: dict) -> str:
    lines = [f"#### Action {i}: `{v['what']}`", ""]
    if v["refused"]:
        lines.append(f"- **Refused - nothing was changed.** Reason recorded: `{v['refusal_reason'] or UNKNOWN}`. "
                     "It still counts in the totals above, as in the analysers.")
    gname = GROUNDING_TEXT.get(v["grounding"], v["grounding"])
    source = GROUNDING_SOURCE.get((v["tool"], v["grounding"]))
    lines.append(f"- **Grounding:** {gname}" + (f" - {source}." if source and not v["refused"] else "."))
    if v["verification"] == "verified":
        lines.append("- **Verification:** verified - the project's check passed after this action (together with the others pending at that moment).")
    elif v["verification"] == "unverified":
        lines.append("- **Verification:** unverified - no passing check followed this action.")
    else:
        lines.append(f"- **Verification:** {v['verification']}.")
    lines.append(f"- **Confidence:** {v['confidence']}  (grounding x verification)")
    if not v["refused"]:
        tier = {TIER_CHECK: "DEFINITELY CHECK", TIER_AWARE: "be aware", TIER_OK: "no flag"}[v["tier"]]
        lines.append(f"- **Flag:** {tier}" + (f" ({', '.join(v['flags'])})" if v["flags"] else ""))
    if v["version_source"] and not v["refused"]:
        lines.append(f"- **Version source recorded:** `{v['version_source']}`")
    if v["lever"]:
        lines.append(f"- **Lever recorded:** `{v['lever']}`")
    if v["detail"]:
        lines.append(f"- **Detail recorded:** {v['detail']}")
    if not (v["detail"] or v["refused"]):
        lines.append("- **Reason recorded:** none in the result row (the model's own wording is in the transcript, which this report does not read).")
    if v["edit_preview"]:
        lines.append("- **Edit recorded (find -> replace):**")
        for e in v["edit_preview"]:
            find = str(e.get("find", "")) if isinstance(e, dict) else str(e)
            repl = str(e.get("replace", "")) if isinstance(e, dict) else UNKNOWN
            lines += ["", "  ```", f"  - {find[:300]!r}", f"  + {repl[:300]!r}", "  ```"]
    return "\n".join(lines) + "\n"


def render_project(row: dict, dataset: str, summary: dict | None = None, compact: bool = False) -> str:
    s = summary or summarise(row, dataset)
    o = s["outcome"]
    result = BUCKET_TEXT.get(o["bucket"], o["bucket"])
    out = [f"# Transparency report: `{s['project']}`", "",
           f"Dataset: **{dataset}**. Source: recorded result row only; nothing was re-run.", "", "## A. Summary", "",
           f"- **Result:** {result}." + (f" Stop reason recorded: `{o['stop_reason']}`." if not o["passed"] and o["stop_reason"] else ""),
           f"- **Success definition:** {SUCCESS[dataset]}"]
    if dataset == "envbench" and o.get("missing_initial") is not None:
        end = o["missing_final"] if o.get("missing_final") is not None else UNKNOWN
        out.append(f"- **Missing-import diagnostics:** {o['missing_initial']} at the start, {end} at the end.")
    if o["skipped"]:
        out.append(f"- **Not attempted:** {o['skipped']}")
    out += [f"- **Fix actions recorded:** {s['n_actions']}" + (f" ({s['n_refused']} refused, nothing changed)" if s["n_refused"] else ""),
            f"- **Grounding (axis 1):** {_grounding_counts(s)}",
            f"- **Verification (axis 2):** {_fmt_counter(s['verification'], ('verified', 'unverified'))}",
            f"- **Confidence labels:** {_fmt_counter(s['confidence'], CONF_ORDER)}"
            + (f", {s['n_confidence_unknown']} unknown" if s["n_confidence_unknown"] else "")]
    low = s["lowest"]
    if low:
        out.append(f"- **Weakest link (lowest confidence):** action {low['idx']}, {_action_line(low)} - {low['grounding']} x {low['verification']} -> **{low['confidence']}**.")
    else:
        out.append("- **Weakest link:** none (no action changed anything).")
    acc = s["accepted"]
    out.append(f"- **Accepted fix (last verified action, as in `analyze_results.py`):** "
               + (f"action {acc['idx']}, {_action_line(acc)}, confidence {acc['confidence']}." if acc else "none - no action was verified."))
    out.append("")

    out += ["## B. Fix actions", ""]
    if not s["views"]:
        out.append("No fix action was recorded" + (" - the project passed without any tool action." if o["bucket"] in ("passed_as_is", "ran_as_is") else "."))
        out.append("")
    else:
        if not o["passed"]:
            out += ["This project did **not** finish. Its check never passed, so no action could be marked verified.", ""]
        if compact:
            out += ["| # | Action | Grounding | Verification | Confidence | Flag | Recorded detail |", "|---|---|---|---|---|---|---|"]
            for v in s["views"]:
                flag = "refused" if v["refused"] else {TIER_CHECK: "DEFINITELY CHECK", TIER_AWARE: "be aware", TIER_OK: "-"}[v["tier"]]
                detail = (v["detail"] or (f"refused: {v['refusal_reason']}" if v["refused"] else "") or
                          ("edit: " + "; ".join(f"{str(e.get('find', ''))[:60]!r} -> {str(e.get('replace', ''))[:80]!r}" for e in v["edit_preview"]
                                                if isinstance(e, dict)) if v["edit_preview"] else "")).replace("|", "/")
                out.append(f"| {v['idx']} | `{v['what']}` | {v['grounding']} | {v['verification']} | {v['confidence']} | {flag} | {detail[:160] or '-'} |")
            out.append("")
        else:
            for v in s["views"]:
                out.append(render_action(v["idx"], v))

    out += ["## C. What to check", ""]
    live = [v for v in s["views"] if not v["refused"]]
    if not live:
        out.append("Nothing to check: no action changed anything." if s["views"] else "Nothing to check: no tool action was taken.")
    elif not s["check"] and not s["aware"]:
        out.append(f"**Nothing to check.** Every action ({len(live)}) is registry-grounded and verified (confidence high).")
    else:
        for title, group in (("Definitely check", s["check"]), ("Be aware", s["aware"])):
            out.append(f"**{title} ({len(group)})**")
            out.append("")
            if group:
                out += ["| # | Action | Grounding | Verification | Confidence | Why flagged |", "|---|---|---|---|---|---|"]
                for v in group:
                    out.append(f"| {v['idx']} | `{v['what']}` | {v['grounding']} | {v['verification']} | {v['confidence']} | {', '.join(v['flags']) or '-'} |")
            else:
                out.append("None.")
            out.append("")
        high = sum(1 for v in live if v["tier"] == TIER_OK)
        if high:
            out.append(f"{high} action(s) at confidence high are not listed.")
    if s["n_refused"]:
        out += ["", f"{s['n_refused']} refused action(s) are not listed: they changed nothing."]
    out += ["", "---", "", "### How to read this report", "",
            "Each action has two recorded axes - **grounding** (registry-backed or the model's own proposal) and **verification** "
            "(a passing check followed it, or not). The confidence label is derived from them:", "", CONFIDENCE_TABLE, "",
            VERIFIED_MEANING, "", CONFIDENCE_NOTE, "", "Flags:", "", TIER_RULES, ""]
    return "\n".join(out)


# -------------------------------------------------------------------------------------------------- whole results file
def repaired_summaries(rows: dict[str, dict], dataset: str) -> list[dict]:
    return [s for s in (summarise(r, dataset) for r in rows.values()) if s["outcome"]["repaired"]]


def reconcile(rows: dict[str, dict], dataset: str) -> dict:
    """Sum the per-report numbers over the repaired projects and compare them with the dataset analyser."""
    repaired = repaired_summaries(rows, dataset)
    mine = {
        "n_repaired": len(repaired),
        "action_groundings": dict(Counter(k for s in repaired for k, n in s["grounding"].items() for _ in range(n))),
        "min_confidence": dict(Counter(s["min_confidence"] or "none" for s in repaired)),
        "all_actions_metadata_grounded": sum(1 for s in repaired if s["n_actions"] and all(v["grounding"] == "metadata_grounded" for v in s["views"])),
    }
    if dataset == "envbench":
        ref = ae.analyse(list(rows.values()))["fixed_by_tool"]
        mine["code_edits"] = sum(1 for s in repaired if any(v["tool"] == "edit_code" for v in s["views"]))
        keys = ("action_groundings", "min_confidence", "all_actions_metadata_grounded", "code_edits")
    elif dataset == "hg2k":
        ref = ah.analyse(list(rows.values()), {})["fixed_by_tool"]
        keys = ("action_groundings", "min_confidence", "all_actions_metadata_grounded")
    else:
        return {"checked": False, "reason": "no per-action analyser exists for this dataset (analyze_results.py counts only the accepted fix)",
                "mine": mine}
    theirs = {"n_repaired": ref["n"], **{k: ref[k] for k in keys}}
    diffs = {k: {"report": mine[k], "analyser": theirs[k]} for k in ("n_repaired",) + keys if mine[k] != theirs[k]}
    return {"checked": True, "equal": not diffs, "differences": diffs, "mine": mine, "analyser": theirs}


NOT_TESTABLE = (
    "**Does the confidence label track correctness? Not testable on this data.** The label is computed from grounding and "
    "verification, so any relationship between them and the label is true by construction. The rows record no independent "
    "judgement of whether an individual action was right, and they do not record which actions a later action superseded. "
    "Answering the question would need a per-action ground truth (for example, replaying each fix on its own); that is left as "
    "future work. For the same reason the thesis should call the label *structured, provenance-based confidence*, not "
    "*calibrated* confidence."
)


def render_index(rows: dict[str, dict], dataset: str, summaries: list[dict], links: dict[str, str], recon: dict) -> str:
    out = [f"# Transparency reports - index", "", f"Dataset: **{dataset}**. {len(summaries)} project report(s) in this folder.", "",
           "## Totals over the repaired projects, reconciled with the analyser", ""]
    m = recon["mine"]
    out.append(f"- Repaired projects (passed, with at least the tool's help): **{m['n_repaired']}**")
    out.append(f"- Actions by grounding (refused actions included, as in the analysers): {m['action_groundings']}")
    out.append(f"- Projects whose every action is registry-grounded: {m['all_actions_metadata_grounded']}")
    out.append(f"- Lowest confidence per project (refused actions included, as in the analysers): {m['min_confidence']}")
    if recon["checked"]:
        out.append("- **Reconciliation with the dataset analyser: " + ("equal.**" if recon["equal"] else f"DIFFERENT - {recon['differences']}**"))
    else:
        out.append(f"- Reconciliation not run: {recon['reason']}.")
    rep = repaired_summaries(rows, dataset)
    flagged = sum(len(s["check"]) for s in rep), sum(len(s["aware"]) for s in rep)
    live = sum(s["n_actions"] - s["n_refused"] for s in rep)
    out += [f"- Of {live} non-refused actions in repaired projects: {flagged[0]} definitely-check, {flagged[1]} be-aware, "
            f"{live - flagged[0] - flagged[1]} no flag.",
            f"- Repaired projects with an empty \"what to check\" list: "
            f"{sum(1 for s in rep if not s['check'] and not s['aware'])} of {len(rep)}.", "",
            "## Projects", "", "| Project | Result | Actions | Grounding | Lowest confidence | Definitely check | Be aware |", "|---|---|---|---|---|---|---|"]
    for s in summaries:
        low = s["lowest"]["confidence"] if s["lowest"] else "-"
        out.append(f"| [`{s['project']}`]({links[s['project']]}) | {BUCKET_TEXT.get(s['outcome']['bucket'], s['outcome']['bucket'])} | "
                   f"{s['n_actions']} | {_grounding_counts(s)} | {low} | {len(s['check'])} | {len(s['aware'])} |")
    out += ["", "## How to read the reports", "", CONFIDENCE_TABLE, "", VERIFIED_MEANING, "", CONFIDENCE_NOTE, "", "Flags:", "", TIER_RULES, "",
            "## " + NOT_TESTABLE.split("**")[1].rstrip("?") + "?", "", NOT_TESTABLE, ""]
    return "\n".join(out)


# ----------------------------------------------------------------------------------------------------------- output
def _slug(project: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "__", project)


def to_html(markdown: str, title: str) -> str:
    """A self-contained page from the small markdown subset this module writes (no external assets, no scripts)."""
    def inline(t: str) -> str:
        t = html.escape(t)
        t = re.sub(r"`([^`]+)`", r"<code>\1</code>", t)
        t = re.sub(r"\*\*([^*]+)\*\*", r"<strong>\1</strong>", t)
        t = re.sub(r"\*([^*]+)\*", r"<em>\1</em>", t)
        return re.sub(r"\[([^\]]+)\]\(([^)]+)\)", lambda m: f'<a href="{html.escape(m.group(2).replace(".md", ".html"))}">{m.group(1)}</a>', t)

    body, table, code, bullets = [], [], False, False
    def flush_table():
        nonlocal table
        if table:
            head, rest = table[0], [r for r in table[2:]]
            cells = lambda r, tag: "".join(f"<{tag}>{inline(c.strip())}</{tag}>" for c in r.strip().strip("|").split("|"))
            body.append("<table><tr>" + cells(head, "th") + "</tr>" + "".join("<tr>" + cells(r, "td") + "</tr>" for r in rest) + "</table>")
            table = []
    for line in markdown.splitlines():
        if line.strip().startswith("```"):
            body.append("</pre>" if code else "<pre>")
            code = not code
            continue
        if code:
            body.append(html.escape(line.strip() if line.startswith("  ") else line))
            continue
        if line.startswith("|"):
            table.append(line)
            continue
        flush_table()
        if bullets and not line.startswith("- "):
            body.append("</ul>")
            bullets = False
        if line.startswith("- "):
            if not bullets:
                body.append("<ul>")
                bullets = True
            body.append(f"<li>{inline(line[2:])}</li>")
        elif line.startswith("#"):
            level = len(line) - len(line.lstrip("#"))
            body.append(f"<h{level}>{inline(line[level:].strip())}</h{level}>")
        elif line.strip() == "---":
            body.append("<hr>")
        elif line.strip():
            body.append(f"<p>{inline(line.strip())}</p>")
    flush_table()
    if bullets:
        body.append("</ul>")
    style = ("body{font:15px/1.5 system-ui,sans-serif;max-width:60rem;margin:2rem auto;padding:0 1rem}"
             "table{border-collapse:collapse;margin:.5rem 0}td,th{border:1px solid #bbb;padding:.2rem .5rem;text-align:left}"
             "code,pre{background:#f2f2f2;padding:.1rem .25rem}pre{padding:.5rem;overflow:auto}")
    return f"<!doctype html><meta charset=utf-8><title>{html.escape(title)}</title><style>{style}</style>" + "\n".join(body)


def write_reports(rows: dict[str, dict], dataset: str, out_dir: str, scope: str = "repaired", project: str | None = None,
                  html_too: bool = False, compact: bool = False) -> dict:
    os.makedirs(out_dir, exist_ok=True)
    chosen = []
    for r in rows.values():
        if project and r["repository"] != project:
            continue
        s = summarise(r, dataset)
        if project or scope == "attempted" and not s["outcome"]["skipped"] or scope == "repaired" and s["outcome"]["repaired"]:
            chosen.append((r, s))
    if project and not chosen:
        raise KeyError(f"project {project!r} is not in the results")
    links = {}
    for r, s in chosen:
        name = _slug(r["repository"]) + ".md"
        links[r["repository"]] = name
        text = render_project(r, dataset, s, compact)
        with open(os.path.join(out_dir, name), "w", encoding="utf-8") as f:
            f.write(text)
        if html_too:
            with open(os.path.join(out_dir, name[:-3] + ".html"), "w", encoding="utf-8") as f:
                f.write(to_html(text, f"Transparency report: {r['repository']}"))
    recon = reconcile(rows, dataset)
    index = render_index(rows, dataset, [s for _, s in chosen], links, recon)
    with open(os.path.join(out_dir, "index.md"), "w", encoding="utf-8") as f:
        f.write(index)
    if html_too:
        with open(os.path.join(out_dir, "index.html"), "w", encoding="utf-8") as f:
            f.write(to_html(index, "Transparency reports - index"))
    return {"written": len(chosen), "reconciliation": recon, "out_dir": out_dir}


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Readable transparency report per project, from recorded results (reads only).")
    p.add_argument("results", nargs="+", help="result JSONL file(s) of the same run; the last row per project wins")
    p.add_argument("--dataset", choices=("auto", "envbench", "hg2k", "notebooks"), default="auto")
    p.add_argument("--project", help="only this project id (owner/name)")
    p.add_argument("--scope", choices=("repaired", "attempted"), default="repaired",
                   help="repaired: projects the tool repaired (default); attempted: every project the tool worked on")
    p.add_argument("--out", help="output folder (default: evaluation/results/transparency/<first results file name>)")
    p.add_argument("--compact", action="store_true", help="section B as one table row per action instead of one block per action")
    p.add_argument("--html", action="store_true", help="also write a plain self-contained HTML page next to each .md")
    args = p.parse_args(argv)
    rows = load_merged(args.results)
    dataset = detect_dataset(rows.values()) if args.dataset == "auto" else args.dataset
    out = args.out or os.path.join(os.path.dirname(os.path.abspath(__file__)), "results", "transparency",
                                   os.path.splitext(os.path.basename(args.results[0]))[0])
    info = write_reports(rows, dataset, out, args.scope, args.project, args.html, args.compact)
    rec = info["reconciliation"]
    print(f"{info['written']} report(s) written to {info['out_dir']} (dataset: {dataset})")
    if rec["checked"]:
        print("reconciliation with the analyser:", "equal" if rec["equal"] else f"DIFFERENT {rec['differences']}")
        return 0 if rec["equal"] else 1
    print("reconciliation not run:", rec["reason"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
