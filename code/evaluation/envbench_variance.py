"""Run-to-run variance of the EnvBench evaluation -- TASK_envbench_variance.md.

The headline of ENVBENCH_RESULTS.md stays the single main run (104 of 329). This module only builds the lists for two
small follow-ups and compares runs of the SAME configuration with each other; nothing here changes the headline.

    python evaluation/envbench_variance.py build            # the two lists (+ fingerprints) from the main run
    python evaluation/envbench_variance.py analyze-a  evaluation/results/envbench_py_rerun49.jsonl
    python evaluation/envbench_variance.py analyze-b  run1.jsonl run2.jsonl run3.jsonl
    python evaluation/envbench_variance.py record-config --tag <tag> --csv <list> --workers 3

Part A -- the repositories where the tool installed nothing (49 in the main run): run them once more. Those 49 were
chosen BECAUSE the first attempt went badly, so a second attempt looks better even with no change in the tool (regression
to the mean). The "best of two" figure is therefore reported only as an upper bound, and only on the failures: the 104
passes were not re-run, so no downside was possible.

Part B -- a small, seeded, stratified sample (about 30) run three times. It is NOT a random sample of the 329, so its
pass@1 mean is not an estimate of the full-list rate; it shows how much single runs of the same configuration disagree.
Repositories whose failure is already diagnosed as a harness or scale limit are left out of both parts (KNOWN_LIMITS),
and repositories that took more than MAX_SECONDS in the main run are left out of the sample to bound the cost (a bias
towards faster repositories, stated in the report).
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import random
import statistics
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from evaluation import analyze_envbench as ae  # noqa: E402
from evaluation.analyze_hg2k import load_rows  # noqa: E402

SEED = 42
SAMPLES = os.path.join(ROOT, "evaluation", "samples")
RESULTS = os.path.join(ROOT, "evaluation", "results")
ALL_CSV = os.path.join(SAMPLES, "envbench_py_all.csv")
MAIN_FILES = [os.path.join(RESULTS, "envbench_py_main.jsonl"), os.path.join(RESULTS, "envbench_py_retry.jsonl")]
MAX_SECONDS = 1800  # main-run worker time above which a repository is not sampled for the three-run part

# Failures with a cause already diagnosed (ENVBENCH_RESULTS.md section 4): re-running would only repeat them, or cost a
# very long time. They are not re-run in part A and not sampled in part B; they stay counted as failures in the headline.
KNOWN_LIMITS = {
    "skrub-data/skrub": "its own Binder postBuild script deletes the working directory (deterministic)",
    "ciscotestautomation/genieparser": "pyright cannot finish on this size under emulation (up to ~3 h 20 min per attempt)",
    "theislab/cellrank": "about 1.8 h per attempt and no pass; pyright slow under emulation",
    "johnsnowlabs/nlu": "stopped twice on 'LLM call failed: no choices' (cause unknown)",
    "nschloe/meshio": "needs a commercial licence key at import (deterministic)",
}

# (stratum, how many), in the order they are drawn: a repository belongs to the first stratum that takes it.
PLAN = [("large", 3), ("nothing", 6), ("near_miss", 7), ("repaired", 8), ("other_failure", 6)]

RUN_ENV = {
    "REPAIR_TOOL_RUNTIME_IMAGE": "repair-tool-runtime-envbench:1-linux-amd64",
    "REPAIR_TOOL_RUN_TIMEOUT": "400 (x container scale 3.0 = 1200 s per target run)",
    "REPAIR_TOOL_NO_EDIT": "envbench_check.py",
    "ENVBENCH_PYRIGHT_TIMEOUT": "default 1100 s (in envbench_check.py)",
}
SIX_LEVERS = "downgrade,conda_fallback,system_deps,interpreter_down,bounded_fallback,code_forward"
CONFIG_FILES = [
    "evaluation/envbench_check.py", "evaluation/envbench_source.py", "evaluation/run_eval.py", "evaluation/run_envbench.sh",
    "evaluation/envbench_variance.py", "evaluation/analyze_envbench.py", "repair_tool/runtime.py", "repair_tool/venv_manager.py",
    "evaluation/samples/envbench_py_all.csv", "docker/Dockerfile.envbench",
]


# ---------------------------------------------------------------- rows

def merged_rows(paths: list[str]) -> dict[str, dict]:
    """One row per repository over several result files, the LAST file winning (as analyze_envbench does)."""
    rows: dict[str, dict] = {}
    for path in paths:
        for r in load_rows(path):
            rows[r["repository"]] = r
    return rows


def did_nothing(row: dict) -> bool:
    return not (row.get("fix_actions") or [])


def nothing_repos(rows: dict[str, dict]) -> list[str]:
    """Attempted failures on which the tool performed no fix action at all (the main run's 49), sorted by name."""
    out = []
    for repo, r in rows.items():
        c = ae.classify(r)
        if not c["pass"] and not c["skipped"] and did_nothing(r):
            out.append(repo)
    return sorted(out)


# ---------------------------------------------------------------- the lists

def assign_strata(rows: dict[str, dict], seed: int = SEED, plan=PLAN, max_seconds: int = MAX_SECONDS,
                  exclude=KNOWN_LIMITS) -> tuple[dict[str, str], dict[str, int]]:
    """({repository: stratum}, {stratum: shortfall}). Deterministic: each stratum shuffles its sorted pool with its own
    seeded generator, so a stratum's picks do not change when another stratum's size does."""
    cls = {repo: ae.classify(r) for repo, r in rows.items()}
    taken: dict[str, str] = {}
    shortfall: dict[str, int] = {}

    def eligible(repo: str) -> bool:
        c = cls[repo]
        return (repo not in exclude and repo not in taken and not c["skipped"] and c["bucket"] != "passed_as_is"
                and c["seconds"] is not None and c["seconds"] <= max_seconds)

    def is_in(stratum: str, repo: str) -> bool:
        c, r = cls[repo], rows[repo]
        final, initial = c["issues_final"], c["issues_initial"]
        if stratum == "large":
            return (initial or 0) > 200
        if stratum == "nothing":
            return not c["pass"] and did_nothing(r)
        if stratum == "near_miss":
            return not c["pass"] and not did_nothing(r) and final is not None and 1 <= final <= 5
        if stratum == "repaired":
            return c["bucket"] == "fixed_by_tool"
        if stratum == "other_failure":
            return not c["pass"] and not did_nothing(r) and (final is None or final > 5)
        raise ValueError(stratum)

    for stratum, n in plan:
        pool = sorted(repo for repo in rows if eligible(repo) and is_in(stratum, repo))
        random.Random(f"{seed}:{stratum}").shuffle(pool)
        picked = pool[:n]
        for repo in picked:
            taken[repo] = stratum
        if len(picked) < n:
            shortfall[stratum] = n - len(picked)
    return taken, shortfall


def list_fingerprint(pairs: list[tuple[str, str]]) -> str:
    h = hashlib.sha256()
    for repo, revision in sorted(pairs):
        h.update(f"{repo}@{revision}\n".encode())
    return h.hexdigest()


def write_list(repos: list[str], out_csv: str, meta: dict, all_csv: str = ALL_CSV) -> dict:
    """Writes the rows of `repos` (same columns, same pinned commits as the full list) and a .meta.json next to it."""
    with open(all_csv, newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        fields = reader.fieldnames
        by_repo = {r["repository"]: r for r in reader}
    missing = [r for r in repos if r not in by_repo]
    if missing:
        raise KeyError(f"not in the full list: {missing}")
    rows = [by_repo[r] for r in sorted(repos)]
    os.makedirs(os.path.dirname(out_csv), exist_ok=True)
    with open(out_csv, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)
    meta = dict(meta, repositories=len(rows), list_sha256=list_fingerprint([(r["repository"], r["revision"]) for r in rows]),
                csv=os.path.relpath(out_csv, ROOT), full_list_sha256=_full_fingerprint(all_csv))
    with open(out_csv.replace(".csv", ".meta.json"), "w", encoding="utf-8") as f:
        json.dump(meta, f, indent=2)
        f.write("\n")
    return meta


def _full_fingerprint(all_csv: str) -> str:
    with open(all_csv, newline="", encoding="utf-8") as f:
        return list_fingerprint([(r["repository"], r["revision"]) for r in csv.DictReader(f)])


def build(main_paths: list[str] = None, out_dir: str = SAMPLES) -> dict:
    main_paths = main_paths or MAIN_FILES
    main = merged_rows(main_paths[:1])  # part A is defined on the main-run rows themselves
    merged = merged_rows(main_paths)
    nothing = nothing_repos(main)
    rerun = [r for r in nothing if r not in KNOWN_LIMITS]
    skipped = {r: KNOWN_LIMITS[r] for r in nothing if r in KNOWN_LIMITS}
    meta_a = write_list(nothing, os.path.join(out_dir, "envbench_py_nothing49.csv"), {
        "what": "main-run repositories on which the tool performed no fix action (attempted, not passed)",
        "source": "evaluation/results/envbench_py_main.jsonl", "not_re_run": skipped})
    meta_r = write_list(rerun, os.path.join(out_dir, "envbench_py_nothing49_rerun.csv"), {
        "what": "the part-A re-run list: the 49 minus the repositories whose cause is already diagnosed", "not_re_run": skipped})
    strata, shortfall = assign_strata(merged)
    meta_b = write_list(list(strata), os.path.join(out_dir, "envbench_py_variance30.csv"), {
        "what": "seeded stratified sample for the three-run variance part (NOT a random sample of the 329)",
        "seed": SEED, "plan": PLAN, "strata": {r: strata[r] for r in sorted(strata)}, "shortfall": shortfall,
        "max_main_run_seconds": MAX_SECONDS, "excluded_known_limits": sorted(KNOWN_LIMITS)})
    return {"nothing49": meta_a, "rerun": meta_r, "variance30": meta_b}


# ---------------------------------------------------------------- analysis

def _median(values: list):
    values = [v for v in values if v is not None]
    return statistics.median(values) if values else None


def analyse_rerun(before: dict[str, dict], after: dict[str, dict], headline_pass: int, total: int = 329,
                  not_re_run: dict[str, str] | None = None) -> dict:
    """Part A: for each re-run repository, what the second attempt did compared with the first."""
    table = []
    for repo in sorted(after):
        b, a = ae.classify(before[repo]), ae.classify(after[repo])
        acted = not did_nothing(after[repo])
        b_final, a_final = b["issues_final"], a["issues_final"]
        if a["skipped"]:
            outcome = "not_run"
        elif a["pass"]:
            outcome = "passed"
        elif a_final is not None and b_final is not None and a_final < b_final:
            outcome = "reduced"
        elif acted:
            outcome = "acted_no_reduction"
        else:
            outcome = "still_nothing"
        table.append({"repository": repo, "before": b_final, "after": a_final, "outcome": outcome,
                      "actions": len(after[repo].get("fix_actions") or []), "calls": a["llm_calls"]})
    counts = {k: sum(1 for t in table if t["outcome"] == k)
              for k in ("passed", "reduced", "acted_no_reduction", "still_nothing", "not_run")}
    newly = counts["passed"]
    return {
        "re_run": len(table), "counts": counts, "table": table, "not_re_run": dict(not_re_run or {}),
        "median_before": _median([t["before"] for t in table]),
        "median_after": _median([t["after"] if t["outcome"] != "passed" else 0 for t in table]),
        "headline_pass": headline_pass, "total": total,
        "upper_bound_pass": headline_pass + newly, "upper_bound_share": round(100 * (headline_pass + newly) / total, 1),
        "headline_share": round(100 * headline_pass / total, 1),
    }


def analyse_variance(runs: list[dict[str, dict]], main_rows: dict[str, dict], strata: dict[str, str]) -> dict:
    """Part B: the same repositories in several runs of one configuration. A repository that did not run in a run
    counts as not passed in that run (and is counted in `not_run`)."""
    repos = sorted(set(strata) & set.intersection(*[set(r) for r in runs])) if runs else []
    n_runs = len(runs)
    per_repo = []
    not_run = 0
    for repo in repos:
        cs = [ae.classify(run[repo]) for run in runs]
        not_run += sum(1 for c in cs if c["skipped"])
        passes = [bool(c["pass"]) for c in cs]
        main_pass = ae.classify(main_rows[repo])["pass"] if repo in main_rows else None
        per_repo.append({"repository": repo, "stratum": strata.get(repo, ""), "passes": passes, "k": sum(passes),
                         "main_pass": main_pass, "finals": [c["issues_final"] for c in cs],
                         "initial": [c["issues_initial"] for c in cs]})
    n = len(per_repo)
    histogram = {k: sum(1 for p in per_repo if p["k"] == k) for k in range(n_runs, -1, -1)}
    per_run = [sum(1 for p in per_repo if p["passes"][i]) for i in range(n_runs)]
    by_stratum = {}
    for p in per_repo:
        s = by_stratum.setdefault(p["stratum"], {"repositories": 0, "pass_runs": 0})
        s["repositories"] += 1
        s["pass_runs"] += p["k"]
    flips = [p for p in per_repo if 0 < p["k"] < n_runs]
    return {
        "repositories": n, "runs": n_runs, "per_run_pass": per_run, "histogram": histogram,
        "pass_at_1_mean": round(statistics.mean(per_run) / n * 100, 1) if n else None,
        "pass_at_n": sum(1 for p in per_repo if p["k"] >= 1), "pass_at_n_share": round(100 * sum(1 for p in per_repo if p["k"] >= 1) / n, 1) if n else None,
        "all_runs_pass": histogram.get(n_runs), "flipped": len(flips), "not_run_cells": not_run,
        "main_run_pass": sum(1 for p in per_repo if p["main_pass"]),
        "by_stratum": by_stratum, "per_repo": per_repo,
    }


# ---------------------------------------------------------------- reports (markdown)

def render_a(s: dict) -> str:
    c = s["counts"]
    lines = [
        f"Re-run: **{s['re_run']}** repositories, the same configuration, a second attempt (tag `envbench_py_rerun49`).",
        "",
        "| Outcome of the second attempt | Repositories |", "|---|---|",
        f"| now **pass** | {c['passed']} |", f"| missing-import count **reduced**, not passing | {c['reduced']} |",
        f"| did something, count not reduced | {c['acted_no_reduction']} |", f"| **still did nothing** | {c['still_nothing']} |",
        f"| did not run | {c['not_run']} |", "",
        f"Missing imports left: median **{s['median_before']} → {s['median_after']}** (first attempt → second attempt).", ""]
    if s["not_re_run"]:
        lines.append("Not re-run (cause already diagnosed; they stay failures in the headline): " +
                     "; ".join(f"`{r}` ({why})" for r, why in sorted(s["not_re_run"].items())) + ".")
        lines.append("")
    lines += [
        f"**Upper bound, not the headline.** The headline stays **{s['headline_pass']}/{s['total']} = {s['headline_share']} %**. "
        f"If the {c['passed']} newly passing repositories were added to it (best of two attempts, on these failures only; the "
        f"{s['headline_pass']} passes were not re-run, so no pass could have turned into a failure), it would be "
        f"{s['upper_bound_pass']}/{s['total']} = {s['upper_bound_share']} %. This is an upper bound: the repositories were chosen because "
        "the first attempt went badly, so a second attempt looks better by chance alone.", "",
        "| Repository | Missing before | after | Outcome | Fix actions |", "|---|---|---|---|---|"]
    for t in s["table"]:
        lines.append(f"| `{t['repository']}` | {t['before']} | {0 if t['outcome'] == 'passed' else t['after']} | {t['outcome']} | {t['actions']} |")
    return "\n".join(lines)


def render_b(s: dict) -> str:
    n, r = s["repositories"], s["runs"]
    lines = [
        f"Sample: **{n}** repositories (seeded, stratified, not random), run **{r}** times with the same configuration.", "",
        "| Run | Passed (of %d) |" % n, "|---|---|"]
    lines += [f"| run {i + 1} | {p} |" for i, p in enumerate(s["per_run_pass"])]
    lines += [f"| main run (same repositories) | {s['main_run_pass']} |", "",
              "Per repository, in how many of the %d runs it passed:" % r, "", "| Passed in | Repositories |", "|---|---|"]
    lines += [f"| {k} of {r} runs | {v} |" for k, v in s["histogram"].items()]
    lines += ["", f"- **pass@1 mean** (average over the {r} runs): **{s['pass_at_1_mean']} %** of this sample.",
              f"- **pass@{r}** (passed in at least one run): **{s['pass_at_n']}/{n} = {s['pass_at_n_share']} %**.",
              f"- **{s['flipped']} of {n} repositories flipped** (passed in some runs and failed in others).",
              "- The sample is not random, so these figures describe the wobble in this sample and are not an estimate of the "
              "full-list rate; with %d repositories they are counts, not precise rates." % n, "",
              "| Stratum | Repositories | Passes over all runs |", "|---|---|---|"]
    lines += [f"| {k} | {v['repositories']} | {v['pass_runs']} of {v['repositories'] * r} |" for k, v in sorted(s["by_stratum"].items())]
    flips = [p for p in s["per_repo"] if 0 < p["k"] < r]
    if flips:
        lines += ["", "Repositories that flipped (missing imports at the end of each run; 0 = pass):", "",
                  "| Repository | Stratum | Passed in | Missing at the end, per run |", "|---|---|---|---|"]
        for p in flips:
            finals = [0 if ok else f for ok, f in zip(p["passes"], p["finals"])]
            lines.append(f"| `{p['repository']}` | {p['stratum']} | {p['k']} of {r} | {', '.join(str(f) for f in finals)} |")
    return "\n".join(lines)


# ---------------------------------------------------------------- configuration record

def _sha256(path: str) -> str:
    with open(path, "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()


def _cmd(tag: str, csv_path: str, workers: int) -> str:
    return (f"evaluation/run_eval.py --failures-csv {csv_path} --sample 0 --seed {SEED} --tag {tag} --runtime docker "
            f"--workers {workers} --levers {SIX_LEVERS} --per-file-budget-minutes 20 --max-steps-per-file 150")


def record_config(tag: str, csv_path: str, workers: int, note: str = "") -> str:
    def run(*cmd):
        try:
            return subprocess.run(cmd, capture_output=True, text=True, timeout=60, cwd=ROOT).stdout.strip()
        except (OSError, subprocess.TimeoutExpired):
            return ""
    config = {
        "tag": tag, "recorded_at_utc": run("date", "-u", "+%Y-%m-%dT%H:%M:%S+00:00"), "env": RUN_ENV,
        "command": _cmd(tag, csv_path, workers),
        "files_sha256": {p: _sha256(os.path.join(ROOT, p)) for p in CONFIG_FILES if os.path.exists(os.path.join(ROOT, p))},
        "git_head": run("git", "rev-parse", "HEAD"),
        "image_id": run("docker", "image", "inspect", RUN_ENV["REPAIR_TOOL_RUNTIME_IMAGE"], "--format", "{{.Id}}"),
        "note": note or "Identical image, levers and budgets to envbench_py_main (TASK_envbench_variance.md).",
    }
    os.makedirs(RESULTS, exist_ok=True)
    out = os.path.join(RESULTS, f"{tag}.config.json")
    with open(out, "w", encoding="utf-8") as f:
        json.dump(config, f, indent=2)
        f.write("\n")
    return out


# ---------------------------------------------------------------- CLI

def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("build")
    pa = sub.add_parser("analyze-a")
    pa.add_argument("rerun")
    pb = sub.add_parser("analyze-b")
    pb.add_argument("runs", nargs="+")
    pb.add_argument("--list", default=os.path.join(SAMPLES, "envbench_py_variance30.meta.json"))
    pc = sub.add_parser("record-config")
    pc.add_argument("--tag", required=True)
    pc.add_argument("--csv", required=True)
    pc.add_argument("--workers", type=int, default=3)
    args = parser.parse_args(argv)

    if args.cmd == "build":
        print(json.dumps(build(), indent=2, default=str))
    elif args.cmd == "analyze-a":
        main_rows = merged_rows(MAIN_FILES[:1])
        merged = merged_rows(MAIN_FILES)
        headline = sum(1 for r in merged.values() if ae.classify(r)["pass"])
        with open(os.path.join(SAMPLES, "envbench_py_nothing49.meta.json"), encoding="utf-8") as f:
            not_re_run = json.load(f).get("not_re_run", {})
        after = merged_rows([args.rerun])
        summary = analyse_rerun(main_rows, after, headline, 329, not_re_run)
        out = args.rerun.replace(".jsonl", ".variance_a.json")
        with open(out, "w", encoding="utf-8") as f:
            json.dump(summary, f, indent=1)
        print(render_a(summary))
    elif args.cmd == "analyze-b":
        with open(args.list, encoding="utf-8") as f:
            strata = json.load(f)["strata"]
        runs = [merged_rows([p]) for p in args.runs]
        summary = analyse_variance(runs, merged_rows(MAIN_FILES), strata)
        out = args.runs[0].replace(".jsonl", ".variance_b.json")
        with open(out, "w", encoding="utf-8") as f:
            json.dump(summary, f, indent=1)
        print(render_b(summary))
    elif args.cmd == "record-config":
        print(record_config(args.tag, args.csv, args.workers))
    return 0


if __name__ == "__main__":
    sys.exit(main())
