"""Which key goes to which model server (repair_tool/credentials.py) -- offline; no server is contacted.

The rule exists because a key must never be sent to a server it does not belong to: first the OpenAI key went to the
kiste server (agent.py's old regression test), and the run-log lookup repeated that; the kiste token must likewise
never reach another provider (e.g. SAIA).
"""

import io
import json
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from evaluation import run_log as rl
from repair_tool import credentials

KISTE = "https://kiste.informatik.tu-chemnitz.de/v1"
SAIA = "https://chat-ai.academiccloud.de/v1"
BOTH = {"OPENAI_API_KEY": "sk-openai-fake", "KISTE_API_TOKEN": "kiste-fake"}


class KeyChoice(unittest.TestCase):
    def test_kiste_host_uses_the_kiste_token_when_both_are_set(self):
        self.assertEqual(credentials.api_key_for(KISTE, BOTH), "kiste-fake")

    def test_kiste_host_falls_back_to_the_openai_variable(self):
        self.assertEqual(credentials.api_key_for(KISTE, {"OPENAI_API_KEY": "only"}), "only")

    def test_another_host_never_gets_the_kiste_token(self):
        self.assertEqual(credentials.api_key_for(SAIA, BOTH), "sk-openai-fake")
        self.assertEqual(credentials.api_key_for(SAIA, {"KISTE_API_TOKEN": "kiste-fake"}), "")

    def test_no_base_url_keeps_the_projects_old_order(self):
        self.assertEqual(credentials.api_key_for(None, BOTH), "kiste-fake")
        self.assertEqual(credentials.api_key_for("", {"OPENAI_API_KEY": "x"}), "x")

    def test_a_lookalike_host_is_not_kiste(self):
        self.assertFalse(credentials.is_kiste("https://tu-chemnitz.de.evil.example/v1"))
        self.assertFalse(credentials.is_kiste("https://nottu-chemnitz.de/v1"))
        self.assertTrue(credentials.is_kiste(KISTE))

    def test_nothing_configured_gives_an_empty_key(self):
        self.assertEqual(credentials.api_key_for(SAIA, {}), "")


class RunLogLookup(unittest.TestCase):
    """The model-list request in the run log must carry the same key the model calls use."""

    def start(self, base_url, env):
        sent = []

        def fake_urlopen(request, timeout=0):
            sent.append(dict(request.header_items()))
            return io.BytesIO(json.dumps({"data": [{"id": "M", "created": 1}]}).encode())

        with tempfile.TemporaryDirectory() as results, \
                mock.patch.dict(os.environ, dict(env, OPENAI_BASE_URL=base_url, OPENAI_MODEL="M"), clear=True), \
                mock.patch.object(rl.urllib.request, "urlopen", fake_urlopen):
            rl.start_session(results, "t", 1, [])
            with open(os.path.join(results, "t.sessions.jsonl"), encoding="utf-8") as f:
                text = f.read()
        return sent, text

    def test_kiste_lookup_uses_the_kiste_token_not_the_openai_key(self):
        sent, text = self.start(KISTE, BOTH)
        self.assertEqual(sent[0]["Authorization"], "Bearer kiste-fake")
        self.assertNotIn("sk-openai-fake", text)

    def test_other_host_lookup_never_sends_the_kiste_token(self):
        sent, text = self.start(SAIA, BOTH)
        self.assertEqual(sent[0]["Authorization"], "Bearer sk-openai-fake")
        self.assertNotIn("kiste-fake", text)

    def test_no_key_means_no_authorization_header(self):
        sent, _ = self.start(SAIA, {"KISTE_API_TOKEN": "kiste-fake"})
        self.assertNotIn("Authorization", sent[0])

    def test_no_key_value_reaches_the_session_log(self):
        _, text = self.start(KISTE, BOTH)
        for secret in ("kiste-fake", "sk-openai-fake"):
            self.assertNotIn(secret, text)


if __name__ == "__main__":
    unittest.main()
