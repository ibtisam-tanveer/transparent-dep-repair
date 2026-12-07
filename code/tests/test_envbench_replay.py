"""EnvBench replay: scoring and the watchdog rule (evaluation/envbench_replay.py) -- offline, no Docker, no network."""

import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from evaluation import envbench_replay as er


def result(code=0, issues=0, seconds=100.0, logs="", repo="o/r", with_pyright=True, diagnostics=(), version="1.1.999"):
    r = {"exit_code": code, "execution_time": seconds, "repo_name": repo, "container_logs": logs}
    if with_pyright:
        r["issues_count"] = issues
        r["pyright"] = {"version": version, "generalDiagnostics": [
            {"rule": "reportMissingImports", "message": f'Import "{m}" could not be resolved'} for m in diagnostics]}
    return r


class Classify(unittest.TestCase):
    def test_exit_zero_and_no_missing_imports_is_a_pass(self):
        self.assertEqual(er.classify(result())["category"], er.PASS)

    def test_exit_zero_with_missing_imports_is_a_configuration_failure_naming_the_modules(self):
        out = er.classify(result(issues=3, diagnostics=["numpy.linalg", "numpy", "torch"]))
        self.assertEqual(out["category"], er.MISSING)
        self.assertEqual(out["missing_modules"], ["numpy x2", "torch x1"])

    def test_a_script_that_stopped_the_wrapper_is_aborted_and_names_the_last_failing_step(self):
        logs = "[replay] FAILED: pip a==1\nsomething\n[replay] FAILED: pip b==2\n"
        out = er.classify(result(code=1, with_pyright=False, logs=logs))
        self.assertEqual(out["category"], er.ABORTED)
        self.assertEqual(out["failed_steps"], ["pip a==1", "pip b==2"])
        self.assertIn("pip b==2", out["detail"])

    def test_timeouts_download_and_harness_failures_are_not_configuration_failures(self):
        for code, category in ((-127, er.TIMEOUT), (-777, er.TIMEOUT), (-666, er.DOWNLOAD), (-888, er.HARNESS), (-999, er.HARNESS)):
            out = er.classify(result(code=code, with_pyright=False))
            self.assertEqual(out["category"], category, code)
            self.assertIn(category, er.NOT_A_CONFIGURATION_RESULT)

    def test_a_container_killed_by_the_watchdog_counts_as_a_timeout(self):
        self.assertEqual(er.classify(result(code=137, with_pyright=False))["category"], er.TIMEOUT)
        self.assertEqual(er.classify(result(code=1, with_pyright=False), killed=True)["category"], er.TIMEOUT)

    def test_exit_zero_without_a_pyright_result_is_not_a_pass(self):
        self.assertEqual(er.classify(result(with_pyright=False))["category"], er.NO_RESULT)

    def test_a_slow_pass_is_still_a_pass_but_is_marked_slower_than_the_limit(self):
        out = er.classify(result(seconds=900.0), limit=600)
        self.assertEqual(out["category"], er.PASS)
        self.assertTrue(out["slower_than_limit"])

    def test_an_abort_that_used_almost_the_whole_time_is_flagged_as_a_possible_timeout_threat(self):
        near = er.classify(result(code=1, with_pyright=False, seconds=580.0), limit=600)
        quick = er.classify(result(code=1, with_pyright=False, seconds=40.0), limit=600)
        self.assertTrue(near["timeout_threat"])
        self.assertFalse(quick["timeout_threat"])

    def test_both_pyright_versions_are_reported(self):
        logs = "...\n[replay] PYRIGHT_1_1_414 missing_imports=4\n"
        out = er.classify(result(issues=2, diagnostics=["x", "y"], logs=logs, version="1.1.407"))
        self.assertEqual((out["pyright_version"], out["pyright_1_1_414"], out["issues_count"]), ("1.1.407", "4", 2))

    def test_the_side_measure_can_be_unavailable_skipped_or_absent(self):
        self.assertEqual(er.side_measure("[replay] PYRIGHT_1_1_414 unavailable (OSError)"), "unavailable")
        self.assertEqual(er.side_measure("[replay] PYRIGHT_1_1_414 skipped (the script had used 400 s)"), "skipped")
        self.assertEqual(er.side_measure("nothing"), "absent")


class Summary(unittest.TestCase):
    def test_the_rate_is_over_329_whatever_was_replayed(self):
        outcomes = [er.classify(result(repo=f"o/{i}")) for i in range(10)] + [er.classify(result(code=1, with_pyright=False))]
        s = er.summarize(outcomes)
        self.assertEqual((s["replayed"], s["pass"], s["rate_of_total"]), (11, 10, round(100 * 10 / 329, 2)))

    def test_timeouts_are_counted_apart_and_bound_the_possible_rate(self):
        outcomes = [er.classify(result()), er.classify(result(code=-777, with_pyright=False)), er.classify(result(code=1, with_pyright=False))]
        s = er.summarize(outcomes)
        self.assertEqual((s["pass"], s["not_a_configuration_result"]), (1, 1))
        self.assertEqual(s["upper_bound_if_all_timeouts_passed"], round(100 * 2 / 329, 2))


class Watchdog(unittest.TestCase):
    def test_only_containers_running_longer_than_the_grace_period_are_selected(self):
        self.assertEqual(er.overdue([("old", 0.0), ("new", 900.0)], now=1000.0, grace_after=500.0), ["old"])
        self.assertEqual(er.overdue([], now=1000.0, grace_after=1.0), [])


class Merge(unittest.TestCase):
    def test_a_harness_artifact_is_replaced_by_its_rerun_and_nothing_else_changes(self):
        first = [er.classify(result(repo="o/a")), er.classify(result(code=1, with_pyright=False, repo="o/b"))]
        rerun = {"o/b": er.classify(result(issues=2, diagnostics=["x", "y"], repo="o/b"))}
        merged = er.merge_stage(first, rerun)
        self.assertEqual((merged["o/a"]["category"], merged["o/b"]["category"]), (er.PASS, er.MISSING))
        self.assertEqual(len(merged), 2)


class Files(unittest.TestCase):
    def test_results_are_read_from_the_harness_output_folder_and_scores_are_written(self):
        with tempfile.TemporaryDirectory() as out:
            folder = os.path.join(out, "json", "results")
            os.makedirs(folder)
            for i, r in enumerate((result(repo="o/a"), result(repo="o/b", issues=2, diagnostics=["x", "y"]))):
                with open(os.path.join(folder, f"{i}.json"), "w", encoding="utf-8") as f:
                    json.dump(r, f)
            outcomes, summary = er.score_stage(out)
            self.assertEqual([o["category"] for o in outcomes], [er.PASS, er.MISSING])
            self.assertEqual(summary["pass"], 1)
            with open(os.path.join(out, "scores.json"), encoding="utf-8") as f:
                self.assertEqual(json.load(f)["summary"]["replayed"], 2)

    def test_the_harness_command_is_not_modified_only_configured(self):
        self.assertTrue(er.ENVBENCH_COMMIT.startswith("1ba2695"))
        self.assertEqual(er.IMAGES["theirs"], "ghcr.io/jetbrains-research/envbench-python")


if __name__ == "__main__":
    unittest.main()
