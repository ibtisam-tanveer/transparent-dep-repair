"""EnvBench variance follow-up (TASK_envbench_variance.md) -- offline tests: the lists, the strata, the two analyses."""

import csv
import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from evaluation import envbench_variance as ev

MISSING = "ModuleNotFoundError: No module named 'yaml' [EnvBench check: %d missing-import diagnostics, 2 modules]"
SHA = "0123456789abcdef0123456789abcdef01234567"


def row(repo, fixed=False, actions=0, final=None, initial=None, seconds=100, as_is=False, error="", stop=""):
    r = {"repository": repo, "discovered": True, "fixed": fixed, "error": error, "stop_reason": stop,
         "fix_actions": [{"tool": "install_package", "confidence": "high", "grounding": "metadata_grounded"}] * actions,
         "runtime_observed_error": "" if fixed or final is None else MISSING % final,
         "runtime_observed_reason": "", "initial_error": "" if initial is None else MISSING % initial,
         "llm_calls": 5, "repo_seconds": seconds}
    if as_is:
        r["passed_without_agent_action"] = True
    return r


def world():
    rows = {}
    for i in range(12):
        rows[f"r/passed{i:02d}"] = row(f"r/passed{i:02d}", fixed=True, actions=2, initial=20)
    for i in range(12):
        rows[f"r/near{i:02d}"] = row(f"r/near{i:02d}", actions=3, final=1 + i % 5, initial=30)
    for i in range(10):
        rows[f"r/nothing{i:02d}"] = row(f"r/nothing{i:02d}", final=60, initial=60)
    for i in range(8):
        rows[f"r/other{i:02d}"] = row(f"r/other{i:02d}", actions=2, final=40, initial=80)
    for i in range(4):
        rows[f"r/big{i:02d}"] = row(f"r/big{i:02d}", actions=4, final=150, initial=400 + i)
    rows["r/asis"] = row("r/asis", fixed=True, as_is=True, initial=0)
    rows["r/slow"] = row("r/slow", fixed=True, actions=1, initial=10, seconds=ev.MAX_SECONDS + 1)
    rows["r/gone"] = row("r/gone", error="LLM call failed: the response contained no choices", stop="error")
    rows["skrub-data/skrub"] = row("skrub-data/skrub", final=50, initial=50)
    return rows


class Lists(unittest.TestCase):
    def test_nothing_list_is_attempted_failures_without_any_fix_action(self):
        got = ev.nothing_repos(world())
        self.assertEqual(len([g for g in got if g.startswith("r/nothing")]), 10)
        self.assertIn("skrub-data/skrub", got)  # part A lists it; only the re-run list leaves it out
        for repo in ("r/asis", "r/gone", "r/passed00", "r/near00"):
            self.assertNotIn(repo, got)

    def test_strata_are_disjoint_deterministic_and_respect_the_exclusions(self):
        rows = world()
        taken, short = ev.assign_strata(rows)
        again, _ = ev.assign_strata(rows)
        self.assertEqual(taken, again)
        self.assertEqual(len(taken), len(set(taken)))
        for banned in ("r/asis", "r/slow", "r/gone", "skrub-data/skrub"):
            self.assertNotIn(banned, taken)
        sizes = {s: sum(1 for v in taken.values() if v == s) for s, _ in ev.PLAN}
        self.assertEqual(sizes["large"], 3)
        self.assertEqual(sizes["nothing"], 6)
        self.assertEqual(sizes["near_miss"], 7)
        self.assertEqual(sizes["repaired"], 8)
        self.assertEqual(sizes["other_failure"], 6)
        self.assertEqual(short, {})

    def test_a_stratum_too_small_is_reported_not_padded(self):
        rows = {k: v for k, v in world().items() if not k.startswith("r/other")}
        taken, short = ev.assign_strata(rows)
        # the one "big" repository the large stratum did not take is a failure with actions and many missing: it fills one slot
        self.assertEqual(short.get("other_failure"), 5)
        self.assertEqual(sum(1 for v in taken.values() if v == "other_failure"), 1)

    def test_different_seeds_pick_differently(self):
        rows = world()
        a, _ = ev.assign_strata(rows, seed=1)
        b, _ = ev.assign_strata(rows, seed=2)
        self.assertNotEqual(a, b)

    def test_fingerprint_depends_on_content_not_order(self):
        a = ev.list_fingerprint([("a/b", SHA), ("c/d", SHA)])
        self.assertEqual(a, ev.list_fingerprint([("c/d", SHA), ("a/b", SHA)]))
        self.assertNotEqual(a, ev.list_fingerprint([("a/b", SHA), ("c/e", SHA)]))

    def test_write_list_keeps_columns_and_pins_and_refuses_unknown_repositories(self):
        with tempfile.TemporaryDirectory() as d:
            full = os.path.join(d, "all.csv")
            with open(full, "w", newline="") as f:
                w = csv.DictWriter(f, fieldnames=["repository", "clone_url", "revision"])
                w.writeheader()
                for repo in ("a/b", "c/d", "e/f"):
                    w.writerow({"repository": repo, "clone_url": f"pinned:{SHA}:https://github.com/{repo}.git", "revision": SHA})
            out = os.path.join(d, "sub", "list.csv")
            meta = ev.write_list(["e/f", "a/b"], out, {"what": "x"}, all_csv=full)
            with open(out, newline="") as f:
                rows = list(csv.DictReader(f))
            self.assertEqual([r["repository"] for r in rows], ["a/b", "e/f"])
            self.assertTrue(rows[0]["clone_url"].startswith("pinned:"))
            self.assertEqual(meta["repositories"], 2)
            with open(out.replace(".csv", ".meta.json")) as f:
                self.assertEqual(json.load(f)["list_sha256"], meta["list_sha256"])
            with self.assertRaises(KeyError):
                ev.write_list(["x/y"], out, {}, all_csv=full)


