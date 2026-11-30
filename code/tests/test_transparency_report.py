"""Transparency report (TASK_transparency_report.md) -- offline tests on fixture rows.

The report must reflect exactly what the rows record: nothing invented, a missing field printed as "unknown", and the totals
over a whole results file equal to the dataset analyser's. No network, no model, no Docker.
"""

import json
import os
import re
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from evaluation import analyze_envbench as ae
from evaluation import transparency_report as tr

MISSING = "ModuleNotFoundError: No module named 'yaml' [EnvBench check: %d missing-import diagnostics, 2 modules]"
MAIN_RESULTS = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "evaluation", "results", "envbench_py_main.jsonl")


def act(tool="install_package", grounding="metadata_grounded", verification="verified", confidence="high", pkg="yaml==6.0", **extra):
    a = {"tool": tool, "grounding": grounding, "verification": verification, "confidence": confidence,
         "resolved_package": pkg if tool == "install_package" else "", "version_source": "era_capped" if tool == "install_package" else "",
         "refused": False, "refusal_reason": "", "refusal_detail": "", "lever": "", "lever_detail": "", "edit_preview": [], "era_resolution": {}}
    a.update(extra)
    return a


def row(repo, actions, fixed=True, as_is=False, final=None, initial=30, stop="fixed"):
    r = {"repository": repo, "notebook_path": "envbench_check.py", "discovered": True, "fixed": fixed, "error": "", "stop_reason": stop,
         "fix_actions": actions, "runtime_observed_error": "" if fixed else MISSING % (final or 5),
         "runtime_observed_reason": "", "initial_error": MISSING % initial, "llm_calls": 4, "repo_seconds": 50}
    if as_is:
        r["passed_without_agent_action"] = True
    return r


def world() -> dict:
    ideal = row("o/ideal", [act(pkg="a==1"), act(pkg="b==2")])
    mixed = row("o/mixed", [
        act(verification="unverified", confidence="medium", pkg="c==3"),
        act(tool="edit_code", grounding="llm_proposed", verification="unverified", confidence="low",
            edit_preview=[{"find": "import foo", "replace": "try:\n    import foo\nexcept ImportError:\n    pass"}]),
        act(grounding="llm_proposed", verification="verified", confidence="medium-high", pkg="d==4"),
        act(pkg="e==5"),
    ])
    failed = row("o/failed", [act(verification="unverified", confidence="medium", pkg="f==6"),
                              act(grounding="llm_proposed", verification="unverified", confidence="low", pkg="g==7")],
                 fixed=False, final=9, stop="no_progress")
    as_is = row("o/asis", [], as_is=True, initial=0)
    refusing = row("o/refusing", [act(verification="unverified", confidence="medium", pkg="h==8", refused=True,
                                      refusal_reason="repo_local_module", version_source="refused"),
                                  act(pkg="i==9")])
    return {r["repository"]: r for r in (ideal, mixed, failed, as_is, refusing)}


