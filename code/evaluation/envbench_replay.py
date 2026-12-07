"""Run the generated setup scripts through EnvBench's own evaluation harness, and score what comes back.

Approximate reconstruction -- see replay_script.py. Two images, one harness, one wrapper script:

  ours    the image the tool itself ran in (repair-tool-runtime-envbench) plus `jq` and the EnvBench working directory
  theirs  ghcr.io/jetbrains-research/envbench-python (EnvBench's published image)

EnvBench's harness (evaluation/main.py at commit 1ba2695, unmodified) writes the script and its own `build.sh` into
the repository, runs `/bin/bash -c /data/project/build.sh` in a container and reads `build_output/results.json`.
A repository PASSES when the container exits 0 and the reportMissingImports count is 0.

What this module adds around the harness (and nothing inside it):
  * a shallow checkout of each pinned commit into the harness's own repository folder, so its downloader reuses it
    instead of cloning whole histories;
  * a watchdog that kills a container still running long after the harness has given up on it (the harness does not);
  * a start/end run record (run_log.start_replay_session);
  * scoring, with every timeout and harness failure reported SEPARATELY from a genuine failure to configure.

No model is called; the only network use is the repositories, PyPI/conda and the registries.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
CODE = os.path.dirname(HERE)
sys.path.insert(0, CODE)

REPLAY_DIR = os.path.join(HERE, "results", "envbench_replay")
ENVBENCH = os.path.join(REPLAY_DIR, "EnvBench")
ENVBENCH_COMMIT = "1ba2695018080df3a3606b100fc1dbfad96ea115"
HARNESS_PYTHON = os.path.join(REPLAY_DIR, "venv", "bin", "python")
IMAGES = {
    "ours": "repair-tool-replay-ours:1-linux-amd64",
    "theirs": "ghcr.io/jetbrains-research/envbench-python",
}
DEFAULT_TIMEOUT = 600

# What the harness writes when it gives up (evaluation/conf/config.yaml, exit_codes)
HARNESS_CODES = {-127: "harness_timeout", -777: "harness_timeout", -666: "download_failed", -888: "docker_error",
                 -999: "harness_error", -555: "harness_error"}
KILLED_CODES = (137, 143)

PASS, MISSING, ABORTED, TIMEOUT, DOWNLOAD, HARNESS, NO_RESULT = (
    "pass", "missing_imports", "script_aborted", "timeout", "download_failed", "harness_error", "no_result")
# Categories that say nothing about whether the setup could be configured
NOT_A_CONFIGURATION_RESULT = (TIMEOUT, DOWNLOAD, HARNESS)

_FAILED = re.compile(r"^\[replay\] FAILED: (.*)$", re.M)
_SIDE = re.compile(r"^\[replay\] PYRIGHT_1_1_414 (?:missing_imports=(\d+)|(unavailable|skipped).*)$", re.M)


# ------------------------------------------------------------------ scoring (pure; tested offline)

def failed_steps(logs: str) -> list[str]:
    """Every command the script itself reported as failing (`[replay] FAILED: ...`), in order."""
    return _FAILED.findall(logs or "")


def side_measure(logs: str) -> str:
    """The pyright 1.1.414 side measurement: a count, 'unavailable', 'skipped', or 'absent' (the script never got there)."""
    found = _SIDE.findall(logs or "")
    if not found:
        return "absent"
    count, state = found[-1]
    return count if count != "" else state


def pyright_version(result: dict) -> str:
    return str(((result.get("pyright") or {}).get("version")) or "")


def missing_modules(result: dict, top: int = 5) -> list[str]:
    """The most frequent unresolved imports in pyright's own output."""
    names: dict[str, int] = {}
    for d in (result.get("pyright") or {}).get("generalDiagnostics", []) or []:
        if d.get("rule") == "reportMissingImports":
            m = re.search(r'Import "([^"]+)"', d.get("message", ""))
            if m:
                key = m.group(1).split(".")[0]
                names[key] = names.get(key, 0) + 1
    return [f"{k} x{v}" for k, v in sorted(names.items(), key=lambda kv: -kv[1])[:top]]


