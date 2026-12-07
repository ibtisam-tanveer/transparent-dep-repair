"""EnvBench replay: the generator that turns recorded repairs into setup scripts (evaluation/replay_script.py).

Offline: synthetic result rows in temporary folders; nothing is downloaded, built or run. The last class checks the
real saved EnvBench rows and is skipped where the (gitignored) raw results are absent.
"""

import csv
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from evaluation import replay_script as rs


def action(tool="install_package", spec="", lever="", detail="", refused=False, edits=None):
    return {"tool": tool, "resolved_package": spec, "lever": lever, "lever_detail": detail, "refused": refused,
            "edit_preview": edits or []}


def row(repo, actions=(), fixed=True, as_is=False, python="3.12", final=None, files="requirements.txt",
        setup_ok=True, postbuild=False, postbuild_ok=False):
    return {"repository": repo, "fixed": fixed, "passed_without_agent_action": as_is, "fix_actions": list(actions),
            "python_version_actual": python, "python_version_requested": python, "python_version_final": final,
            "dependency_file_used": files, "env_setup_ok": setup_ok, "postbuild_ran": postbuild, "postbuild_ok": postbuild_ok}


def bash_ok(text):
    if not shutil.which("bash"):
        return True
    return subprocess.run(["bash", "-n"], input=text, text=True, capture_output=True).returncode == 0


class Steps(unittest.TestCase):
    def kinds(self, r):
        steps, flags = rs.steps_for(r)
        return [s["kind"] for s in steps], flags, steps

    def test_order_is_interpreter_then_declared_files_then_the_agents_actions(self):
        r = row("a/b", [action(spec="numpy==1.26.4"), action(spec="pandas==2.2.2")], files="requirements.txt, pyproject.toml")
        kinds, flags, steps = self.kinds(r)
        self.assertEqual(kinds, ["interpreter", "declared", "declared", "pip", "pip"])
        self.assertEqual([s.get("spec") for s in steps if s["kind"] == "pip"], ["numpy==1.26.4", "pandas==2.2.2"])
        self.assertEqual(flags, [])

    def test_refused_installs_are_not_replayed(self):
        kinds, _, steps = self.kinds(row("a/b", [action(spec="evil==1", refused=True), action(spec="ok==1")]))
        self.assertEqual([s["spec"] for s in steps if s["kind"] == "pip"], ["ok==1"])

    def test_the_interpreter_is_the_one_the_tool_ended_on(self):
        _, flags, steps = self.kinds(row("a/b", [action("lower_python")], python="3.12", final="3.11"))
        self.assertEqual(steps[0], {"kind": "interpreter", "python": "3.11"})
        self.assertIn(rs.FLAG_LOWERED, flags)
        self.assertNotIn("lower_python", [s["kind"] for s in steps])

    def test_a_blank_package_name_is_flagged_and_never_guessed(self):
        kinds, flags, steps = self.kinds(row("a/b", [action(spec="")]))
        self.assertIn("unreproducible", kinds)
        self.assertIn(rs.FLAG_BLANK, flags)
        self.assertNotIn("pip", kinds)

    def test_loose_pins_are_flagged_but_kept_as_recorded(self):
        _, flags, steps = self.kinds(row("a/b", [action(spec="numpy<2.0.0"), action(spec="weaviate")]))
        self.assertIn(rs.FLAG_LOOSE, flags)
        self.assertEqual([s["spec"] for s in steps if s["kind"] == "pip"], ["numpy<2.0.0", "weaviate"])

    def test_a_downgrade_search_becomes_the_pin_it_ended_on(self):
        detail = "astroid 3.2.2 -> 2.15.8; stopped_because=passes; tried [3.1.0:same_error, 2.15.8:passes]"
        _, _, steps = self.kinds(row("a/b", [action("downgrade_search", detail=detail)]))
        self.assertEqual([s["spec"] for s in steps if s["kind"] == "pip"], ["astroid==2.15.8"])

    def test_conda_installs_keep_their_specs_and_whether_conda_worked(self):
        detail = "pip build failed -> conda: specs=['gdal', 'rasterio'] ok=True "
        _, flags, steps = self.kinds(row("a/b", [action(spec="rasterio==1.4a3", lever="system_deps", detail=detail)]))
        conda = [s for s in steps if s["kind"] == "conda_or_pip"][0]
        self.assertEqual((conda["conda_specs"], conda["conda_ok_in_original"]), (["gdal", "rasterio"], True))
        self.assertIn(rs.FLAG_CONDA, flags)

    def test_a_code_edit_is_flagged_and_carries_its_text(self):
        edits = [{"find": "import x", "replace": "try:\n    import x\nexcept ImportError:\n    pass"}]
        _, flags, steps = self.kinds(row("a/b", [action("edit_code", edits=edits)]))
        self.assertIn(rs.FLAG_CODE_EDIT, flags)
        self.assertEqual([s for s in steps if s["kind"] == "edit"][0]["edits"], edits)

    def test_postbuild_and_failed_declared_setup_are_flagged(self):
        _, flags, _ = self.kinds(row("a/b", postbuild=True, postbuild_ok=True, setup_ok=False))
        self.assertIn(rs.FLAG_POSTBUILD, flags)
        self.assertIn(rs.FLAG_SETUP_FAILED, flags)

    def test_environment_yml_is_flagged_not_invented(self):
        kinds, flags, _ = self.kinds(row("a/b", files="environment.yml"))
        self.assertIn("unreproducible", kinds)
        self.assertIn(rs.FLAG_ENVYML, flags)

    def test_python_older_than_their_image_is_flagged_and_not_date_limited(self):
        _, flags, _ = self.kinds(row("a/b", python="3.7"))
        self.assertIn(rs.FLAG_OLD_PYTHON, flags)
        self.assertIn(rs.FLAG_NOT_DATE_LIMITED, flags)