class PartA(unittest.TestCase):
    def test_outcomes_counts_and_upper_bound(self):
        before = {f"r/{i}": row(f"r/{i}", final=60, initial=60) for i in range(5)}
        after = {
            "r/0": row("r/0", fixed=True, actions=3, initial=60),      # passes now
            "r/1": row("r/1", actions=2, final=10, initial=60),         # reduced
            "r/2": row("r/2", actions=1, final=60, initial=60),         # acted, not reduced
            "r/3": row("r/3", final=60, initial=60),                    # still nothing
            "r/4": row("r/4", error="LLM call failed: x", stop="error"),  # did not run
        }
        s = ev.analyse_rerun(before, after, headline_pass=104, total=329, not_re_run={"a/skipped": "why"})
        self.assertEqual(s["counts"], {"passed": 1, "reduced": 1, "acted_no_reduction": 1, "still_nothing": 1, "not_run": 1})
        self.assertEqual(s["upper_bound_pass"], 105)
        self.assertEqual(s["headline_pass"], 104)
        self.assertAlmostEqual(s["headline_share"], 31.6, places=1)
        text = ev.render_a(s)
        self.assertIn("Upper bound, not the headline", text)
        self.assertIn("`a/skipped`", text)


class PartB(unittest.TestCase):
    def test_histogram_pass_at_k_flips_and_spread(self):
        strata = {"r/a": "repaired", "r/b": "repaired", "r/c": "nothing", "r/d": "nothing"}

        def run(a, b, c, d):
            return {"r/a": row("r/a", fixed=a, actions=1, final=None if a else 5, initial=30),
                    "r/b": row("r/b", fixed=b, actions=1, final=None if b else 5, initial=30),
                    "r/c": row("r/c", fixed=c, actions=1, final=None if c else 9, initial=30),
                    "r/d": row("r/d", fixed=d, actions=1, final=None if d else 9, initial=30)}
        runs = [run(True, True, False, False), run(True, False, True, False), run(True, True, False, False)]
        main = run(True, False, False, False)
        s = ev.analyse_variance(runs, main, strata)
        self.assertEqual(s["repositories"], 4)
        self.assertEqual(s["per_run_pass"], [2, 2, 2])
        self.assertEqual(s["histogram"], {3: 1, 2: 1, 1: 1, 0: 1})
        self.assertEqual(s["pass_at_n"], 3)
        self.assertEqual(s["flipped"], 2)
        self.assertEqual(s["all_runs_pass"], 1)
        self.assertEqual(s["pass_at_1_mean"], 50.0)
        self.assertEqual(s["main_run_pass"], 1)
        self.assertEqual(s["by_stratum"]["repaired"], {"repositories": 2, "pass_runs": 5})
        text = ev.render_b(s)
        self.assertIn("pass@3", text)
        self.assertIn("flipped", text)

    def test_a_repository_that_did_not_run_counts_as_not_passed(self):
        strata = {"r/a": "repaired"}
        runs = [{"r/a": row("r/a", fixed=True, actions=1, initial=9)},
                {"r/a": row("r/a", error="LLM call failed: x", stop="error")}]
        s = ev.analyse_variance(runs, {"r/a": row("r/a", fixed=True, actions=1, initial=9)}, strata)
        self.assertEqual(s["per_run_pass"], [1, 0])
        self.assertEqual(s["not_run_cells"], 1)
        self.assertEqual(s["flipped"], 1)


class Config(unittest.TestCase):
    def test_command_matches_the_main_run_except_for_list_and_tag(self):
        cmd = ev._cmd("envbench_py_rerun49", "evaluation/samples/envbench_py_nothing49_rerun.csv", 3)
        for part in ("--seed 42", "--runtime docker", "--per-file-budget-minutes 20", "--max-steps-per-file 150", ev.SIX_LEVERS,
                     "--tag envbench_py_rerun49", "--workers 3"):
            self.assertIn(part, cmd)


if __name__ == "__main__":
    unittest.main()