def classify(result: dict, limit: int = DEFAULT_TIMEOUT, killed: bool = False) -> dict:
    """One repository's outcome under EnvBench's pass rule, with timeouts and harness failures kept apart.

    pass = the container exited 0 AND results.json holds issues_count == 0. (EnvBench's wrapper ignores pyright's own
    exit code; a script that fails a command stops at `set -e`, so the container exits non-zero.)"""
    code = result.get("exit_code")
    seconds = float(result.get("execution_time") or 0.0)
    logs = result.get("container_logs") or ""
    out = {
        "repository": result.get("repo_name", ""), "exit_code": code, "seconds": round(seconds, 1),
        "slower_than_limit": seconds > limit, "issues_count": result.get("issues_count") if "pyright" in result else None,
        "failed_steps": failed_steps(logs), "pyright_version": pyright_version(result),
        "pyright_1_1_414": side_measure(logs), "missing_modules": missing_modules(result),
    }
    if code in HARNESS_CODES:
        kind = HARNESS_CODES[code]
        out["category"] = {"harness_timeout": TIMEOUT, "download_failed": DOWNLOAD}.get(kind, HARNESS)
        out["detail"] = {-127: "harness gave up waiting (connection)", -777: "harness gave up waiting (container read timeout)"}.get(code, kind)
    elif killed or code in KILLED_CODES:
        out["category"], out["detail"] = TIMEOUT, "container killed after the harness had stopped waiting"
    elif code is None:
        out["category"], out["detail"] = NO_RESULT, "no exit code recorded"
    elif code != 0:
        out["category"] = ABORTED
        out["detail"] = f"setup script or build wrapper exited {code}" + (f"; last failing step: {out['failed_steps'][-1]}" if out["failed_steps"] else "")
    elif "pyright" not in result or "issues_count" not in result:
        out["category"], out["detail"] = NO_RESULT, "exit 0 but no pyright result was written"
    elif result["issues_count"] == 0:
        out["category"], out["detail"] = PASS, ""
    else:
        out["category"] = MISSING
        out["detail"] = f"{result['issues_count']} missing imports"
    out["timeout_threat"] = out["category"] == TIMEOUT or (out["category"] == ABORTED and seconds >= 0.9 * limit)
    return out


def summarize(outcomes: list[dict], total: int = 329) -> dict:
    """Counts over the denominator of 329 (a repository we never replayed is a failure, as in the in-place figure)."""
    cats: dict[str, int] = {}
    for o in outcomes:
        cats[o["category"]] = cats.get(o["category"], 0) + 1
    passes = cats.get(PASS, 0)
    return {
        "replayed": len(outcomes), "pass": passes, "rate_of_total": round(100.0 * passes / total, 2), "categories": cats,
        "not_a_configuration_result": sum(cats.get(c, 0) for c in NOT_A_CONFIGURATION_RESULT),
        "upper_bound_if_all_timeouts_passed": round(100.0 * (passes + sum(cats.get(c, 0) for c in NOT_A_CONFIGURATION_RESULT)) / total, 2),
        "slower_than_limit": sum(o["slower_than_limit"] for o in outcomes),
    }


def overdue(containers: list[tuple[str, float]], now: float, grace_after: float) -> list[str]:
    """Container ids that started more than `grace_after` seconds ago (pure, so the watchdog's rule is testable)."""
    return [cid for cid, started in containers if now - started > grace_after]


# ------------------------------------------------------------------ doing things (not unit tested: need Docker)

def _run(cmd: list[str], **kw) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, capture_output=True, text=True, **kw)