class Script(unittest.TestCase):
    def render(self, r, **kw):
        return rs.render_script("a/b", "f" * 40, r, **kw)

    def test_the_script_is_valid_bash_and_in_the_expected_order(self):
        r = row("a/b", [action(spec="numpy<2.0.0"), action(spec="pandas==2.2.2")], files="requirements.txt, setup.py")
        script, _ = self.render(r)
        self.assertTrue(bash_ok(script))
        positions = [script.index(t) for t in ("conda-forge --override-channels python=3.12", "-r /data/project/requirements.txt",
                                                "numpy<2.0.0", "pandas==2.2.2")]
        self.assertEqual(positions, sorted(positions))

    def test_unpinned_installs_are_date_limited_to_the_run_week(self):
        script, _ = self.render(row("a/b", [action(spec="x==1")]))
        self.assertIn('REPLAY_CUTOFF="${REPLAY_CUTOFF:-2026-11-24T23:59:59Z}"', script)
        self.assertIn('--uploaded-prior-to "$REPLAY_CUTOFF"', script)
        self.assertIn('python -m pip install "${CAP[@]}" x==1', script)

    def test_one_failing_command_does_not_stop_the_script(self):
        script, _ = self.render(row("a/b", [action(spec="x==1")]))
        self.assertIn('|| replay_failed "pip x==1"', script)
        self.assertNotIn("set -e", script)

    def test_package_names_are_shell_quoted(self):
        script, _ = self.render(row("a/b", [action(spec="numpy<2.0.0"), action(spec="ray[default]")]))
        self.assertIn("'numpy<2.0.0'", script)
        self.assertIn("'ray[default]'", script)
        self.assertTrue(bash_ok(script))

    def test_the_environment_lives_outside_the_project(self):
        script, _ = self.render(row("a/b"))
        self.assertIn('REPLAY_ENV="${REPLAY_ENV:-/tmp/replay_env}"', script)
        self.assertNotIn("/data/project/.venv", script)

    def test_a_code_edit_can_be_left_out_for_the_variant_without_it(self):
        edits = [{"find": "import x", "replace": "pass"}]
        r = row("a/b", [action("edit_code", edits=edits)])
        with_edit, _ = self.render(r)
        without, _ = self.render(r, with_edits=False)
        self.assertIn("REPLAY_EDIT_PY", with_edit)
        self.assertTrue(bash_ok(with_edit))
        self.assertNotIn("REPLAY_EDIT_PY", without)
        self.assertIn("left out of this variant", without)

    def test_the_header_says_it_is_an_approximation_and_lists_the_flags(self):
        script, flags = self.render(row("a/b", postbuild=True))
        self.assertIn("APPROXIMATE RECONSTRUCTION", script)
        self.assertIn("Flags: " + ", ".join(flags), script)

    def test_postbuild_is_run_from_the_project_when_the_original_ran_it(self):
        script, _ = self.render(row("a/b", postbuild=True, postbuild_ok=False))
        self.assertIn("binder/postBuild", script)
        self.assertIn("failed in the original run", script)
        self.assertTrue(bash_ok(script))

    def test_a_side_measurement_with_the_older_pyright_is_added_without_touching_the_environment(self):
        script, _ = self.render(row("a/b"))
        self.assertIn("PYRIGHT_1_1_414", script)
        self.assertIn("pyright==1.1.414", script)
        self.assertIn("/tmp/replay_pyright414", script)  # a separate environment
        self.assertIn('[ "$SECONDS" -lt 300 ]', script)  # never pushes a repository over the time limit
        self.assertTrue(bash_ok(script))
        plain, _ = self.render(row("a/b"), side_measure=False)
        self.assertNotIn("PYRIGHT_1_1_414", plain)

    def test_the_same_row_always_gives_the_same_script(self):
        r = row("a/b", [action(spec="x==1")])
        self.assertEqual(self.render(r), self.render(r))

    def test_no_secret_or_host_name_is_written_into_a_script(self):
        script, _ = self.render(row("a/b", [action(spec="x==1")]))
        for text in ("KISTE", "OPENAI", "API_KEY", "kiste.", "Bearer"):
            self.assertNotIn(text, script)


