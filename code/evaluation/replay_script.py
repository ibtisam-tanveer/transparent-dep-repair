"""Turn the tool's recorded repairs into EnvBench-style setup scripts (TASK_envbench_replay_validation.md).

An APPROXIMATE RECONSTRUCTION, not an exact replay. The saved result rows record the interpreter the tool ended on, the
declared-dependency files the harness installed from, and the agent's actions in order -- but not the versions the
declared installs resolved to, not their indirect dependencies, not whether each single install succeeded, and not the
exact conda versions. So the generated script:

- builds the interpreter the same way the tool's image did (a conda environment holding just `python=X.Y` and pip);
- installs the declared dependency files the way the harness did (`pip install -r <file>` / `pip install <dir>`),
  every pip install limited to what PyPI had published by the end of the run week (`--uploaded-prior-to`), because
  those installs were never pinned;
- replays the agent's installs in order, with the exact pins it recorded (the same date limit applies to their
  indirect dependencies);
- lets a single failing command log `[replay] FAILED ...` and carry on, because the original run carried on, and
  EnvBench's wrapper stops the whole script at the first error (`set -e`).

Nothing is invented: a step whose record is missing (blank package name, an environment.yml, a code edit's file) is
listed under `flags` in the manifest and in a comment in the script, never guessed.

Offline: reads the saved results, writes files. No model, no network, no Docker.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shlex
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
RESULTS = os.path.join(HERE, "results")
SAMPLE_CSV = os.path.join(HERE, "samples", "envbench_py_all.csv")
RUN_FILES = ("envbench_py_main", "envbench_py_retry")  # later files replace earlier rows of the same repository

# End of the run week (18-24 November 2026). Every unpinned install is limited to what existed by then.
CUTOFF = "2026-11-24T23:59:59Z"
ENV_DIR = "${REPLAY_ENV:-/tmp/replay_env}"  # outside /data/project so that pyright does not scan it
PROJECT = "/data/project"

FLAG_CODE_EDIT = "code_edit"
FLAG_POSTBUILD = "postbuild"
FLAG_OLD_PYTHON = "python_older_than_their_image"
FLAG_LOWERED = "python_lowered_during_run"
FLAG_CONDA = "conda_packages"
FLAG_BLANK = "install_record_blank"
FLAG_LOOSE = "install_not_exactly_pinned"
FLAG_ENVYML = "environment_yml"
FLAG_SETUP_FAILED = "declared_install_recorded_as_failed"
FLAG_NO_PIP_SPEC = "action_without_a_pin"
FLAG_NO_DECLARED = "no_declared_dependency_file"
FLAG_NOT_DATE_LIMITED = "installs_not_date_limited"


def read_rows(results_dir: str = RESULTS, files=RUN_FILES) -> dict[str, dict]:
    """The last recorded row per repository (the retry replaces the main run's row)."""
    latest: dict[str, dict] = {}
    for tag in files:
        path = os.path.join(results_dir, tag + ".jsonl")
        if not os.path.exists(path):
            continue
        with open(path, encoding="utf-8") as f:
            for line in f:
                if line.strip():
                    row = json.loads(line)
                    latest[row["repository"]] = row
    return latest


def read_revisions(csv_path: str = SAMPLE_CSV) -> dict[str, str]:
    import csv

    with open(csv_path, encoding="utf-8", newline="") as f:
        return {r["repository"]: r["revision"] for r in csv.DictReader(f)}


def passed(rows: dict[str, dict]) -> dict[str, dict]:
    return {name: row for name, row in rows.items() if row.get("fixed")}


# ------------------------------------------------------------------ steps

_DOWNGRADE = re.compile(r"^\s*([A-Za-z0-9_.\-]+)\s+\S+\s+->\s+(\S+?)\s*;")
_CONDA_SPECS = re.compile(r"specs=\[([^\]]*)\]")
_EXACT = re.compile(r"^[A-Za-z0-9_.\-\[\],]+==[^\s,;<>!~=]+$")


def final_python(row: dict) -> str:
    """The interpreter minor the tool ended on: the one after a lower_python, else the one it started on."""
    return str(row.get("python_version_final") or row.get("python_version_actual") or row.get("python_version_requested") or "3.12")


def declared_files(row: dict) -> list[str]:
    return [f for f in (row.get("dependency_file_used") or "").split(", ") if f]


def steps_for(row: dict) -> tuple[list[dict], list[str]]:
    """Ordered steps and the flags that make this repository's reconstruction weaker than a plain replay."""
    steps: list[dict] = []
    flags: list[str] = []

    def flag(name: str) -> None:
        if name not in flags:
            flags.append(name)

    minor = final_python(row)
    steps.append({"kind": "interpreter", "python": minor})
    if tuple(int(p) for p in minor.split(".")[:2]) < (3, 8):
        flag(FLAG_OLD_PYTHON)
        flag(FLAG_NOT_DATE_LIMITED)  # pip for Python < 3.9 is too old to have --uploaded-prior-to
    if row.get("python_version_final"):
        flag(FLAG_LOWERED)
    if row.get("postbuild_ran"):
        flag(FLAG_POSTBUILD)
    if not row.get("env_setup_ok"):
        flag(FLAG_SETUP_FAILED)

    used = declared_files(row)
    if not used:
        flag(FLAG_NO_DECLARED)
    for name in used:
        base = os.path.basename(name)
        if base == "requirements.txt":
            steps.append({"kind": "declared", "form": "requirements", "path": name})
        elif base in ("pyproject.toml", "setup.py"):
            steps.append({"kind": "declared", "form": "project", "path": name, "dir": os.path.dirname(name) or "."})
        elif base == "environment.yml":
            flag(FLAG_ENVYML)
            steps.append({"kind": "unreproducible", "why": f"{name}: its pip entries are read from the repository file by the harness; "
                                                          "this record does not hold them, so they are not replayed"})
        else:
            steps.append({"kind": "unreproducible", "why": f"{name}: not an installable format the harness replayed"})

    if row.get("postbuild_ran"):
        steps.append({"kind": "postbuild", "ok_in_original": bool(row.get("postbuild_ok"))})

    for action in row.get("fix_actions") or []:
        tool = action.get("tool")
        if action.get("refused"):
            continue
        spec = (action.get("resolved_package") or "").strip()
        detail = action.get("lever_detail") or ""
        if tool == "install_package":
            if not spec:
                flag(FLAG_BLANK)
                steps.append({"kind": "unreproducible", "why": "an install_package action whose package name was not recorded"})
                continue
            if not _EXACT.match(spec):
                flag(FLAG_LOOSE)
            if action.get("lever") in ("conda_fallback", "system_deps"):
                flag(FLAG_CONDA)
                found = _CONDA_SPECS.search(detail)
                specs = [s.strip().strip("'\"") for s in found.group(1).split(",") if s.strip()] if found else []
                steps.append({"kind": "conda_or_pip", "spec": spec, "conda_specs": specs, "lever": action.get("lever"),
                              "conda_ok_in_original": "ok=True" in detail})
            else:
                steps.append({"kind": "pip", "spec": spec})
        elif tool == "downgrade_search":
            found = _DOWNGRADE.match(detail)
            if found:
                steps.append({"kind": "pip", "spec": f"{found.group(1)}=={found.group(2)}", "from": "downgrade_search"})
            else:
                flag(FLAG_NO_PIP_SPEC)
                steps.append({"kind": "unreproducible", "why": "downgrade_search without a readable result"})
        elif tool == "edit_code":
            flag(FLAG_CODE_EDIT)
            steps.append({"kind": "edit", "edits": [{"find": e.get("find", ""), "replace": e.get("replace", "")}
                                                    for e in action.get("edit_preview") or []]})
        elif tool == "lower_python":
            continue  # already reflected: the whole script runs on the interpreter the tool ended on
        else:
            flag(FLAG_NO_PIP_SPEC)
            steps.append({"kind": "unreproducible", "why": f"action {tool!r} has no setup equivalent"})
    return steps, flags


# ------------------------------------------------------------------ script text

HEADER = """\
# APPROXIMATE RECONSTRUCTION of what the tool did to {repository} (revision {revision}).
# Generated from the saved result row; see code/evaluation/replay_script.py for what is and is not reproduced.
# Every pip install is limited to releases published by {cutoff} (the end of the run week; only where the
# interpreter's pip supports --uploaded-prior-to, otherwise the script says so and installs unlimited), because the
# tool's own declared-dependency installs were not pinned. A single failing command is logged and skipped,
# as in the original run; EnvBench's wrapper would otherwise stop the whole script at the first error.
# Flags: {flags}
"""

PRELUDE = """\
export DEBIAN_FRONTEND=noninteractive PIP_DISABLE_PIP_VERSION_CHECK=1 PIP_NO_INPUT=1
REPLAY_CUTOFF="${{REPLAY_CUTOFF:-{cutoff}}}"
REPLAY_ENV="{env}"
replay_step() {{ echo "[replay] $*"; }}
replay_failed() {{ echo "[replay] FAILED: $*"; }}
CONDA="$(command -v conda || command -v micromamba || true)"
"""

INTERPRETER = """\
replay_step "interpreter: conda environment with python={minor} and pip"
if [ -z "$CONDA" ] || ! "$CONDA" create -y -p "$REPLAY_ENV" -c conda-forge --override-channels python={minor} pip; then
  replay_failed "could not create python={minor}"
fi
export PATH="$REPLAY_ENV/bin:$PATH"; hash -r
python -m pip install --upgrade pip || replay_failed "pip upgrade"
python --version
if python -m pip install --help 2>/dev/null | grep -q -- --uploaded-prior-to; then
  CAP=(--uploaded-prior-to "$REPLAY_CUTOFF")
else
  CAP=()
  replay_step "WARNING: this pip cannot limit installs by date (--uploaded-prior-to); the installs below are NOT date-limited"
fi
"""

PIP = 'replay_step "pip {spec}"\npython -m pip install "${{CAP[@]}}" {quoted} || replay_failed "pip {spec}"\n'
DECLARED_REQ = ('replay_step "declared: pip install -r {path}"\n'
                'python -m pip install "${{CAP[@]}}" -r {quoted} || replay_failed "declared {path}"\n')
DECLARED_DIR = ('replay_step "declared: pip install ./{dir}"\n'
                'python -m pip install "${{CAP[@]}}" {quoted} || replay_failed "declared {path}"\n')
CONDA_STEP = ('replay_step "conda fallback for {spec}: {specs}"\n'
              'if [ -n "$CONDA" ] && "$CONDA" install -y -p "$REPLAY_ENV" -c conda-forge --override-channels {qspecs}; then :; '
              'else replay_failed "conda {specs} ({lever}; it {original} in the original run)"; '
              'python -m pip install "${{CAP[@]}}" {quoted} || replay_failed "pip {spec}"; fi\n')
POSTBUILD = ('replay_step "repository postBuild script (it {ok} in the original run)"\n'
             'for f in binder/postBuild .binder/postBuild postBuild; do\n'
             '  if [ -f "{project}/$f" ]; then (cd "{project}" && bash "$f") || replay_failed "postBuild $f"; break; fi\n'
             'done\n')
EDIT = ("replay_step \"CODE EDIT recorded by the tool (EnvBench's own approaches do not edit code)\"\n"
        "python - <<'REPLAY_EDIT_PY' || replay_failed \"code edit\"\n"
        "import json, pathlib\n"
        "edits = json.loads({edits_json})\n"
        "root = pathlib.Path({project!r})\n"
        "hits = 0\n"
        "for path in root.rglob('*.py'):\n"
        "    try:\n"
        "        text = path.read_text(encoding='utf-8')\n"
        "    except (OSError, UnicodeDecodeError):\n"
        "        continue\n"
        "    new = text\n"
        "    for e in edits:\n"
        "        if e['find'] and e['find'] in new:\n"
        "            new = new.replace(e['find'], e['replace'])\n"
        "    if new != text:\n"
        "        path.write_text(new, encoding='utf-8'); hits += 1; print('[replay] edited', path)\n"
        "print('[replay] code edit applied to', hits, 'file(s)')\n"
        "REPLAY_EDIT_PY\n")


SIDE_MEASURE = r"""
# Side measurement, NOT part of EnvBench's scoring: the same environment checked with pyright 1.1.414 (the version used
# for the in-place result), in a separate virtual environment so that the environment under test is not touched.
# Skipped when the script has already used 300 s, so that it cannot push a repository over the time limit.
if [ "$SECONDS" -lt 300 ]; then
  replay_step "side measurement with pyright 1.1.414 (their own pyright run follows)"
  (
    python -m venv /tmp/replay_pyright414 \
      && /tmp/replay_pyright414/bin/python -m pip install --quiet pyright==1.1.414 \
      && /tmp/replay_pyright414/bin/python -m pyright /data/project --level error --outputjson --pythonpath "$(command -v python)" > /tmp/replay_pyright414.json 2>/dev/null
    python - <<'REPLAY_PYRIGHT_PY'
import json
try:
    data = json.load(open("/tmp/replay_pyright414.json"))
    print("[replay] PYRIGHT_1_1_414 missing_imports=%d" % sum(d.get("rule") == "reportMissingImports" for d in data.get("generalDiagnostics", [])))
except Exception as exc:
    print("[replay] PYRIGHT_1_1_414 unavailable (%s)" % type(exc).__name__)
REPLAY_PYRIGHT_PY
  ) || echo "[replay] PYRIGHT_1_1_414 unavailable"
else
  echo "[replay] PYRIGHT_1_1_414 skipped (the script had used $SECONDS s)"
fi
"""


def render_script(repository: str, revision: str, row: dict, cutoff: str = CUTOFF, with_edits: bool = True,
                  side_measure: bool = True) -> tuple[str, list[str]]:
    steps, flags = steps_for(row)
    out = [HEADER.format(repository=repository, revision=revision, cutoff=cutoff, flags=", ".join(flags) or "none"),
           PRELUDE.format(cutoff=cutoff, env=ENV_DIR)]
    for step in steps:
        kind = step["kind"]
        if kind == "interpreter":
            out.append(INTERPRETER.format(minor=step["python"]))
        elif kind == "declared":
            target = os.path.normpath(f"{PROJECT}/{step['path'] if step['form'] == 'requirements' else step['dir']}")
            template = DECLARED_REQ if step["form"] == "requirements" else DECLARED_DIR
            out.append(f"cd {PROJECT}\n" + template.format(path=step["path"], dir=step.get("dir", ""), quoted=shlex.quote(target)))
        elif kind == "postbuild":
            out.append(POSTBUILD.format(ok="succeeded" if step["ok_in_original"] else "failed", project=PROJECT))
        elif kind == "pip":
            out.append(PIP.format(spec=step["spec"].replace('"', "'"), quoted=shlex.quote(step["spec"])))
        elif kind == "conda_or_pip":
            specs = step["conda_specs"] or []
            out.append(CONDA_STEP.format(
                spec=step["spec"].replace('"', "'"), specs=" ".join(specs) or "(none recorded)", lever=step["lever"],
                original="succeeded" if step["conda_ok_in_original"] else "failed",
                qspecs=" ".join(shlex.quote(s) for s in specs) or "''", quoted=shlex.quote(step["spec"])))
        elif kind == "edit":
            if with_edits:
                out.append(EDIT.format(edits_json=repr(json.dumps(step["edits"])), project=PROJECT))
            else:
                out.append("# CODE EDIT recorded by the tool was left out of this variant on purpose\n")
        elif kind == "unreproducible":
            out.append("# NOT REPRODUCED: " + step["why"].replace("\n", " ") + "\n")
    out.append(f"cd {PROJECT}\n")
    if side_measure:
        out.append(SIDE_MEASURE)
    return "\n".join(out), flags


def build_all(results_dir: str = RESULTS, csv_path: str = SAMPLE_CSV, cutoff: str = CUTOFF) -> tuple[list[dict], list[dict]]:
    """(input lines for EnvBench's harness, manifest). One line per passing repository, plus -- for the code-edit
    repository only -- a second line with the edit left out, tagged in the manifest."""
    rows = passed(read_rows(results_dir))
    revisions = read_revisions(csv_path)
    inputs, manifest = [], []
    for name in sorted(rows):
        row, revision = rows[name], revisions[name]
        script, flags = render_script(name, revision, row, cutoff)
        steps = steps_for(row)[0]
        manifest.append({
            "repository": name, "revision": revision, "variant": "as_recorded", "flags": flags,
            "passed_as_is": bool(row.get("passed_without_agent_action")),
            "python": final_python(row), "declared_files": declared_files(row),
            "pip_steps": sum(s["kind"] == "pip" for s in steps), "conda_steps": sum(s["kind"] == "conda_or_pip" for s in steps),
            "not_reproduced": [s["why"] for s in steps if s["kind"] == "unreproducible"],
        })
        inputs.append({"repository": name, "revision": revision, "script": script})
        if FLAG_CODE_EDIT in flags:
            bare, _ = render_script(name, revision, row, cutoff, with_edits=False)
            inputs.append({"repository": name, "revision": revision, "script": bare, "variant": "without_code_edit"})
            manifest.append(dict(manifest[-1], variant="without_code_edit"))
    return inputs, manifest


def control_inputs(repositories: list[str], results_dir: str = RESULTS, csv_path: str = SAMPLE_CSV, cutoff: str = CUTOFF) -> list[dict]:
    """NEGATIVE CONTROL: the same scripts with every install removed -- only the interpreter is created. Run through the
    same harness they must NOT pass (the repositories were in EnvBench's baseline-failure list); if they did, the scoring
    would be vacuous."""
    rows, revisions = passed(read_rows(results_dir)), read_revisions(csv_path)
    lines = []
    for name in repositories:
        bare = dict(rows[name], fix_actions=[], dependency_file_used="", postbuild_ran=False)
        script, _ = render_script(name, revisions[name], bare, cutoff, side_measure=False)
        lines.append({"repository": name, "revision": revisions[name], "script": script})
    return lines


def write_all(out_dir: str, results_dir: str = RESULTS, csv_path: str = SAMPLE_CSV, cutoff: str = CUTOFF) -> dict:
    inputs, manifest = build_all(results_dir, csv_path, cutoff)
    os.makedirs(out_dir, exist_ok=True)
    scripts_dir = os.path.join(out_dir, "scripts")
    os.makedirs(scripts_dir, exist_ok=True)
    with open(os.path.join(out_dir, "replay_input.jsonl"), "w", encoding="utf-8") as f:
        for line in inputs:
            if line.get("variant") != "without_code_edit":  # EnvBench's harness takes one line per repository
                f.write(json.dumps({k: line[k] for k in ("repository", "revision", "script")}) + "\n")
    with open(os.path.join(out_dir, "replay_input_without_code_edit.jsonl"), "w", encoding="utf-8") as f:
        for line in inputs:
            if line.get("variant") == "without_code_edit":
                f.write(json.dumps({k: line[k] for k in ("repository", "revision", "script")}) + "\n")
    for line in inputs:
        suffix = ".no_edit" if line.get("variant") else ""
        with open(os.path.join(scripts_dir, line["repository"].replace("/", "__") + suffix + ".sh"), "w", encoding="utf-8") as f:
            f.write(line["script"])
    with open(os.path.join(out_dir, "replay_manifest.json"), "w", encoding="utf-8") as f:
        json.dump({"cutoff": cutoff, "note": "approximate reconstruction; see evaluation/replay_script.py", "repositories": manifest}, f, indent=2)
    return {"scripts": len(inputs), "repositories": len({m["repository"] for m in manifest})}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out", default=os.path.join(RESULTS, "envbench_replay"))
    parser.add_argument("--cutoff", default=CUTOFF)
    args = parser.parse_args(argv)
    summary = write_all(args.out, cutoff=args.cutoff)
    print(f"{summary['scripts']} scripts for {summary['repositories']} passing repositories -> {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