def image_info(image: str) -> dict:
    """What the record needs to name the exact image: its id and registry digest as Docker reports them (with Docker's
    containerd image store the id is the digest of the image index), and what a container of it really is."""
    done = _run(["docker", "image", "inspect", image])
    if done.returncode != 0:
        return {"image": image, "error": done.stderr.strip()[:200]}
    data = json.loads(done.stdout)[0]
    probe = _run(["docker", "run", "--rm", "--entrypoint", "/bin/bash", image, "-c",
                  "uname -m; id -un; (pip show pyright 2>/dev/null | sed -n 2p) || true; (python --version 2>&1) || true"])
    lines = [x for x in probe.stdout.splitlines() if x.strip()]
    return {"image": image, "image_id": data.get("Id"), "repo_digests": data.get("RepoDigests") or [],
            "container_machine": lines[0] if lines else "", "container_user": lines[1] if len(lines) > 1 else "",
            "image_pyright": lines[2] if len(lines) > 2 else "", "image_default_python": lines[3] if len(lines) > 3 else ""}


def prepare_repositories(input_jsonl: str, repo_data: str) -> dict:
    """Shallow checkout of every pinned commit into the harness's own repository folder (name@sha). Already present is kept."""
    os.makedirs(repo_data, exist_ok=True)
    made, kept, failed = 0, 0, []
    with open(input_jsonl, encoding="utf-8") as f:
        wanted = [json.loads(line) for line in f if line.strip()]
    for item in wanted:
        name, sha = item["repository"], item["revision"]
        path = os.path.join(repo_data, f"{name.replace('/', '__')}@{sha}")
        if os.path.isdir(os.path.join(path, ".git")):
            kept += 1
            continue
        steps = [["git", "init", "-q", path], ["git", "-C", path, "remote", "add", "origin", f"https://github.com/{name}.git"],
                 ["git", "-C", path, "fetch", "-q", "--depth", "1", "origin", sha], ["git", "-C", path, "checkout", "-q", "FETCH_HEAD"]]
        ok = all(_run(c, timeout=900).returncode == 0 for c in steps)
        if ok:
            # Docker Desktop on macOS refuses the wrapper's `chmod -R 777 .` on git's read-only (0444) pack files even for
            # root; a Linux host has no such problem. Making the checkout user-writable removes a Mac artefact, nothing else.
            _run(["chmod", "-R", "u+w", path])
            made += 1
        else:
            subprocess.run(["rm", "-rf", path])
            # GitHub no longer serves some pinned commits; EnvBench's own downloader then uses its Hugging Face archive
            # (the same fallback the original run needed). Let it do that now, then apply the same permission fix.
            fetched = _run([HARNESS_PYTHON, "-c",
                            "import sys; sys.path.insert(0, sys.argv[1]); from env_setup_utils.repo_downloader import RepoDownloader as R; "
                            "sys.exit(0 if R(output_dir=sys.argv[2], hf_name='JetBrains-Research/EnvBench', language='python').download(sys.argv[3], sys.argv[4]) else 1)",
                            ENVBENCH, os.path.abspath(repo_data), name, sha], timeout=1800).returncode == 0
            if fetched:
                _run(["chmod", "-R", "u+w", path])
                made += 1
            else:
                failed.append(name)
    return {"made": made, "kept": kept, "left_to_their_downloader": failed}


def watchdog(image: str, stop: threading.Event, grace_after: float, log_path: str) -> None:
    """The harness stops waiting for a container after about two timeouts but never kills it; kill the stragglers."""
    while not stop.wait(30):
        listed = _run(["docker", "ps", "--filter", f"ancestor={image}", "--format", "{{.ID}}"]).stdout.split()
        containers = []
        for cid in listed:
            started = _run(["docker", "inspect", "-f", "{{.State.StartedAt}}", cid]).stdout.strip()
            try:
                import datetime as dt

                containers.append((cid, dt.datetime.fromisoformat(started.replace("Z", "+00:00").split(".")[0] + "+00:00").timestamp()))
            except ValueError:
                continue
        for cid in overdue(containers, time.time(), grace_after):
            _run(["docker", "kill", cid])
            with open(log_path, "a", encoding="utf-8") as f:
                f.write(json.dumps({"time": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "killed": cid}) + "\n")


