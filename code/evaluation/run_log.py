"""Run-log ledger: one row per evaluation run (when, how long, which model, settings, cost, result), plus a per-repository
breakdown. It only *collects* what the harness recorded; a value that was not recorded is written as "unknown".

    python evaluation/run_log.py add evaluation/results/<tag>.jsonl [--note "..."]   # add or update one run's row
    python evaluation/run_log.py backfill                                            # (re)build rows for every saved run
    python evaluation/run_log.py check                                               # reconcile; exit 1 on a mismatch

Outputs: docs/RUN_LOG.md, docs/run_log.csv, docs/per_repo/<tag>.csv. Nothing is re-run and no model is called.
`run_eval.py` calls `start_session` / `end_session` / `add_run` around every run, so new runs record their own times.

Where a value comes from, in this order: the run's own files (result rows, `<tag>.meta.json`, `<tag>.config.json`,
`<tag>.sessions.jsonl`, `<tag>.served_models.log`); then, for a few older runs, a figure quoted in a committed write-up, listed with the exact
quote in `run_log_annotations.json` and marked "(write-up)" in the ledger. Otherwise "unknown".
"""

from __future__ import annotations

import argparse
import csv
import datetime as dt
import hashlib
import json
import os
import re
import shlex
import statistics
import subprocess
import sys
import urllib.parse
import urllib.request

CODE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, CODE)

from evaluation import analyze_envbench as ae  # noqa: E402
from evaluation import analyze_hg2k as ah  # noqa: E402
from repair_tool import served_model  # noqa: E402

UNKNOWN = "unknown"
ROOT = os.path.dirname(CODE)
RESULTS = os.path.join(CODE, "evaluation", "results")
DOCS = os.path.join(ROOT, "docs")
ANNOTATIONS = os.path.join(CODE, "evaluation", "run_log_annotations.json")
GIGASCIENCE_CSV = os.path.join(CODE, "dataset", "failures_2023.csv")

COLUMNS = [
    "date", "end", "dataset", "tag", "status", "n_repos", "repos_not_run", "n_items", "sessions",
    "model", "model_version", "runtime", "seed", "sample", "max_steps_per_file", "per_file_budget_s", "levers",
    "git_commit", "workers", "wall_clock_time", "active_time_s",
    "worker_time_total_s", "time_per_repo_mean_s", "time_per_repo_median_s", "time_per_repo_max_s", "time_coverage",
    "model_calls_total", "model_calls_mean", "tokens_total", "tokens_mean", "cost_coverage",
    "result", "notes",
]
REPO_COLUMNS = [
    "repository", "result", "stop_reason", "notebooks", "notebooks_fixed", "import_resolved", "seconds", "model_calls",
    "tokens", "missing_imports_start", "missing_imports_end", "actions", "grounded", "model_proposed",
    "lowest_confidence", "levers_used",
]
_ISO = re.compile(r"(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\+\d\d:\d\d|Z)?)$")


# ------------------------------------------------------------------ reading