class Build(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.results = os.path.join(self.tmp, "results")
        os.makedirs(self.results)
        self.csv = os.path.join(self.tmp, "sample.csv")
        with open(self.csv, "w", encoding="utf-8", newline="") as f:
            w = csv.writer(f)
            w.writerow(["repository", "revision"])
            for name in ("o/pass", "o/failed", "o/asis", "o/edit", "o/retried"):
                w.writerow([name, name[-1] * 40])

    def save(self, tag, rows):
        with open(os.path.join(self.results, tag + ".jsonl"), "w", encoding="utf-8") as f:
            for r in rows:
                f.write(json.dumps(r) + "\n")

    def test_only_passing_repositories_get_a_script_and_the_retry_replaces_the_main_row(self):
        self.save("envbench_py_main", [row("o/pass", [action(spec="a==1")]), row("o/failed", fixed=False),
                                       row("o/asis", as_is=True), row("o/retried", fixed=False)])
        self.save("envbench_py_retry", [row("o/retried", [action(spec="b==2")])])
        inputs, manifest = rs.build_all(self.results, self.csv)
        self.assertEqual(sorted(i["repository"] for i in inputs), ["o/asis", "o/pass", "o/retried"])
        self.assertTrue(all(len(i["revision"]) == 40 for i in inputs))
        self.assertTrue(next(m for m in manifest if m["repository"] == "o/asis")["passed_as_is"])
        self.assertIn("b==2", next(i["script"] for i in inputs if i["repository"] == "o/retried"))

    def test_the_code_edit_repository_gets_a_second_script_without_the_edit(self):
        edits = [{"find": "import x", "replace": "pass"}]
        self.save("envbench_py_main", [row("o/edit", [action("edit_code", edits=edits)])])
        inputs, manifest = rs.build_all(self.results, self.csv)
        self.assertEqual([i.get("variant") for i in inputs], [None, "without_code_edit"])
        self.assertEqual([m["variant"] for m in manifest], ["as_recorded", "without_code_edit"])

    def test_files_are_written_for_their_harness(self):
        self.save("envbench_py_main", [row("o/pass", [action(spec="a==1")])])
        out = os.path.join(self.tmp, "out")
        summary = rs.write_all(out, self.results, self.csv)
        self.assertEqual(summary, {"scripts": 1, "repositories": 1})
        with open(os.path.join(out, "replay_input.jsonl"), encoding="utf-8") as f:
            lines = [json.loads(line) for line in f]
        self.assertEqual(set(lines[0]), {"repository", "revision", "script"})
        self.assertTrue(os.path.exists(os.path.join(out, "scripts", "o__pass.sh")))
        with open(os.path.join(out, "replay_manifest.json"), encoding="utf-8") as f:
            self.assertIn("approximate", json.load(f)["note"])


class Control(Build):
    def test_the_negative_control_installs_nothing_but_keeps_the_interpreter(self):
        self.save("envbench_py_main", [row("o/pass", [action(spec="a==1")], files="requirements.txt", python="3.11")])
        (line,) = rs.control_inputs(["o/pass"], self.results, self.csv)
        self.assertIn("python=3.11", line["script"])
        for forbidden in ("a==1", "requirements.txt", "PYRIGHT_1_1_414"):
            self.assertNotIn(forbidden, line["script"])
        self.assertTrue(bash_ok(line["script"]))


@unittest.skipUnless(os.path.exists(os.path.join(rs.RESULTS, "envbench_py_main.jsonl")), "raw results are local only")
class SavedRun(unittest.TestCase):
    def test_every_recorded_pass_gets_a_valid_script(self):
        inputs, manifest = rs.build_all()
        names = {i["repository"] for i in inputs}
        self.assertEqual(len(names), 104)  # the 104 passes of the headline (96 repaired + 8 passed as is)
        self.assertEqual(sum(m["passed_as_is"] for m in manifest), 8)
        self.assertEqual(sum(1 for m in manifest if rs.FLAG_CODE_EDIT in m["flags"] and m["variant"] == "as_recorded"), 1)
        for line in inputs:
            self.assertTrue(bash_ok(line["script"]), line["repository"])


if __name__ == "__main__":
    unittest.main()