class OneProject(unittest.TestCase):
    def test_all_grounded_and_verified_says_nothing_to_check(self):
        text = tr.render_project(world()["o/ideal"], "envbench")
        self.assertIn("**Nothing to check.**", text)
        self.assertIn("2 registry-grounded", text)
        self.assertIn("2 verified", text)
        self.assertIn("passed - repaired by the tool", text)

    def test_mixed_project_shows_both_axes_and_tiers_the_check_list(self):
        s = tr.summarise(world()["o/mixed"], "envbench")
        self.assertEqual([v["idx"] for v in s["check"]], [2])        # the model's edit: low
        self.assertEqual([v["idx"] for v in s["aware"]], [1, 3])     # medium, medium-high
        self.assertEqual(s["lowest"]["idx"], 2)
        self.assertEqual(s["accepted"]["idx"], 4)                    # the last verified action
        text = tr.render_project(world()["o/mixed"], "envbench")
        self.assertIn("DEFINITELY CHECK (model-proposed, unverified)", text)
        self.assertIn("**Definitely check (1)**", text)
        self.assertIn("**Be aware (2)**", text)
        self.assertIn("'import foo'", text)                          # the recorded edit, shown as recorded
        self.assertIn("1 action(s) at confidence high are not listed", text)
        self.assertIn("2 verified, 2 unverified", text)

    def test_every_action_gets_its_own_number_even_when_two_actions_look_identical(self):
        twin = act(verification="unverified", confidence="medium", pkg="same==1")
        s = tr.summarise(row("o/twins", [dict(twin), dict(twin), act()]), "envbench")
        self.assertEqual([v["idx"] for v in s["aware"]], [1, 2])

    def test_a_missing_field_is_printed_as_unknown_and_never_filled_in(self):
        incomplete = act(confidence=None)             # grounding and verification recorded, confidence not
        del incomplete["resolved_package"]
        text = tr.render_project(row("o/gap", [incomplete]), "envbench")
        self.assertIn("**Confidence:** unknown", text)
        self.assertIn("confidence unknown", text)                      # it is flagged, not assumed medium or high
        self.assertIn("install_package (package not recorded: unknown)", text)
        self.assertNotIn("**Nothing to check.**", text)
        s = tr.summarise(row("o/gap", [incomplete]), "envbench")
        self.assertEqual(len(s["check"]), 1)
        self.assertEqual(s["n_confidence_unknown"], 1)

    def test_an_action_with_no_recorded_fields_at_all_is_all_unknown(self):
        v = tr.action_view({})
        for axis in ("tool", "grounding", "verification", "confidence"):
            self.assertEqual(v[axis], "unknown")
        self.assertEqual(v["tier"], tr.TIER_CHECK)

    def test_a_failed_project_is_reported_as_failed_and_nothing_is_verified(self):
        text = tr.render_project(world()["o/failed"], "envbench")
        self.assertIn("failed - missing imports remain", text)
        self.assertIn("did **not** finish", text)
        self.assertIn("Stop reason recorded: `no_progress`", text)
        self.assertIn("30 at the start, 9 at the end", text)
        self.assertIn("none - no action was verified", text)

    def test_a_project_that_passed_as_is_has_nothing_to_check(self):
        text = tr.render_project(world()["o/asis"], "envbench")
        self.assertIn("passed without any tool action", text)
        self.assertIn("Nothing to check: no tool action was taken.", text)

    def test_a_refused_action_is_shown_counted_but_not_flagged(self):
        s = tr.summarise(world()["o/refusing"], "envbench")
        self.assertEqual(s["n_actions"], 2)
        self.assertEqual(s["n_refused"], 1)
        self.assertEqual(s["grounding"]["metadata_grounded"], 2)       # counted, as the analysers count it
        self.assertEqual(s["check"] + s["aware"], [])
        self.assertEqual(s["lowest"]["idx"], 2)                         # the refused action changed nothing
        text = tr.render_project(world()["o/refusing"], "envbench")
        self.assertIn("**Refused - nothing was changed.**", text)
        self.assertIn("1 refused action(s) are not listed", text)

    def test_the_report_states_what_verified_means_from_the_code_and_avoids_the_word_calibrated_as_a_claim(self):
        text = tr.render_project(world()["o/ideal"], "envbench")
        self.assertIn("does not say that this particular action was the one needed", text)
        self.assertIn("structured, provenance-based confidence", text)
        self.assertIn("not a calibrated probability", text)
        for line in text.splitlines():
            if "calibrated" in line:
                self.assertTrue("not a calibrated" in line or "not calibrated" in line, line)

    def test_compact_mode_lists_every_action_as_a_row(self):
        text = tr.render_project(world()["o/mixed"], "envbench", compact=True)
        self.assertIn("| 2 | `edit_code` | llm_proposed | unverified | low | DEFINITELY CHECK |", text)
        self.assertNotIn("#### Action", text)


