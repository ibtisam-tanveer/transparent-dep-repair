"""Run-log ledger (TASK_run_log_ledger.md) -- offline tests.

Synthetic result files in temporary folders; the model server is never contacted. The last class reconciles the real
saved runs and is skipped where the (gitignored) raw results are not present.
"""

import argparse
import contextlib
import csv
import hashlib
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from evaluation import run_eval
from evaluation import run_log as rl


def row(repo, seconds=None, calls=None, tokens=None, run_id="t-2026-01-02T10:00:00+00:00", **extra):
    r = {"repository": repo, "notebook_path": "a.ipynb", "run_id": run_id, "discovered": True, "fixed": False,
         "stop_reason": "no_progress"}
    for key, value in (("repo_seconds", seconds), ("llm_calls", calls), ("total_tokens", tokens)):
        if value is not None:
            r[key] = value
    r.update(extra)
    return r


def action(grounding, confidence, lever=""):
    return {"tool": "install_package", "grounding": grounding, "confidence": confidence, "lever": lever}


class Workspace(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = tmp.name
        self.results = os.path.join(self.root, "results")
        self.docs = os.path.join(self.root, "docs")
        os.makedirs(self.results)

    def save(self, tag, rows, meta=None, config=None, sessions=None):
        def put(suffix, text):
            with open(os.path.join(self.results, tag + suffix), "w", encoding="utf-8") as f:
                f.write(text)
        put(".jsonl", "".join(json.dumps(r) + "\n" for r in rows))
        if meta is not None:
            put(".meta.json", json.dumps(meta))
        if config is not None:
            put(".config.json", json.dumps(config))
        if sessions is not None:
            put(".sessions.jsonl", "".join(json.dumps(e) + "\n" for e in sessions))
        return os.path.join(self.results, tag + ".jsonl")


class PerRepository(Workspace):
    def test_repo_seconds_is_taken_once_for_a_repository_with_several_notebooks(self):
        rows = [row("a/b", 100.0, 3, 10, notebook_path="x"), row("a/b", 100.0, 4, 20, notebook_path="y")]
        rec = rl.repo_record("a/b", rows, "GigaScience")
        self.assertEqual((rec["seconds"], rec["model_calls"], rec["tokens"], rec["notebooks"]), (100.0, 7, 30, 2))

    def test_different_repo_seconds_within_one_repository_is_an_error_not_a_guess(self):
        with self.assertRaises(ValueError):
            rl.repo_record("a/b", [row("a/b", 100.0), row("a/b", 101.0, notebook_path="y")], "GigaScience")

    def test_fields_that_were_not_recorded_are_unknown(self):
        rec = rl.repo_record("a/b", [row("a/b")], "GigaScience")
        for key in ("seconds", "model_calls", "tokens", "actions", "grounded", "model_proposed", "lowest_confidence",
                    "levers_used", "missing_imports_start"):
            self.assertEqual(rec[key], "unknown", key)

    def test_grounding_split_lowest_confidence_and_levers(self):
        actions = [action("metadata_grounded", "high"), action("llm_proposed", "low", "conda_fallback")]
        rec = rl.repo_record("a/b", [row("a/b", fix_actions=actions, levers=["conda_fallback"])], "HG2.9K")
        self.assertEqual((rec["actions"], rec["grounded"], rec["model_proposed"]), (2, 1, 1))
        self.assertEqual((rec["lowest_confidence"], rec["levers_used"]), ("low", "conda_fallback"))
        none = rl.repo_record("a/b", [row("a/b", fix_actions=[], levers=[])], "HG2.9K")
        self.assertEqual((none["actions"], none["lowest_confidence"], none["levers_used"]), (0, "none (no actions)", "none"))
        before_levers = rl.repo_record("a/b", [row("a/b", fix_actions=[])], "GigaScience")
        self.assertEqual(before_levers["levers_used"], "unknown")

    def test_aggregates_use_known_values_and_say_how_many(self):
        records = rl.per_repo([row("a", 10.0, 2, 100), row("b", 20.0, 4, 300), row("c", 60.0)], "GigaScience")
        a = rl.aggregate(records)
        self.assertEqual((a["worker_time_total_s"], a["time_per_repo_mean_s"], a["time_per_repo_median_s"],
                          a["time_per_repo_max_s"]), (90, 30, 20, 60))
        self.assertEqual((a["model_calls_total"], a["model_calls_mean"], a["tokens_total"]), (6, 3, 400))
        self.assertIn("2 of 3 repos", a["cost_coverage"])
        empty = rl.aggregate(rl.per_repo([row("a")], "GigaScience"))
        self.assertEqual((empty["worker_time_total_s"], empty["model_calls_total"]), ("unknown", "unknown"))


class RunRow(Workspace):
    META = {"model": "Model-X-8bit", "started_at": "2026-01-09T00:00:00+00:00", "levers": "", "seed": 42,
            "dataset": "samples/hg2k_all.csv", "runtime": "docker"}

    def test_start_comes_from_the_earliest_row_because_the_metadata_is_overwritten_on_resume(self):
        self.save("hg2k_x", [row("a", 1.0, run_id="hg2k_x-2026-01-03T00:00:00+00:00"),
                             row("b", 1.0, run_id="hg2k_x-2026-01-02T00:00:00+00:00")], meta=self.META)
        r = rl.build_run_row("hg2k_x", self.results, {})
        self.assertEqual((r["date"], r["sessions"], r["model"]), ("2026-01-02T00:00:00+00:00", 2, "Model-X-8bit"))
        self.assertIn("last session", r["notes"])

    def test_unrecorded_run_fields_are_unknown_and_an_empty_lever_list_is_none(self):
        self.save("hg2k_x", [row("a")], meta=self.META)
        r = rl.build_run_row("hg2k_x", self.results, {})
        for key in ("end", "workers", "git_commit", "wall_clock_time", "active_time_s", "model_version", "max_steps_per_file"):
            self.assertEqual(r[key], "unknown", key)
        self.assertEqual(r["levers"], "none")

    def test_a_value_taken_from_a_write_up_is_marked_as_such(self):
        self.save("hg2k_x", [row("a")], meta=self.META)
        ann = {"runs": {"hg2k_x": {"status": "final", "recorded_elsewhere": {"workers": {"value": 3}}}}}
        r = rl.build_run_row("hg2k_x", self.results, ann)
        self.assertEqual((r["workers"], r["status"]), ("3 (write-up)", "final"))

    def test_workers_come_from_the_config_file_when_there_is_one(self):
        self.save("hg2k_x", [row("a")], meta=self.META, config={"command": "run_eval.py --workers 4 --tag t"})
        self.assertEqual(rl.build_run_row("hg2k_x", self.results, {})["workers"], 4)

    def test_wall_clock_needs_a_session_log_that_covers_the_whole_run(self):
        def event(kind, sid, time, **extra):
            return {"event": kind, "session_id": sid, "time": time, **extra}
        rows = [row("a", 5.0, run_id="t-2026-01-02T10:00:01+00:00")]
        full = [event("start", "s1", "2026-01-02T10:00:00+00:00", workers=3, git_commit="abc1234"),
                event("end", "s1", "2026-01-02T10:10:00+00:00"),
                event("start", "s2", "2026-01-02T12:00:00+00:00", workers=3, git_commit="abc1234"),
                event("end", "s2", "2026-01-02T12:05:00+00:00")]
        self.save("t", rows, meta=self.META, sessions=full)
        r = rl.build_run_row("t", self.results, {})
        self.assertEqual((r["wall_clock_time"], r["active_time_s"], r["end"]), ("7500 s", 900, "2026-01-02T12:05:00+00:00"))
        self.assertEqual((r["workers"], r["git_commit"]), ("3", "abc1234"))
        self.save("t", rows, meta=self.META, sessions=full[:3])  # the second session never ended
        self.assertEqual(rl.build_run_row("t", self.results, {})["wall_clock_time"], "unknown")
        self.save("t", rows, meta=self.META, sessions=full[2:])  # logging began after the first session
        late = rl.build_run_row("t", self.results, {})
        self.assertEqual((late["wall_clock_time"], late["workers"]), ("unknown", "unknown"))

    def test_an_invalid_run_has_no_result(self):
        self.save("hg2k_x", [row("a", fixed=True)], meta=self.META)
        r = rl.build_run_row("hg2k_x", self.results, {"runs": {"hg2k_x": {"status": "invalid"}}})
        self.assertEqual(r["result"], "not a result (invalid run)")


class Ledger(Workspace):
    def test_adding_a_run_twice_updates_its_row_and_keeps_the_note(self):
        path = self.save("hg2k_x", [row("a", 10.0, 2, 100)])
        rl.add_run(path, self.results, self.docs, {}, note="variance run 2")
        self.save("hg2k_x", [row("a", 10.0, 2, 100), row("b", 30.0, 4, 200, run_id="t-2026-01-03T10:00:00+00:00")])
        rl.add_run(path, self.results, self.docs, {})
        ledger = rl.read_ledger(self.docs)
        self.assertEqual(list(ledger), ["hg2k_x"])
        self.assertEqual((ledger["hg2k_x"]["n_repos"], ledger["hg2k_x"]["model_calls_total"]), ("2", "6"))
        self.assertIn("variance run 2", ledger["hg2k_x"]["notes"])
        with open(os.path.join(self.docs, "RUN_LOG.md"), encoding="utf-8") as f:
            self.assertIn("oldest first", f.read())

    def test_the_per_repository_file_reproduces_the_run_aggregates_and_a_change_is_caught(self):
        path = self.save("hg2k_x", [row("a", 10.0, 2, 100), row("b", 20.5, 3, 101), row("c", 99.9, 11, 7)])
        rl.add_run(path, self.results, self.docs, {})
        ledger = rl.read_ledger(self.docs)
        repo_file = os.path.join(self.docs, "per_repo", "hg2k_x.csv")
        self.assertEqual(rl.check_per_repo("hg2k_x", ledger["hg2k_x"], repo_file), [])
        self.assertEqual(rl.check_raw("hg2k_x", ledger["hg2k_x"], rl.read_jsonl(path)), [])
        with open(repo_file, encoding="utf-8") as f:
            text = f.read().replace("99.9", "98.9")
        with open(repo_file, "w", encoding="utf-8") as f:
            f.write(text)
        found = " ".join(rl.check_per_repo("hg2k_x", ledger["hg2k_x"], repo_file))
        self.assertIn("worker_time_total_s", found)
        self.assertIn("time_per_repo_max_s", found)

    def test_a_disagreement_with_a_write_up_is_flagged_and_nothing_is_overwritten(self):
        with open(os.path.join(self.root, "RESULTS.md"), "w", encoding="utf-8") as f:
            f.write("calls: 7\n")
        ledger = {"t": {"model_calls_total": "6", "result": "1/2 passed"}}
        figure = {"tag": "t", "file": "RESULTS.md", "quote": "calls: 7", "expect": {"model_calls_total": [7, 0]},
                  "result_contains": ["2/2"]}
        found = rl.check_written([figure], ledger, self.root)
        self.assertEqual(len(found), 2)
        self.assertEqual(ledger["t"]["model_calls_total"], "6")
        gone = rl.check_written([dict(figure, quote="calls: 8", expect={}, result_contains=[])], ledger, self.root)
        self.assertIn("quote no longer found", gone[0])

    def test_a_merged_view_takes_the_last_row_per_repository(self):
        self.save("hg2k_main", [row("a", 10.0, 5, 50), row("b", 10.0, 5, 50)])
        self.save("hg2k_retry", [row("b", 30.0, 9, 90)])
        r, records = rl.build_composite_row({"tag": "hg2k_headline", "files": ["hg2k_main", "hg2k_retry"]}, self.results)
        self.assertEqual((r["n_repos"], r["model_calls_total"], r["worker_time_total_s"], r["status"]), (2, 14, 40, "composite"))
        self.assertEqual(len(records), 2)

    def test_backfill_finds_runs_in_sub_folders_and_leaves_out_excluded_files(self):
        os.makedirs(os.path.join(self.results, "invalid"))
        self.save("hg2k_x", [row("a", 1.0, 1, 1)])
        self.save(os.path.join("invalid", "hg2k_x"), [row("a", 1.0, 0, 0)])
        self.save("merged", [row("a")])
        self.save("hg2k_x_noise", [], sessions=[])
        rl.backfill(self.results, self.docs, {"excluded": {"merged": "a merge"}, "per_repo": ["hg2k_x"]})
        self.assertEqual(sorted(rl.read_ledger(self.docs)), ["hg2k_x", "hg2k_x_noise", os.path.join("invalid", "hg2k_x")])


class CommitCheck(unittest.TestCase):
    def test_files_committed_only_after_the_start_commit_are_reported(self):
        with tempfile.TemporaryDirectory() as repo:
            def git(*args):
                return subprocess.run(["git", "-C", repo, "-c", "user.name=t", "-c", "user.email=t@t.invalid", *args],
                                      capture_output=True, text=True, check=True).stdout.strip()
            git("init", "-q")
            git("commit", "-q", "--allow-empty", "-m", "start")
            start = git("rev-parse", "HEAD")
            os.makedirs(os.path.join(repo, "code"))
            with open(os.path.join(repo, "code", "h.py"), "w", encoding="utf-8") as f:
                f.write("x = 1\n")
            git("add", "-A")
            git("commit", "-q", "-m", "harness")
            later = git("rev-parse", "HEAD")
            files = {"h.py": hashlib.sha256(b"x = 1\n").hexdigest()}
            text = rl.git_state({"git_head": start, "files_sha256": files}, repo)
            self.assertEqual(text, f"{start[:7]} + 1 of 1 recorded files not as in that commit; all 1 match {later[:7]}")
            self.assertEqual(rl.git_state({"git_head": later, "files_sha256": files}, repo), later[:7])
            self.assertEqual(rl.git_state({}, repo), "")


class HarnessHook(Workspace):
    def setUp(self):
        super().setUp()
        env = mock.patch.dict(os.environ, {"OPENAI_BASE_URL": "", "OPENAI_MODEL": "Model-X"})
        env.start()
        self.addCleanup(env.stop)

    def args(self, **extra):
        values = {"results_dir": self.results, "tag": "t", "workers": 2, "no_run_log": False}
        values.update(extra)
        return argparse.Namespace(**values)

    def events(self):
        return rl.read_jsonl(os.path.join(self.results, "t.sessions.jsonl"))

    def test_a_run_records_its_start_end_and_workers(self):
        with mock.patch.object(rl, "add_run") as add:
            run_eval.run_logged(self.args(), lambda: self.save("t", [row("a")]))
        start, end = self.events()
        self.assertEqual((start["event"], start["workers"], start["model"], end["outcome"]), ("start", 2, "Model-X", "completed"))
        add.assert_not_called()  # a results folder other than the default one never touches docs/

    def test_an_interrupted_run_still_gets_an_end_and_the_interrupt_is_not_swallowed(self):
        def stop():
            raise KeyboardInterrupt
        with self.assertRaises(KeyboardInterrupt):
            run_eval.run_logged(self.args(), stop)
        self.assertEqual(self.events()[-1]["outcome"], "interrupted")

    def test_a_ledger_failure_never_fails_the_run(self):
        done = []
        with mock.patch.object(run_eval, "DEFAULT_RESULTS_DIR", self.results), \
                mock.patch.object(rl, "add_run", side_effect=RuntimeError("disk full")), \
                contextlib.redirect_stderr(io.StringIO()) as err:
            run_eval.run_logged(self.args(), lambda: done.append(self.save("t", [row("a")])))
        self.assertEqual(len(done), 1)
        self.assertIn("run itself is unaffected", err.getvalue())

    def test_the_server_model_entry_is_recorded_as_listed(self):
        listing = {"data": [{"id": "Model-X", "created": 123, "owned_by": "lab", "secret": "no"}]}
        with mock.patch.object(rl.urllib.request, "urlopen", return_value=io.BytesIO(json.dumps(listing).encode())):
            text = rl.server_model_info("Model-X", "https://models.invalid/v1", "k")
        self.assertEqual(json.loads(text), {"id": "Model-X", "created": 123, "owned_by": "lab"})

    def test_an_unreachable_model_list_is_noted_and_the_session_still_starts(self):
        with mock.patch.dict(os.environ, {"OPENAI_BASE_URL": "https://models.invalid/v1"}), \
                mock.patch.object(rl.urllib.request, "urlopen", side_effect=OSError("down")):
            rl.start_session(self.results, "t", 1, [])
        start = self.events()[0]
        self.assertEqual((start["model_host"], start["model_version"]), ("models.invalid", "model list not readable (OSError)"))


class ReplaySession(Workspace):
    """A run without a model (the EnvBench replay) gets the same start/end record, with no model fields to fill."""

    def start(self, **details):
        with mock.patch.object(rl.urllib.request, "urlopen", side_effect=AssertionError("no server may be contacted")), \
                mock.patch.dict(os.environ, {"OPENAI_API_KEY": "sk-secret-fake", "KISTE_API_TOKEN": "kiste-secret-fake"}):
            session = rl.start_replay_session(self.results, "replay_t", ["envbench_replay.py", "run"], details)
        return session, rl.read_jsonl(os.path.join(self.results, "replay_t.sessions.jsonl"))

    def test_start_records_time_commit_command_and_what_the_caller_observed(self):
        session, events = self.start(image_id="sha256:abc", workers=2, container_timeout_s=600)
        e = events[0]
        self.assertEqual((e["event"], e["kind"], e["session_id"]), ("start", "replay", session))
        self.assertEqual((e["image_id"], e["workers"], e["container_timeout_s"]), ("sha256:abc", 2, 600))
        self.assertTrue(e["git_commit"] and e["time"].endswith("+00:00"))
        self.assertEqual(e["argv"], ["envbench_replay.py", "run"])

    def test_model_fields_say_not_applicable_instead_of_unknown(self):
        _, events = self.start()
        self.assertTrue(all(events[0][k].startswith("not applicable") for k in ("model", "model_host", "model_version")))

    def test_no_key_reaches_the_log_and_no_server_is_contacted(self):
        _, events = self.start()  # urlopen is patched to fail the test if it is called
        text = json.dumps(events)
        for secret in ("sk-secret-fake", "kiste-secret-fake"):
            self.assertNotIn(secret, text)

    def test_end_closes_the_session_so_a_wall_clock_can_be_derived(self):
        session, _ = self.start()
        rl.end_session(self.results, "replay_t", session, "completed")
        events = rl.read_jsonl(os.path.join(self.results, "replay_t.sessions.jsonl"))
        self.assertEqual([e["event"] for e in events], ["start", "end"])
        self.assertEqual(events[1]["outcome"], "completed")


class Annotations(unittest.TestCase):
    def test_every_quoted_sentence_is_really_in_the_file_it_cites(self):
        ann = rl.load_annotations()
        quotes = [(e["file"], e["quote"]) for d in ann["runs"].values()
                  for e in d.get("evidence", []) + list(d.get("recorded_elsewhere", {}).values())]
        quotes += [(f["file"], f["quote"]) for f in ann["written_figures"]]
        self.assertGreater(len(quotes), 40)
        for path, quote in quotes:
            with open(os.path.join(rl.ROOT, path), encoding="utf-8") as f:
                self.assertIn(quote, f.read(), path)


@unittest.skipUnless(os.path.exists(os.path.join(rl.RESULTS, "envbench_py_main.jsonl")), "raw results are local only")
class SavedRuns(unittest.TestCase):
    def test_every_saved_run_reconciles_with_raw_rows_analysers_and_write_ups(self):
        with tempfile.TemporaryDirectory() as docs:
            self.assertEqual(rl.backfill(docs=docs), [])
            with open(os.path.join(docs, "run_log.csv"), newline="", encoding="utf-8") as f:
                ledger = {r["tag"]: r for r in csv.DictReader(f)}
        self.assertEqual(ledger["envbench_py_headline"]["model_calls_total"], "3494")
        self.assertEqual(ledger["hg2k_headline"]["model_calls_total"], "4723")
        self.assertTrue(all(r["model"] for r in ledger.values()))


if __name__ == "__main__":
    unittest.main()