def run_stage(stage: str, input_jsonl: str, out_dir: str, workers: int, timeout: int, image: str | None = None) -> int:
    from evaluation import run_log

    image = image or IMAGES[stage]
    out_dir, input_jsonl = os.path.abspath(out_dir), os.path.abspath(input_jsonl)  # the harness runs in another folder
    repo_data = os.path.join(REPLAY_DIR, "repo_data")
    os.makedirs(out_dir, exist_ok=True)
    prep = prepare_repositories(input_jsonl, repo_data)
    details = {"stage": stage, "image": image_info(image), "workers": workers, "container_timeout_s": timeout,
               "envbench_commit": ENVBENCH_COMMIT, "input": os.path.relpath(input_jsonl, CODE), "checkout": prep,
               "docker": _run(["docker", "info", "--format", "{{.ServerVersion}} {{.OSType}}/{{.Architecture}} mem={{.MemTotal}} cpus={{.NCPU}}"]).stdout.strip()}
    tag = f"envbench_replay_{stage}"
    session = run_log.start_replay_session(out_dir, tag, sys.argv[:], details)
    cmd = [HARNESS_PYTHON, "main.py", "language=python", "eval_tool=opensource", "input.mode=local", f"input.local={os.path.abspath(input_jsonl)}",
           "input.use_scripts=true", "output.mode=local", "+operation.rewrite_results=false",
           f"operation.dirs.repo_data={repo_data}", f"operation.dirs.json_results={os.path.join(out_dir, 'json')}",
           f"operation.dirs.tmp={os.path.join(out_dir, 'tmp')}", f"operation.dirs.eval_results={os.path.join(out_dir, 'eval')}",
           f"operation.pool_config.max_workers={workers}", f"docker.container_timeout={timeout}", f"docker.image.python={image}",
           f"hydra.run.dir={os.path.join(out_dir, 'hydra')}"]
    stop = threading.Event()
    thread = threading.Thread(target=watchdog, args=(image, stop, 2 * timeout + 120, os.path.join(out_dir, "watchdog.jsonl")), daemon=True)
    thread.start()
    outcome = "completed"
    try:
        done = subprocess.run(cmd, cwd=os.path.join(ENVBENCH, "evaluation"), env=dict(os.environ, PYTHONPATH=ENVBENCH))
        if done.returncode != 0:
            outcome = f"failed: harness exited {done.returncode}"
    except KeyboardInterrupt:
        outcome = "interrupted"
        raise
    finally:
        stop.set()
        run_log.end_session(out_dir, tag, session, outcome)
    return 0 if outcome == "completed" else 1


def load_results(out_dir: str) -> list[dict]:
    folder = os.path.join(out_dir, "json", "results")
    results = []
    if os.path.isdir(folder):
        for name in sorted(os.listdir(folder)):
            with open(os.path.join(folder, name), encoding="utf-8") as f:
                results.append(json.load(f))
    return results


def killed_containers(out_dir: str) -> int:
    path = os.path.join(out_dir, "watchdog.jsonl")
    return sum(1 for _ in open(path, encoding="utf-8")) if os.path.exists(path) else 0


def score_stage(out_dir: str, limit: int = DEFAULT_TIMEOUT) -> tuple[list[dict], dict]:
    outcomes = [classify(r, limit) for r in load_results(out_dir)]
    summary = summarize(outcomes)
    summary["containers_killed_by_watchdog"] = killed_containers(out_dir)
    with open(os.path.join(out_dir, "scores.json"), "w", encoding="utf-8") as f:
        json.dump({"limit_s": limit, "summary": summary, "outcomes": outcomes}, f, indent=1)
    return outcomes, summary


def merge_stage(first: list[dict], replacements: dict[str, dict]) -> dict[str, dict]:
    """One outcome per repository; a repository whose first attempt was a harness artifact (not a configuration
    result) is replaced by its re-run. Everything replaced is named by the caller in the report."""
    merged = {o["repository"]: o for o in first}
    merged.update(replacements)
    return merged