def read_jsonl(path: str) -> list[dict]:
    if not os.path.exists(path):
        return []
    with open(path, encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def read_json(path: str):
    if not os.path.exists(path):
        return None
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def load_annotations(path: str = ANNOTATIONS) -> dict:
    return read_json(path) or {}


def tag_of(results_path: str, results_dir: str = RESULTS) -> str:
    rel = os.path.relpath(os.path.abspath(results_path), os.path.abspath(results_dir))
    if rel.startswith(".."):
        rel = os.path.basename(results_path)
    return rel[: -len(".jsonl")] if rel.endswith(".jsonl") else rel


# reports and the EnvBench replay's inputs and harness output: files in there are not evaluation runs
_NOT_RUN_FOLDERS = ("transparency", "envbench_replay")


def saved_tags(results_dir: str = RESULTS) -> list[str]:
    """Every run with a result file or a metadata file, including those in sub-folders such as invalid_no_llm_connection."""
    tags = set()
    for folder, dirs, files in os.walk(results_dir):
        dirs[:] = [d for d in dirs if d not in _NOT_RUN_FOLDERS]
        for name in files:
            for suffix in (".jsonl", ".meta.json"):
                if name.endswith(suffix) and not name.endswith(".sessions.jsonl"):
                    tags.add(os.path.relpath(os.path.join(folder, name[: -len(suffix)]), results_dir))
    return sorted(tags)


_gigascience_cache: dict[str, set] = {}


def gigascience_repositories(path: str = GIGASCIENCE_CSV) -> set:
    if path not in _gigascience_cache:
        found = set()
        if os.path.exists(path):
            with open(path, newline="", encoding="utf-8") as f:
                found = {row["repository"] for row in csv.DictReader(f)}
        _gigascience_cache[path] = found
    return _gigascience_cache[path]


def dataset_of(tag: str, meta: dict, rows: list[dict]) -> str:
    name = os.path.basename(str((meta or {}).get("dataset") or ""))
    base = os.path.basename(tag)
    only_envbench_check = bool(rows) and all(r.get("notebook_path") == "envbench_check.py" for r in rows)
    if name.startswith("envbench") or base.startswith("envbench") or only_envbench_check:
        return "EnvBench"
    if name.startswith("hg2k") or base.startswith("hg2k"):
        return "HG2.9K"
    if base.startswith("url_"):
        return "ad-hoc (URL run)"
    repos = {r.get("repository") for r in rows}
    known = gigascience_repositories()
    if (repos and repos <= known) or name == "failures_2023.csv":
        return "GigaScience"
    return UNKNOWN


# ------------------------------------------------------------------ per repository

def group_repos(rows: list[dict]) -> dict[str, list[dict]]:
    grouped: dict[str, list[dict]] = {}
    for r in rows:
        grouped.setdefault(r.get("repository") or UNKNOWN, []).append(r)
    return grouped


def _known_sum(rows: list[dict], key: str):
    values = [r[key] for r in rows if r.get(key) is not None]
    return sum(values) if values else UNKNOWN


def repo_seconds(rows: list[dict]):
    """`repo_seconds` is the repository's wall-clock, copied onto every row of that repository: take it once, never add."""
    values = {r["repo_seconds"] for r in rows if r.get("repo_seconds") is not None}
    if not values:
        return UNKNOWN
    if len(values) > 1:
        raise ValueError(f"{rows[0].get('repository')}: rows of one repository carry different repo_seconds {sorted(values)}")
    return values.pop()


def repo_record(repository: str, rows: list[dict], dataset: str) -> dict:
    skipped = [r for r in rows if ah.not_attempted_reason(r)]
    fixed = [r for r in rows if r.get("fixed") and not ah.not_attempted_reason(r)]
    stops = sorted({str(r.get("stop_reason") or "") for r in rows} - {""})
    missing_start = missing_end = UNKNOWN
    import_resolved = "n/a"
    if dataset == "EnvBench" and len(rows) == 1:
        c = ae.classify(rows[0])
        result = "passed as is" if c["bucket"] == "passed_as_is" else "passed (fixed)" if c["pass"] else \
            "not run" if c["skipped"] else "failed"
        missing_start = c["issues_initial"] if c["issues_initial"] is not None else UNKNOWN
        missing_end = c["issues_final"] if c["issues_final"] is not None else UNKNOWN
    elif len(rows) == 1:
        r = rows[0]
        result = "not run" if skipped else "passed as is" if fixed and r.get("passed_without_agent_action") else \
            "passed (fixed)" if fixed else "failed"
        if dataset == "HG2.9K":
            import_resolved = "yes" if ah.classify(r, None)["import_resolved"] else "no"
    else:
        result = f"{len(fixed)} of {len(rows)} notebooks passed" + (f", {len(skipped)} not run" if skipped else "")
    if not stops and skipped:
        stops = sorted({ah.not_attempted_reason(r) for r in skipped})
    if skipped and len(rows) == 1:
        error = (rows[0].get("error") or "").replace("\n", " ")[:100]
        stops = [s for s in stops if s != "error"] + ([f"error: {error}"] if error else [])

    with_actions = [r for r in rows if r.get("fix_actions") is not None]
    if with_actions:
        actions = [a for r in with_actions for a in r["fix_actions"]]
        has_grounding = all(a.get("grounding") for a in actions)
        grounded = sum(a.get("grounding") == "metadata_grounded" for a in actions) if has_grounding else UNKNOWN
        proposed = sum(a.get("grounding") == "llm_proposed" for a in actions) if has_grounding else UNKNOWN
        confidences = [a.get("confidence") for a in actions]
        if not actions:
            lowest = "none (no actions)"
        elif all(confidences):
            lowest = min(confidences, key=lambda c: ae.CONF_RANK.get(c, -1))
        else:
            lowest = UNKNOWN
        n_actions = len(actions)
    else:
        n_actions = grounded = proposed = lowest = UNKNOWN
    used = sorted({a["lever"] for r in rows for a in r.get("fix_actions") or [] if a.get("lever")})
    # "none" only where the run recorded its levers at all; older rows have no such field
    levers = " ".join(used) if used else "none" if with_actions and any("levers" in r for r in with_actions) else UNKNOWN
    return {
        "repository": repository, "result": result, "stop_reason": "; ".join(stops) or UNKNOWN,
        "notebooks": len(rows), "notebooks_fixed": len(fixed), "import_resolved": import_resolved,
        "seconds": repo_seconds(rows), "model_calls": _known_sum(rows, "llm_calls"),
        "tokens": _known_sum(rows, "total_tokens"), "missing_imports_start": missing_start,
        "missing_imports_end": missing_end, "actions": n_actions, "grounded": grounded, "model_proposed": proposed,
        "lowest_confidence": lowest, "levers_used": levers,
        "_rows_without_cost": sum(1 for r in rows if r.get("llm_calls") is None), "_skipped": len(skipped) == len(rows),
    }


def per_repo(rows: list[dict], dataset: str) -> list[dict]:
    return [repo_record(name, group, dataset) for name, group in sorted(group_repos(rows).items())]


def _num(value: float):
    value = round(value, 1)
    return int(value) if value == int(value) else value


def aggregate(records: list[dict]) -> dict:
    """The run's cost figures, computed from the per-repository records (known values only, with coverage)."""
    n = len(records)
    times = [r["seconds"] for r in records if r["seconds"] != UNKNOWN]
    calls = [r["model_calls"] for r in records if r["model_calls"] != UNKNOWN]
    tokens = [r["tokens"] for r in records if r["tokens"] != UNKNOWN]
    out = {
        "worker_time_total_s": _num(sum(times)) if times else UNKNOWN,
        "time_per_repo_mean_s": _num(statistics.mean(times)) if times else UNKNOWN,
        "time_per_repo_median_s": _num(statistics.median(times)) if times else UNKNOWN,
        "time_per_repo_max_s": _num(max(times)) if times else UNKNOWN,
        "time_coverage": f"{len(times)} of {n} repos",
        "model_calls_total": sum(calls) if calls else UNKNOWN,
        "model_calls_mean": _num(statistics.mean(calls)) if calls else UNKNOWN,
        "tokens_total": sum(tokens) if tokens else UNKNOWN,
        "tokens_mean": _num(statistics.mean(tokens)) if tokens else UNKNOWN,
    }
    unrecorded = sum(r["_rows_without_cost"] for r in records)
    out["cost_coverage"] = f"{len(calls)} of {n} repos" + (f"; {unrecorded} result rows carry no cost" if unrecorded else "")
    return out


def result_text(dataset: str, rows: list[dict], status: str) -> str:
    if not rows:
        return "no result rows"
    if status == "invalid":
        return "not a result (invalid run)"
    latest = list({(r.get("repository"), r.get("notebook_path")): r for r in rows}.values())
    if dataset == "EnvBench":
        p = ae.analyse(latest)["pass"]
        return f"{p['k']}/{p['n']} passed = {100 * p['k'] / p['n']:.1f} %"
    if dataset == "HG2.9K":
        d = ah.analyse(latest, {})["definitions"]
        n = len(latest)
        return (f"import-resolved {d['import_resolved']['k']}/{n} = {100 * d['import_resolved']['k'] / n:.1f} %; "
                f"strict {d['strict']['k']}/{n} = {100 * d['strict']['k'] / n:.1f} %")
    fixed = [r for r in latest if r.get("fixed")]
    as_is = sum(1 for r in fixed if r.get("passed_without_agent_action"))
    return f"{len(fixed)}/{len(latest)} notebook rows passed ({as_is} without an agent action); raw count, not the in-scope rate"


# ------------------------------------------------------------------ run metadata

# what `server_model_info` / `start_session` write when the server's list told nothing: the session log keeps the reason,
# the ledger says "unknown"
_NO_VERSION = ("model list not readable", "model not in the server's list")
SLEEP_NOTE_FROM_S = 60


def served_log_path(results_dir: str, tag: str) -> str:
    return os.path.join(results_dir, f"{tag}.served_models.log")


def served_text(entries: list[dict]) -> str:
    parts = []
    for e in entries:
        fingerprint = f"system_fingerprint {e['system_fingerprint']}" if e["system_fingerprint"] else "no system_fingerprint"
        parts.append(f"{e['model'] or 'no model name'}, {fingerprint} ({e['responses']} responses)")
    return "; ".join(parts)


def model_version_text(served: list[dict], listed: str, covers: bool) -> str:
    """What the responses reported, then what the server's model list said; "unknown" when there is neither."""
    parts = []
    if served:
        parts.append("responses: " + served_text(served) + ("" if covers else " [not every session recorded]"))
    if listed:
        parts.append("server list: " + listed)
    return " | ".join(parts) or UNKNOWN

def parse_time(text: str):
    m = _ISO.search(str(text or ""))
    if not m:
        return None
    return dt.datetime.fromisoformat(m.group(1).replace("Z", "+00:00"))


def session_starts(rows: list[dict]) -> list[dt.datetime]:
    """One distinct run_id per session that wrote rows (the harness stamps each invocation's start into it)."""
    return sorted(t for t in {parse_time(r.get("run_id")) for r in rows} if t)


def files_not_in_commit(files: dict, commit: str, repo_root: str = ROOT) -> list[str]:
    """Which of the recorded files (path under code/ -> sha256) are absent from, or different in, that commit."""
    differing = []
    for path, digest in files.items():
        shown = subprocess.run(["git", "-C", repo_root, "show", f"{commit}:code/{path}"], capture_output=True)
        if shown.returncode != 0 or hashlib.sha256(shown.stdout).hexdigest() != digest:
            differing.append(path)
    return differing


def git_state(config: dict, repo_root: str = ROOT) -> str:
    """The commit the run started on, checked against the file hashes the run recorded: a run may have used files that
    were only committed later (or never)."""
    head = str((config or {}).get("git_head") or "")
    files = (config or {}).get("files_sha256") or {}
    if not head:
        return ""
    differing = files_not_in_commit(files, head, repo_root) if files else []
    if not differing:
        return head[:7]
    text = f"{head[:7]} + {len(differing)} of {len(files)} recorded files not as in that commit"
    later = subprocess.run(["git", "-C", repo_root, "rev-list", "--reverse", f"{head}..HEAD"], capture_output=True, text=True)
    for commit in later.stdout.split():
        if not files_not_in_commit(files, commit, repo_root):
            return f"{text}; all {len(files)} match {commit[:7]}"
    return f"{text} (hashes in config)"


def workers_from_config(config: dict):
    command = str((config or {}).get("command") or "")
    if not command:
        return None
    parts = shlex.split(command)
    return int(parts[parts.index("--workers") + 1]) if "--workers" in parts else None


def session_facts(sessions: list[dict], rows: list[dict]) -> dict:
    """Times and settings from the session log written since this ledger exists. Wall clock is given only when the log
    covers the run from its first result row and every logged session has an end."""
    starts = {e["session_id"]: e for e in sessions if e.get("event") == "start"}
    ends = {e["session_id"]: e for e in sessions if e.get("event") == "end"}
    if not starts:
        return {}
    began = sorted(parse_time(e["time"]) for e in starts.values())
    first_row = session_starts(rows)[:1]
    covers = not first_row or began[0] <= first_row[0] + dt.timedelta(seconds=120)
    facts = {"first_start": began[0], "n": len(starts), "covers": covers}
    ordered = sorted(starts.values(), key=lambda e: e["time"])
    for key in ("workers", "git_commit", "model_version"):
        values = []
        for e in ordered:
            if e.get(key) not in (None, "") and str(e[key]) not in values and not str(e[key]).startswith(_NO_VERSION):
                values.append(str(e[key]))
        if values and covers:
            facts[key] = " then ".join(values)
    if covers and set(starts) <= set(ends):
        spans = [(parse_time(ends[i]["time"]) - parse_time(starts[i]["time"])).total_seconds() for i in starts]
        last = max(parse_time(e["time"]) for e in ends.values())
        facts["end"] = last
        facts["wall_clock_s"] = (last - began[0]).total_seconds()
        facts["active_s"] = sum(spans)
        if all(ends[i].get("awake_s") is not None for i in starts):
            facts["asleep_s"] = max(0.0, facts["active_s"] - sum(ends[i]["awake_s"] for i in starts))
    return facts


def build_run_row(tag: str, results_dir: str = RESULTS, annotations: dict | None = None, note: str = "") -> dict:
    annotations = load_annotations() if annotations is None else annotations
    base = os.path.join(results_dir, tag)
    rows = read_jsonl(base + ".jsonl")
    meta = read_json(base + ".meta.json") or {}
    config = read_json(base + ".config.json") or {}
    ann = (annotations.get("runs") or {}).get(tag, {})
    elsewhere = ann.get("recorded_elsewhere") or {}
    facts = session_facts(read_jsonl(base + ".sessions.jsonl"), rows)
    dataset = dataset_of(tag, meta, rows)
    status = ann.get("status") or ("no results" if not rows else "recorded")
    records = per_repo(rows, dataset)

    starts = session_starts(rows)
    candidates = starts[:1] + ([facts["first_start"]] if facts else [])
    if not candidates:
        candidates = [t for t in [parse_time(meta.get("started_at"))] if t]
    date = min(candidates).isoformat() if candidates else UNKNOWN

    def pick(key, recorded):
        if recorded not in (None, ""):
            return recorded
        if key in elsewhere:
            return f"{elsewhere[key]['value']} (write-up)"
        return UNKNOWN

    def setting(key):
        if key not in meta:
            return UNKNOWN
        return meta[key] if meta[key] != "" else "none"

    n_sessions = max(len(starts), facts.get("n", 0)) if (starts or facts) else UNKNOWN
    notes = [ann.get("note", ""), note]
    if isinstance(n_sessions, int) and n_sessions > 1:
        notes.append(f"{n_sessions} sessions (paused/resumed); model and settings are those in the last session's metadata")
    if facts.get("asleep_s", 0) >= SLEEP_NOTE_FROM_S:
        notes.append(f"the computer was asleep for about {_num(round(facts['asleep_s']))} s of the active time")
    row = {
        "date": date,
        "end": facts["end"].isoformat() if "end" in facts else pick("end", None),
        "dataset": dataset, "tag": tag, "status": status,
        "n_repos": len(records), "repos_not_run": sum(r["_skipped"] for r in records), "n_items": len(rows),
        "sessions": n_sessions,
        "model": meta.get("model") or UNKNOWN,
        "model_version": model_version_text(served_model.summarize(served_log_path(results_dir, tag)),
                                            facts.get("model_version", ""), facts.get("covers", False)),
        "runtime": setting("runtime"), "seed": setting("seed"), "sample": setting("sample"),
        "max_steps_per_file": setting("max_steps_per_file"), "per_file_budget_s": setting("per_file_budget_seconds"),
        "levers": setting("levers"),
        "git_commit": pick("git_commit", facts.get("git_commit") or git_state(config)),
        "workers": pick("workers", facts.get("workers") or workers_from_config(config)),
        "wall_clock_time": pick("wall_clock_time", f"{_num(facts['wall_clock_s'])} s" if "wall_clock_s" in facts else None),
        "active_time_s": _num(facts["active_s"]) if "active_s" in facts else UNKNOWN,
        **aggregate(records),
        "result": result_text(dataset, rows, status),
        "notes": ". ".join(n.rstrip(".") for n in notes if n),
    }
    return row


def build_composite_row(spec: dict, results_dir: str = RESULTS) -> tuple[dict, list[dict]]:
    """The merged view a write-up reports (a main run with its retry; the last row per repository wins). It repeats
    spending already listed under the component runs."""
    rows = merged_rows(spec["files"], results_dir)
    meta = read_json(os.path.join(results_dir, spec["files"][0] + ".meta.json")) or {}
    dataset = dataset_of(spec["files"][0], meta, rows)
    records = per_repo(rows, dataset)
    starts = session_starts([r for f in spec["files"] for r in read_jsonl(os.path.join(results_dir, f + ".jsonl"))])
    row = {c: "see components" for c in COLUMNS}
    row.update({
        "date": starts[0].isoformat() if starts else UNKNOWN, "end": UNKNOWN, "dataset": dataset, "tag": spec["tag"],
        "status": "composite", "n_repos": len(records), "repos_not_run": sum(r["_skipped"] for r in records),
        "n_items": len(rows), "model": meta.get("model") or UNKNOWN, "model_version": UNKNOWN,
        "wall_clock_time": UNKNOWN, "active_time_s": UNKNOWN, **aggregate(records),
        "result": result_text(dataset, rows, "composite"),
        "notes": f"merged view of {' + '.join(spec['files'])} (last row per repository wins), as the write-up reports it; "
                 "not additional spending, and it leaves out the replaced first attempts",
    })
    return row, records


def merged_rows(files: list[str], results_dir: str = RESULTS) -> list[dict]:
    last: dict[str, list[dict]] = {}
    for name in files:
        for repository, group in group_repos(read_jsonl(os.path.join(results_dir, name + ".jsonl"))).items():
            last[repository] = group
    return [r for group in last.values() for r in group]


# ------------------------------------------------------------------ writing

def read_ledger(docs: str = DOCS) -> dict[str, dict]:
    path = os.path.join(docs, "run_log.csv")
    if not os.path.exists(path):
        return {}
    with open(path, newline="", encoding="utf-8") as f:
        return {row["tag"]: row for row in csv.DictReader(f)}


def write_ledger(ledger: dict[str, dict], docs: str = DOCS, problems: list[str] | None = None) -> None:
    os.makedirs(docs, exist_ok=True)
    ordered = sorted(ledger.values(), key=lambda r: (str(r["date"]) == UNKNOWN, str(r["date"]), r["tag"]))
    with open(os.path.join(docs, "run_log.csv"), "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=COLUMNS, lineterminator="\n")
        writer.writeheader()
        writer.writerows(ordered)
    with open(os.path.join(docs, "RUN_LOG.md"), "w", encoding="utf-8") as f:
        f.write(render_markdown(ordered, problems))


def write_per_repo(tag: str, records: list[dict], docs: str = DOCS) -> str:
    path = os.path.join(docs, "per_repo", tag.replace(os.sep, "__") + ".csv")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=REPO_COLUMNS, extrasaction="ignore", lineterminator="\n")
        writer.writeheader()
        writer.writerows(records)
    return path


def _short(value) -> str:
    return str(value).replace("|", "\\|")


def _thousands(value) -> str:
    try:
        return f"{int(float(value)):,}"
    except (TypeError, ValueError):
        return str(value)


def render_markdown(ordered: list[dict], problems: list[str] | None = None) -> str:
    out = [
        "# Run log", "",
        "One row per evaluation run, **oldest first** (newest at the bottom). Generated by `code/evaluation/run_log.py`;",
        "do not edit the tables by hand (notes belong in `code/evaluation/run_log_annotations.json` or `--note`).", "",
        "Runs started through `code/evaluation/run_eval.py` add themselves. To add or refresh one by hand, from `code/`:", "",
        "```bash", "python evaluation/run_log.py add evaluation/results/<tag>.jsonl", "```", "",
        "`python evaluation/run_log.py check` reconciles the ledger with the raw rows, the analysis scripts and the figures",
        "quoted in the write-ups. Raw result files are not in the repository, so `backfill` and `check` need a local copy.", "",
        "## How to read it", "",
        "- **unknown** = the run did not record it. Nothing is estimated. **(write-up)** = not in the run's files; taken from a",
        "  figure quoted in a committed write-up (exact quote in the annotations file).",
        "- **Time** is each repository's own wall-clock (clone, container, repair), summed or averaged over repositories. With",
        "  several workers it is larger than the elapsed time. **Wall clock** (start to end, including pauses) was not recorded",
        "  before this ledger existed.",
        "- **Model** is the exact string requested from the endpoint. The server's own version or date was not recorded for any",
        "  earlier run. For a resumed run the metadata file holds the last session only.",
        "- **Totals are lower bounds** where a run was interrupted: a repository cut off mid-run left no row, so its time and",
        "  tokens are lost.",
        "- **No cost column.** No price is recorded for the university model server or for the few OpenAI runs.",
        "- **composite** rows are the merged views the write-ups report; do not add them to the other rows.",
        "- **status**: final, recorded, smoke, superseded, aborted, invalid, partly invalid, no results, composite. Only the",
        "  write-ups' own statements set final, superseded and invalid.", "",
        "## Runs", "",
        "| Start (UTC) | Dataset | Tag | Status | Repos / rows | Model | Workers | Result |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for r in ordered:
        start = str(r["date"])[:16].replace("T", " ")
        out.append("| " + " | ".join(_short(v) for v in (
            start, r["dataset"], f"`{r['tag']}`", r["status"], f"{r['n_repos']} / {r['n_items']}", r["model"], r["workers"],
            r["result"])) + " |")
    out += ["", "## Time and cost", "",
            "| Start (UTC) | Tag | Wall clock | Repo time total (h) | Per repo mean / median / max (s) | Model calls (mean) | Tokens (mean) | Coverage |",
            "|---|---|---|---|---|---|---|---|"]
    for r in ordered:
        total = r["worker_time_total_s"]
        hours = UNKNOWN if str(total) == UNKNOWN else f"{float(total) / 3600:.2f}"
        per = UNKNOWN if str(r["time_per_repo_mean_s"]) == UNKNOWN else \
            f"{r['time_per_repo_mean_s']} / {r['time_per_repo_median_s']} / {r['time_per_repo_max_s']}"
        calls = UNKNOWN if str(r["model_calls_total"]) == UNKNOWN else f"{_thousands(r['model_calls_total'])} ({r['model_calls_mean']})"
        tokens = UNKNOWN if str(r["tokens_total"]) == UNKNOWN else f"{_thousands(r['tokens_total'])} ({_thousands(r['tokens_mean'])})"
        coverage = f"time {r['time_coverage']}; cost {r['cost_coverage']}"
        out.append("| " + " | ".join(_short(v) for v in (
            str(r["date"])[:16].replace("T", " "), f"`{r['tag']}`", r["wall_clock_time"], hours, per, calls, tokens, coverage)) + " |")
    out += ["", "## Settings and notes", "",
            "| Tag | Sessions | Commit | Seed | Steps / budget (s) | Levers | Notes |", "|---|---|---|---|---|---|---|"]
    for r in ordered:
        out.append("| " + " | ".join(_short(v) for v in (
            f"`{r['tag']}`", r["sessions"], r["git_commit"], r["seed"], f"{r['max_steps_per_file']} / {r['per_file_budget_s']}",
            r["levers"], r["notes"] or "")) + " |")
    if problems is not None:
        out += ["", "## Reconciliation (written by the last `backfill`)", ""]
        out += [f"- {p}" for p in problems] if problems else ["No mismatch found."]
    return "\n".join(out) + "\n"


def add_run(results_path: str, results_dir: str | None = None, docs: str = DOCS, annotations: dict | None = None,
            note: str = "") -> dict:
    """Add one run to the ledger, or update its row (a resumed run keeps one row). Writes its per-repository file too."""
    results_dir = results_dir or os.path.dirname(os.path.abspath(results_path))
    tag = tag_of(results_path, results_dir)
    annotations = load_annotations() if annotations is None else annotations
    ledger = read_ledger(docs)
    row = build_run_row(tag, results_dir, annotations, note)
    previous = ledger.get(tag)
    if previous and not note and not (annotations.get("runs") or {}).get(tag, {}).get("note"):
        kept = previous.get("notes", "")
        if kept and kept not in row["notes"]:
            row["notes"] = kept if row["notes"] in kept else f"{kept}. {row['notes']}".strip(". ")
    ledger[tag] = row
    rows = read_jsonl(os.path.join(results_dir, tag + ".jsonl"))
    if rows:
        write_per_repo(tag, per_repo(rows, row["dataset"]), docs)
    write_ledger(ledger, docs)
    return row


def backfill(results_dir: str = RESULTS, docs: str = DOCS, annotations: dict | None = None) -> list[str]:
    annotations = load_annotations() if annotations is None else annotations
    ledger = {}
    wanted = set(annotations.get("per_repo") or [])
    excluded = annotations.get("excluded") or {}
    for tag in saved_tags(results_dir):
        if tag in excluded:
            continue
        ledger[tag] = build_run_row(tag, results_dir, annotations)
        if tag in wanted:
            write_per_repo(tag, per_repo(read_jsonl(os.path.join(results_dir, tag + ".jsonl")), ledger[tag]["dataset"]), docs)
    for spec in annotations.get("composites") or []:
        row, records = build_composite_row(spec, results_dir)
        ledger[spec["tag"]] = row
        write_per_repo(spec["tag"], records, docs)
    write_ledger(ledger, docs)
    problems = check(results_dir, docs, annotations)
    verdict = problems or ["No mismatch between the ledger, the per-repository files, the raw rows, the analysis scripts "
                           "and the figures quoted in the write-ups."]
    write_ledger(ledger, docs, verdict + [f"Not a run, left out: `{t}` ({why})" for t, why in excluded.items()])
    return problems


# ------------------------------------------------------------------ reconciliation

def _close(a, b, tolerance: float = 0.0) -> bool:
    return abs(float(a) - float(b)) <= tolerance + 1e-9


def check_per_repo(tag: str, ledger_row: dict, path: str) -> list[str]:
    """The per-repository file must reproduce the run's totals, mean, median and max."""
    with open(path, newline="", encoding="utf-8") as f:
        records = list(csv.DictReader(f))
    problems = []
    if len(records) != int(ledger_row["n_repos"]):
        problems.append(f"{tag}: per-repo file has {len(records)} repositories, ledger says {ledger_row['n_repos']}")
    for column, pairs in (("seconds", (("worker_time_total_s", sum), ("time_per_repo_mean_s", statistics.mean),
                                       ("time_per_repo_median_s", statistics.median), ("time_per_repo_max_s", max))),
                          ("model_calls", (("model_calls_total", sum), ("model_calls_mean", statistics.mean))),
                          ("tokens", (("tokens_total", sum), ("tokens_mean", statistics.mean)))):
        values = [float(r[column]) for r in records if r[column] != UNKNOWN]
        for key, function in pairs:
            recorded = ledger_row[key]
            if not values or str(recorded) == UNKNOWN:
                if bool(values) == (str(recorded) == UNKNOWN):
                    problems.append(f"{tag}: {key} is {recorded!r} but the per-repo file has {len(values)} known values")
            elif not _close(function(values), recorded, 0.051):
                problems.append(f"{tag}: {key} ledger {recorded} != per-repo {round(function(values), 2)}")
    return problems


def check_raw(tag: str, ledger_row: dict, rows: list[dict]) -> list[str]:
    """A second route to the totals, straight from the raw rows (not through the per-repository records)."""
    problems = []
    for key, field in (("model_calls_total", "llm_calls"), ("tokens_total", "total_tokens")):
        values = [r[field] for r in rows if r.get(field) is not None]
        if values and not _close(sum(values), ledger_row[key]):
            problems.append(f"{tag}: {key} ledger {ledger_row[key]} != raw rows {sum(values)}")
    seconds = {r.get("repository"): r["repo_seconds"] for r in rows if r.get("repo_seconds") is not None}
    if seconds and not _close(sum(seconds.values()), ledger_row["worker_time_total_s"], 0.051):
        problems.append(f"{tag}: worker time ledger {ledger_row['worker_time_total_s']} != raw rows {round(sum(seconds.values()), 1)}")
    return problems


def check_analyzer(tag: str, ledger_row: dict, rows: list[dict]) -> list[str]:
    """The ledger against the cost section of the dataset's own analysis script."""
    dataset = ledger_row["dataset"]
    if dataset not in ("EnvBench", "HG2.9K") or not rows:
        return []
    latest = list({r["repository"]: r for r in rows}.values())
    if dataset == "EnvBench":
        cost, seconds_key = ae.analyse(latest)["cost"], "seconds_per_repository"
    else:
        cost, seconds_key = ah.analyse(latest, {})["cost"], "seconds_per_gist"
    problems = []
    for ours, theirs in (("model_calls_total", ("llm_calls", "total")), ("tokens_total", ("tokens", "total")),
                         ("worker_time_total_s", (seconds_key, "total")), ("time_per_repo_mean_s", (seconds_key, "mean")),
                         ("time_per_repo_median_s", (seconds_key, "median")), ("time_per_repo_max_s", (seconds_key, "max"))):
        expected = (cost.get(theirs[0]) or {}).get(theirs[1])
        if expected is None or str(ledger_row[ours]) == UNKNOWN:
            continue
        if not _close(expected, ledger_row[ours], 0.11):
            problems.append(f"{tag}: {ours} ledger {ledger_row[ours]} != analysis script {expected}")
    return problems


def check_written(figures: list[dict], ledger: dict[str, dict], root: str = ROOT) -> list[str]:
    """The ledger against figures quoted in the write-ups. A disagreement is reported, neither side is changed."""
    problems = []
    for figure in figures:
        row = ledger.get(figure["tag"])
        path = os.path.join(root, figure["file"])
        text = ""
        if os.path.exists(path):
            with open(path, encoding="utf-8") as f:
                text = f.read()
        if figure["quote"] not in text:
            problems.append(f"{figure['tag']}: quote no longer found in {figure['file']}: {figure['quote']!r}")
        if row is None:
            problems.append(f"{figure['tag']}: no ledger row for a figure quoted in {figure['file']}")
            continue
        for key, (expected, tolerance) in (figure.get("expect") or {}).items():
            if str(row[key]) == UNKNOWN or not _close(row[key], expected, tolerance):
                problems.append(f"{figure['tag']}: {key} ledger {row[key]} but {figure['file']} says {expected}")
        for fragment in figure.get("result_contains") or []:
            if fragment not in row["result"]:
                problems.append(f"{figure['tag']}: result {row['result']!r} lacks {fragment!r} quoted in {figure['file']}")
    return problems


def check(results_dir: str = RESULTS, docs: str = DOCS, annotations: dict | None = None, root: str = ROOT) -> list[str]:
    annotations = load_annotations() if annotations is None else annotations
    ledger = read_ledger(docs)
    composites = {s["tag"]: s["files"] for s in annotations.get("composites") or []}
    problems = []
    for tag, row in ledger.items():
        path = os.path.join(docs, "per_repo", tag.replace(os.sep, "__") + ".csv")
        if os.path.exists(path):
            problems += check_per_repo(tag, row, path)
        if tag in composites:
            rows = merged_rows(composites[tag], results_dir)
        else:
            rows = read_jsonl(os.path.join(results_dir, tag + ".jsonl"))
        if rows:
            problems += check_raw(tag, row, rows) + check_analyzer(tag, row, rows)
    problems += check_written(annotations.get("written_figures") or [], ledger, root)
    return problems


# ------------------------------------------------------------------ recording new sessions

def _git(*args: str) -> str:
    done = subprocess.run(["git", "-C", ROOT, *args], capture_output=True, text=True, timeout=20)
    return done.stdout.strip() if done.returncode == 0 else ""


def server_model_info(model: str, base_url: str, api_key: str) -> str:
    """What the endpoint itself reports about the requested model (OpenAI-compatible GET /models), as recorded text."""
    if not base_url:
        return ""
    headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
    request = urllib.request.Request(base_url.rstrip("/") + "/models", headers=headers)
    with urllib.request.urlopen(request, timeout=10) as response:
        listed = json.load(response).get("data") or []
    for entry in listed:
        if entry.get("id") == model:
            kept = {k: v for k, v in entry.items() if k in ("id", "created", "owned_by", "version", "root")}
            # kiste (omlx) answers with the time of the request here: that is no date of the model, so leave it out
            now = dt.datetime.now(dt.timezone.utc).timestamp()
            if isinstance(kept.get("created"), (int, float)) and abs(now - kept["created"]) < 300:
                del kept["created"]
            return json.dumps(kept, sort_keys=True)
    return f"model not in the server's list of {len(listed)}"


def start_session(results_dir: str, tag: str, workers: int, argv: list[str]) -> str:
    now = dt.datetime.now(dt.timezone.utc).replace(microsecond=0)
    session_id = f"{now.isoformat()}-{os.getpid()}"
    head = _git("rev-parse", "HEAD")
    changed = [line for line in _git("status", "--porcelain", "--untracked-files=all", "--", "code").splitlines() if line]
    base_url = os.environ.get("OPENAI_BASE_URL") or ""
    model = os.environ.get("OPENAI_MODEL", "gpt-4o-mini")
    try:
        from repair_tool import credentials  # the same key, chosen by the same host rule, as the model calls use
        version = server_model_info(model, base_url, credentials.api_key_for(base_url))
    except Exception as exc:  # noqa: BLE001 - a missing model list must never stop a run
        version = f"model list not readable ({type(exc).__name__})"
    event = {
        "event": "start", "session_id": session_id, "time": now.isoformat(), "workers": workers,
        "git_commit": (head[:7] + (f" + {len(changed)} uncommitted file(s) under code/" if changed else "")) if head else "",
        "git_dirty": bool(changed), "git_changed": changed[:50], "model": model,
        "model_host": urllib.parse.urlsplit(base_url).hostname or "",
        "model_version": version, "argv": argv,
    }
    _append(results_dir, tag, event)
    return session_id


def start_replay_session(results_dir: str, tag: str, argv: list[str], details: dict | None = None) -> str:
    """Session start for a run that makes NO model calls (the EnvBench replay): when, which commit of this project (and
    whether files under code/ were uncommitted), the command, plus whatever `details` the caller observed (image id,
    pyright version, timeouts ...). The model fields say "not applicable" -- they are not unknown, there is no model.
    Never reads a key, never contacts a server."""
    now = dt.datetime.now(dt.timezone.utc).replace(microsecond=0)
    session_id = f"{now.isoformat()}-{os.getpid()}"
    head = _git("rev-parse", "HEAD")
    changed = [line for line in _git("status", "--porcelain", "--untracked-files=all", "--", "code").splitlines() if line]
    event = {
        "event": "start", "session_id": session_id, "time": now.isoformat(), "kind": "replay",
        "git_commit": (head[:7] + (f" + {len(changed)} uncommitted file(s) under code/" if changed else "")) if head else "",
        "git_changed": changed[:50], "model": "not applicable (no model calls)", "model_host": "not applicable",
        "model_version": "not applicable", "argv": argv,
    }
    event.update(details or {})
    _append(results_dir, tag, event)
    return session_id


def end_session(results_dir: str, tag: str, session_id: str, outcome: str, awake_s: float | None = None) -> None:
    """`awake_s` is the session's duration on the monotonic clock, which does not advance while the computer sleeps."""
    now = dt.datetime.now(dt.timezone.utc).replace(microsecond=0)
    event = {"event": "end", "session_id": session_id, "time": now.isoformat(), "outcome": outcome}
    if awake_s is not None:
        event["awake_s"] = round(awake_s, 1)
    _append(results_dir, tag, event)


def _append(results_dir: str, tag: str, event: dict) -> None:
    os.makedirs(results_dir, exist_ok=True)
    with open(os.path.join(results_dir, f"{tag}.sessions.jsonl"), "a", encoding="utf-8") as f:
        f.write(json.dumps(event) + "\n")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    add = sub.add_parser("add", help="add or update one run")
    add.add_argument("results")
    add.add_argument("--note", default="")
    sub.add_parser("backfill", help="rebuild the ledger from every saved run")
    sub.add_parser("check", help="reconcile the ledger")
    args = parser.parse_args(argv)
    if args.command == "add":
        path = os.path.abspath(args.results)
        inside = path.startswith(os.path.abspath(RESULTS) + os.sep)
        row = add_run(path, RESULTS if inside else None, note=args.note)
        print(f"{row['tag']}: {row['result']} (ledger: {os.path.join(DOCS, 'RUN_LOG.md')})")
        return 0
    problems = backfill() if args.command == "backfill" else check()
    print(f"{len(read_ledger())} ledger rows; {len(problems)} reconciliation problem(s)")
    for p in problems:
        print(" -", p)
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
