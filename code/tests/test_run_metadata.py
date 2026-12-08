"""Metadata of new runs: which model answered, how the session ended, and the launcher's preflight -- offline."""

import io
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import textwrap
import time
import types
import unittest
from unittest import mock

CODE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, CODE)

from evaluation import run_eval  # noqa: E402
from evaluation import run_log as rl  # noqa: E402
from repair_tool import agent, served_model  # noqa: E402

FAKE_KEYS = {"OPENAI_API_KEY": "sk-secret-fake", "KISTE_API_TOKEN": "kiste-secret-fake"}


def response(model="Model-X", fingerprint="fp_1"):
    message = types.SimpleNamespace(content="give up", tool_calls=[])
    return types.SimpleNamespace(model=model, system_fingerprint=fingerprint, usage=None,
                                 choices=[types.SimpleNamespace(message=message)])


class Workspace(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = tmp.name
        self.results = os.path.join(self.tmp, "results")
        os.makedirs(self.results)
        self.log = rl.served_log_path(self.results, "t")
        # an empty base URL: no test may contact a server, whatever a local .env says
        patch = mock.patch.dict(os.environ, {"OPENAI_BASE_URL": "", "OPENAI_MODEL": "Model-X", **FAKE_KEYS})
        patch.start()
        self.addCleanup(patch.stop)
        os.environ.pop(served_model.ENV, None)

    def args(self):
        return types.SimpleNamespace(results_dir=self.results, tag="t", workers=3, no_run_log=True)

    def events(self):
        return rl.read_jsonl(os.path.join(self.results, "t.sessions.jsonl"))

    def save_row(self):
        with open(os.path.join(self.results, "t.jsonl"), "w", encoding="utf-8") as f:
            f.write(json.dumps({"repository": "o/r", "notebook_path": "a.ipynb", "fixed": False}) + "\n")

    def ledger_row(self):
        return rl.build_run_row("t", self.results, annotations={})


class ServedModel(Workspace):
    def test_nothing_is_written_unless_the_harness_names_a_log(self):
        served_model.observe(response())
        self.assertFalse(os.path.exists(self.log))

    def test_responses_are_counted_per_model_and_fingerprint(self):
        with mock.patch.dict(os.environ, {served_model.ENV: self.log}):
            for r in (response(), response(), response(fingerprint=None)):
                served_model.observe(r)
        self.assertEqual(served_model.summarize(self.log), [
            {"model": "Model-X", "system_fingerprint": "fp_1", "responses": 2},
            {"model": "Model-X", "system_fingerprint": "", "responses": 1}])

    def test_a_response_without_these_fields_a_cut_off_line_or_an_unwritable_log_do_no_harm(self):
        with mock.patch.dict(os.environ, {served_model.ENV: self.log}):
            served_model.observe(types.SimpleNamespace())
            served_model.observe(mock.MagicMock())
        self.assertFalse(os.path.exists(self.log))
        with open(self.log, "w", encoding="utf-8") as f:
            f.write('{"model": "Model-X", "system_fingerprint": ""}\n{"mod')
        self.assertEqual([e["responses"] for e in served_model.summarize(self.log)], [1])
        with mock.patch.dict(os.environ, {served_model.ENV: os.path.join(self.tmp, "no", "such", "folder")}):
            served_model.observe(response())

    def test_the_agent_records_what_the_response_reports(self):
        target = os.path.join(self.tmp, "broken.py")
        with open(target, "w", encoding="utf-8") as f:
            f.write("import nothing_here\n")
        with mock.patch.dict(os.environ, {served_model.ENV: self.log}), mock.patch("openai.OpenAI") as client:
            client.return_value.chat.completions.create.return_value = response("Served-Model", "fp_9")
            agent.agent_repair("broken.py", max_steps=3, python_exe=sys.executable, workspace_path=target)
        self.assertEqual(served_model.summarize(self.log),
                         [{"model": "Served-Model", "system_fingerprint": "fp_9", "responses": 1}])


class Ledger(Workspace):
    def test_a_run_whose_responses_name_the_model_records_it(self):
        def call():
            self.save_row()
            # what a repository worker does: it inherits the variable and answers are logged
            code = ("import types; from repair_tool import served_model as s; "
                    "s.observe(types.SimpleNamespace(model='Model-X-build-7', system_fingerprint='fp_7'))")
            subprocess.run([sys.executable, "-c", code], cwd=CODE, check=True)

        run_eval.run_logged(self.args(), call)
        self.assertEqual(self.ledger_row()["model_version"],
                         "responses: Model-X-build-7, system_fingerprint fp_7 (1 responses)")
        self.assertNotIn(served_model.ENV, os.environ)

    def test_a_failing_model_list_gives_unknown_and_the_run_still_completes(self):
        done = []
        with mock.patch.dict(os.environ, {"OPENAI_BASE_URL": "https://models.invalid/v1"}), \
                mock.patch.object(rl.urllib.request, "urlopen", side_effect=OSError("down")):
            run_eval.run_logged(self.args(), lambda: (self.save_row(), done.append(True)))
        self.assertEqual(done, [True])
        self.assertEqual(self.ledger_row()["model_version"], "unknown")
        self.assertEqual(self.events()[0]["model_version"], "model list not readable (OSError)")
        self.assertEqual(self.events()[1]["outcome"], "completed")

    def test_the_server_list_entry_is_used_when_the_responses_say_nothing(self):
        self.assertEqual(rl.model_version_text([], '{"id": "Model-X"}', True), 'server list: {"id": "Model-X"}')
        self.assertEqual(rl.model_version_text([], "", True), "unknown")

    def test_a_created_time_that_is_just_the_request_time_is_not_kept(self):
        listing = {"data": [{"id": "Model-X", "created": int(time.time()), "owned_by": "omlx"}]}
        with mock.patch.object(rl.urllib.request, "urlopen", return_value=io.BytesIO(json.dumps(listing).encode())):
            text = rl.server_model_info("Model-X", "https://models.invalid/v1", "k")
        self.assertEqual(json.loads(text), {"id": "Model-X", "owned_by": "omlx"})

    def test_sessions_that_recorded_no_start_are_flagged(self):
        served = [{"model": "m", "system_fingerprint": "", "responses": 2}]
        self.assertIn("not every session recorded", rl.model_version_text(served, "", False))

    def test_commit_dirty_flag_workers_host_and_durations_are_recorded_and_no_key(self):
        with mock.patch.object(rl, "_git", side_effect=lambda *a: "abcdef0123" if a[0] == "rev-parse" else "?? code/x"), \
                mock.patch.dict(os.environ, {"OPENAI_BASE_URL": "https://models.invalid/v1"}), \
                mock.patch.object(rl.urllib.request, "urlopen", side_effect=OSError("down")):
            run_eval.run_logged(self.args(), self.save_row)
        start, end = self.events()
        self.assertEqual((start["git_commit"], start["git_dirty"], start["workers"], start["model_host"]),
                         ("abcdef0 + 1 uncommitted file(s) under code/", True, 3, "models.invalid"))
        self.assertGreaterEqual(end["awake_s"], 0)
        text = json.dumps(self.events()) + json.dumps(self.ledger_row())
        for secret in FAKE_KEYS.values():
            self.assertNotIn(secret, text)

    def test_time_the_computer_slept_is_noted_not_counted_as_work(self):
        self.save_row()
        for event in ({"event": "start", "session_id": "s", "time": "2026-12-01T10:00:00+00:00"},
                      {"event": "end", "session_id": "s", "time": "2026-12-01T11:00:00+00:00", "awake_s": 600.0}):
            rl._append(self.results, "t", event)
        row = self.ledger_row()
        self.assertEqual((row["wall_clock_time"], row["active_time_s"]), ("3600 s", 3600))
        self.assertIn("asleep for about 3000 s", row["notes"])

    def test_the_served_log_is_not_mistaken_for_a_run(self):
        self.save_row()
        with open(self.log, "w", encoding="utf-8") as f:
            f.write("{}\n")
        self.assertEqual(rl.saved_tags(self.results), ["t"])

    def test_files_of_the_replay_are_not_listed_as_runs(self):
        self.save_row()
        folder = os.path.join(self.results, "envbench_replay", "ours")
        os.makedirs(folder)
        with open(os.path.join(folder, "results.jsonl"), "w", encoding="utf-8") as f:
            f.write("{}\n")
        self.assertEqual(rl.saved_tags(self.results), ["t"])


@unittest.skipUnless(hasattr(signal, "SIGHUP"), "POSIX signals")
class Signals(Workspace):
    SCRIPT = textwrap.dedent("""
        import os, signal, sys, time, types
        sys.path.insert(0, sys.argv[1])
        from evaluation import run_eval
        if sys.argv[3] == "nohup":
            signal.signal(signal.SIGHUP, signal.SIG_IGN)
        args = types.SimpleNamespace(results_dir=sys.argv[2], tag="t", workers=1, no_run_log=True)

        def call():
            if sys.argv[3] == "nohup":
                os.kill(os.getpid(), signal.SIGHUP)
            else:
                os.kill(os.getpid(), getattr(signal, sys.argv[3]))
                time.sleep(30)

        run_eval.run_logged(args, call)
    """)

    def run_script(self, how):
        done = subprocess.run([sys.executable, "-c", self.SCRIPT, CODE, self.results, how], capture_output=True,
                              text=True, timeout=60)
        return done.returncode, [e.get("outcome") for e in self.events() if e["event"] == "end"]

    def test_a_killed_run_still_records_its_end_and_dies_of_the_same_signal(self):
        for name in ("SIGTERM", "SIGHUP"):
            with self.subTest(name):
                shutil.rmtree(self.results)
                code, outcomes = self.run_script(name)
                self.assertEqual((code, outcomes), (-getattr(signal, name), [f"stopped by {name}"]))

    def test_nohup_is_respected(self):
        self.assertEqual(self.run_script("nohup"), (0, ["completed"]))


@unittest.skipUnless(shutil.which("bash") and shutil.which("curl"), "needs bash and curl")
class LauncherPreflight(unittest.TestCase):
    """A copy of run_envbench.sh in a scratch tree with a stand-in interpreter: no real run can start from here."""

    UNREACHABLE = "http://127.0.0.1:9/v1"

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        os.makedirs(os.path.join(tmp.name, "code", "evaluation"))
        os.makedirs(os.path.join(tmp.name, ".venv", "bin"))
        self.script = shutil.copy(os.path.join(CODE, "evaluation", "run_envbench.sh"),
                                  os.path.join(tmp.name, "code", "evaluation"))
        stand_in = os.path.join(tmp.name, ".venv", "bin", "python")
        with open(stand_in, "w", encoding="utf-8") as f:
            f.write("#!/bin/sh\necho STARTED\n")
        os.chmod(stand_in, 0o755)
        self.dotenv = os.path.join(tmp.name, "code", ".env")

    def launch(self, dotenv_url, shell_url=None):
        with open(self.dotenv, "w", encoding="utf-8") as f:
            f.write(f'OPENAI_BASE_URL="{dotenv_url}"\n')
        env = {k: v for k, v in os.environ.items() if k != "OPENAI_BASE_URL" and "proxy" not in k.lower()}
        if shell_url is not None:
            env["OPENAI_BASE_URL"] = shell_url
        return subprocess.run(["bash", self.script, "t", "1", "1"], env=env, capture_output=True, text=True, timeout=60)

    def test_the_url_in_dotenv_is_checked_when_the_shell_sets_none(self):
        done = self.launch(self.UNREACHABLE)
        self.assertEqual((done.returncode, "STARTED" in done.stdout), (3, False))
        self.assertIn("http://127.0.0.1:9)", done.stderr)

    def test_a_url_set_in_the_shell_is_the_one_checked(self):
        done = self.launch("http://127.0.0.1:1/v1", shell_url=self.UNREACHABLE)
        self.assertEqual(done.returncode, 3)
        self.assertIn("127.0.0.1:9", done.stderr)

    def test_an_empty_shell_variable_overrides_dotenv_as_it_does_in_the_tool(self):
        done = self.launch(self.UNREACHABLE, shell_url="")
        self.assertEqual((done.returncode, done.stdout.strip()), (0, "STARTED"))


if __name__ == "__main__":
    unittest.main()