def per_repository_table(base: str = REPLAY_DIR) -> tuple[list[dict], dict]:
    """The per-repository comparison (in place -> our image -> their image) and the headline counts, from the scored
    folders. Re-runs: flask-security's first attempt in both images failed on a Docker-Desktop permission error
    (a harness artifact, not a configuration result) and is replaced by its re-run; the two repositories that timed out
    in our image keep that outcome and show the result of their one re-run with a 3600 s limit in its own column."""
    def load(name: str) -> list[dict]:
        with open(os.path.join(base, name, "scores.json"), encoding="utf-8") as f:
            return json.load(f)["outcomes"]

    with open(os.path.join(base, "replay_manifest.json"), encoding="utf-8") as f:
        manifest = {m["repository"]: m for m in json.load(f)["repositories"] if m["variant"] == "as_recorded"}
    artifact = {o["repository"]: o for o in load("rerun_flask_ours")}
    ours = merge_stage(load("ours"), artifact)
    theirs = merge_stage(load("theirs"), {o["repository"]: o for o in load("rerun_flask_theirs")})
    long_rerun = {o["repository"]: o for o in load("rerun_timeouts_ours")}
    rows = []
    for name in sorted(manifest):
        m, o, t = manifest[name], ours[name], theirs[name]
        rows.append({
            "repository": name, "passed_in_place": True, "passed_as_is_in_place": m["passed_as_is"], "python": m["python"],
            "flags": " ".join(m["flags"]), "ours": o["category"], "ours_seconds": o["seconds"],
            "ours_rerun_3600s": long_rerun[name]["category"] if name in long_rerun else "",
            "theirs": t["category"], "theirs_seconds": t["seconds"], "theirs_over_600s": t["slower_than_limit"],
            "theirs_tolerated_failed_steps": len(t["failed_steps"]), "theirs_pyright": t["pyright_version"],
            "theirs_pyright_1_1_414": t["pyright_1_1_414"], "theirs_missing_modules": "; ".join(t["missing_modules"]),
        })
    summary = {"in_place": 104, "ours": summarize(list(ours.values())), "theirs": summarize(list(theirs.values()))}
    summary["ours_after_long_rerun_passes"] = summary["ours"]["pass"] + sum(1 for o in long_rerun.values() if o["category"] == PASS)
    for key, stage in (("ours", ours), ("theirs", theirs)):
        within = [o for o in stage.values() if o["category"] == PASS and not o["slower_than_limit"]]
        summary[key]["pass_within_600s"] = len(within)
        summary[key]["rate_pass_within_600s"] = round(100.0 * len(within) / 329, 2)
    return rows, summary


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("generate", help="write the setup scripts (offline)")
    run = sub.add_parser("run", help="run the scripts through EnvBench's harness")
    run.add_argument("stage", choices=sorted(IMAGES))
    run.add_argument("--input", default=os.path.join(REPLAY_DIR, "replay_input.jsonl"))
    run.add_argument("--out", help="default: <replay dir>/<stage>")
    run.add_argument("--workers", type=int, default=2)
    run.add_argument("--timeout", type=int, default=DEFAULT_TIMEOUT)
    table = sub.add_parser("table", help="write the per-repository comparison and the headline counts")
    table.add_argument("--csv", default=os.path.join(os.path.dirname(CODE), "docs", "envbench_replay_per_repo.csv"))
    score = sub.add_parser("score", help="score a finished (or partly finished) stage")
    score.add_argument("stage")
    score.add_argument("--out")
    score.add_argument("--timeout", type=int, default=DEFAULT_TIMEOUT)
    args = parser.parse_args(argv)
    if args.command == "generate":
        from evaluation import replay_script

        print(replay_script.write_all(REPLAY_DIR))
        return 0
    if args.command == "table":
        import csv

        rows, summary = per_repository_table()
        with open(args.csv, "w", encoding="utf-8", newline="") as f:
            w = csv.DictWriter(f, fieldnames=list(rows[0]))
            w.writeheader()
            w.writerows(rows)
        print(json.dumps(summary, indent=1))
        return 0
    out = args.out or os.path.join(REPLAY_DIR, args.stage)
    if args.command == "run":
        return run_stage(args.stage, args.input, out, args.workers, args.timeout)
    _, summary = score_stage(out, args.timeout)
    print(json.dumps(summary, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