class WholeFile(unittest.TestCase):
    def test_repaired_scope_is_fixed_by_tool_only(self):
        names = sorted(s["project"] for s in tr.repaired_summaries(world(), "envbench"))
        self.assertEqual(names, ["o/ideal", "o/mixed", "o/refusing"])

    def test_totals_equal_the_envbench_analyser(self):
        rec = tr.reconcile(world(), "envbench")
        self.assertTrue(rec["checked"])
        self.assertTrue(rec["equal"], rec["differences"])
        self.assertEqual(rec["mine"]["action_groundings"], {"metadata_grounded": 6, "llm_proposed": 2})
        self.assertEqual(rec["mine"]["code_edits"], 1)

    def test_a_disagreement_with_the_analyser_is_reported_not_hidden(self):
        real = ae.analyse(list(world().values()))
        real["fixed_by_tool"] = dict(real["fixed_by_tool"], action_groundings={"metadata_grounded": 1})
        with mock.patch.object(ae, "analyse", return_value=real):
            rec = tr.reconcile(world(), "envbench")
        self.assertFalse(rec["equal"])
        self.assertIn("action_groundings", rec["differences"])

    @unittest.skipUnless(os.path.isfile(MAIN_RESULTS), "the EnvBench main results are not on this machine (they are gitignored)")
    def test_the_real_envbench_run_reproduces_the_headline_provenance_numbers(self):
        rows = tr.load_merged([MAIN_RESULTS])
        rec = tr.reconcile(rows, "envbench")
        self.assertTrue(rec["equal"], rec["differences"])
        self.assertEqual(rec["mine"]["n_repaired"], 96)
        self.assertEqual(rec["mine"]["action_groundings"], {"metadata_grounded": 633, "llm_proposed": 84})
        self.assertEqual(rec["mine"]["all_actions_metadata_grounded"], 69)

    def test_with_several_files_the_last_row_for_a_project_wins(self):
        with tempfile.TemporaryDirectory() as d:
            first, second = os.path.join(d, "a.jsonl"), os.path.join(d, "b.jsonl")
            with open(first, "w") as f:
                f.write(json.dumps(row("o/x", [act(pkg="old==1")])) + "\n")
            with open(second, "w") as f:
                f.write(json.dumps(row("o/x", [act(pkg="new==2")])) + "\n")
            rows = tr.load_merged([first, second])
        self.assertEqual(rows["o/x"]["fix_actions"][0]["resolved_package"], "new==2")

    def test_dataset_detection(self):
        self.assertEqual(tr.detect_dataset(world().values()), "envbench")
        gist = {"repository": "u/abc", "clone_url": "https://gist.github.com/u/abc.git", "notebook_path": "x.py"}
        self.assertEqual(tr.detect_dataset([gist]), "hg2k")
        self.assertEqual(tr.detect_dataset([{"repository": "o/r", "notebook_path": "n.ipynb"}]), "notebooks")

    def test_write_reports_writes_files_index_and_html(self):
        with tempfile.TemporaryDirectory() as d:
            info = tr.write_reports(world(), "envbench", d, scope="attempted", html_too=True)
            names = sorted(os.listdir(d))
            with open(os.path.join(d, "index.md"), encoding="utf-8") as f:
                index = f.read()
            with open(os.path.join(d, "o__mixed.html"), encoding="utf-8") as f:
                page = f.read()
        self.assertEqual(info["written"], 5)                      # the four attempted projects plus the as-is one
        self.assertIn("index.md", names)
        self.assertIn("o__mixed.md", names)
        self.assertIn("Reconciliation with the dataset analyser: equal", index)
        self.assertIn("Not testable on this data", index)
        self.assertNotIn("<script", page)
        self.assertIn("<table>", page)

    def test_one_project_by_id_and_an_unknown_id(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(tr.write_reports(world(), "envbench", d, scope="attempted", project="o/failed")["written"], 1)
            with self.assertRaises(KeyError):
                tr.write_reports(world(), "envbench", d, project="no/such")


class ReadsOnly(unittest.TestCase):
    def test_the_module_imports_nothing_that_could_run_a_repair_call_a_model_or_use_the_network(self):
        path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "evaluation", "transparency_report.py")
        with open(path, encoding="utf-8") as f:
            source = f.read()
        imports = set(re.findall(r"^\s*(?:from|import)\s+([\w.]+)", source, flags=re.M))
        banned = {"repair_tool", "requests", "urllib", "http", "socket", "subprocess", "openai", "docker"}
        self.assertEqual({i for i in imports if i.split(".")[0] in banned}, set())


if __name__ == "__main__":
    unittest.main()
