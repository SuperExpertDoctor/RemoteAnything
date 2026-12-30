"""Exercise connection testing, migration and advisory safeguards without credentials."""

import json
import os
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from PySide6.QtCore import QObject, QSettings
from PySide6.QtWidgets import QApplication

from ops import ai
from ops import domain as d
from ops.engine import Engine


class ProviderTests(unittest.TestCase):
    def setUp(self):
        self.app = QApplication.instance() or QApplication([])
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.w = QObject()
        self.w.preferences = QSettings(
            str(Path(self.tmp.name) / "prefs.ini"), QSettings.IniFormat
        )
        self.engine = Engine(self.w, self.tmp.name)
        self.addCleanup(self.close)

    def close(self):
        self.engine.shutdown()
        self.w.preferences.sync()
        self.w.deleteLater()
        self.app.processEvents()

    def wait(self, condition=lambda: True):
        end = time.monotonic() + 7
        while time.monotonic() < end:
            self.app.processEvents()
            self.engine.drain()
            if condition() and not self.engine.busy:
                return
            time.sleep(0.01)
        self.fail(f"Unfinished work: {self.engine.busy}")

    def test_migration_disables_cli_and_offline_traffic(self):
        eng = self.engine
        eng.save(
            "config", dict(ai=True, provider="codex", binary="ignored", ai_popup=True)
        )
        after = Engine(self.w, self.tmp.name)
        try:
            self.assertFalse(after.config["ai"])
            self.assertNotIn("provider", after.config)
            self.assertFalse(after.config["ai_popup"])
            self.assertFalse(after.busy)
            with self.assertRaises(ValueError):
                after.configure(ai=True)
        finally:
            after.shutdown()

    def test_address_and_headers(self):
        self.assertEqual(
            ai.endpoint("https://a.example/v1/"),
            "https://a.example/v1/chat/completions",
        )
        self.assertEqual(
            ai.endpoint("https://a.example/chat/completions"),
            "https://a.example/chat/completions",
        )
        for url in [
            "http://a.example",
            "https://key@invalid",
            "https://a/../v1",
            "https://a:70000",
            "https://a/?k=x",
            "https://a/#x",
        ]:
            with self.assertRaises(ValueError):
                ai.endpoint(url)
        with self.assertRaises(ValueError):
            ai.request("https://a.test/v1", "bad\nheader", threading.Event(), 3)

    def test_model_discovery_and_no_key_in_preferences(self):
        eng = self.engine
        received, errors = [], []
        answer = {"choices": [{"message": {"content": "RA_OK"}}]}
        with patch.object(
            ai,
            "request",
            side_effect=[{"data": [{"id": "embedding"}, {"id": "chat-a"}]}, answer],
        ) as send:
            eng.test_api(
                "https://api.invalid/v1",
                "",
                "demo-key",
                False,
                lambda *v: received.append(v),
                errors.append,
            )
            self.wait()
            self.assertEqual(received[0][0], "chat-a")
            self.assertEqual(send.call_count, 2)
            self.assertTrue(send.call_args_list[0].args[0].endswith("/models"))
            self.assertEqual(send.call_args_list[1].args[4]["model"], "chat-a")
            self.assertFalse(eng.config["ai"])
            self.assertTrue(eng.verified)
            self.assertNotIn("demo-key", str(eng.load("config", {})))
            eng.test_api(
                "https://different.invalid/v1",
                "model",
                "",
                False,
                self.fail,
                errors.append,
            )
            self.wait()
            self.assertEqual(errors, ["请填写 API Key"])
            self.assertEqual(send.call_count, 2)
            self.assertFalse(eng.verified)

    def test_credential_cannot_leak_via_model_name_or_url(self):
        config = dict(
            api_key="test-only", model="demo", api_url="https://api.example/v1"
        )
        with patch.object(ai, "request") as send:
            for kw in [
                dict(model="test-only"),
                dict(api_url="https://api.example/test-only"),
            ]:
                with self.assertRaises(ValueError):
                    ai.preflight(dict(config, **kw), threading.Event())
            send.assert_not_called()

    def test_disabled_or_offline_means_no_analysis(self):
        eng = self.engine
        results, errors = [], []
        with patch.object(ai, "invoke", side_effect=ValueError("offline")) as invoke:
            eng.run_ai("payload", results.append, errors.append)
            self.assertEqual(len(errors), 1)
            invoke.assert_not_called()
            eng.test_api(
                "https://api.invalid/v1",
                "chat",
                "demo-key",
                False,
                self.fail,
                errors.append,
            )
            self.wait()
            self.assertEqual(errors[-1], "offline")
            self.assertFalse(eng.config["ai"])
            self.assertFalse(results)
            self.assertEqual(invoke.call_count, 1)
            self.assertNotIn("payload", invoke.call_args.args)

    def test_key_binding_and_inflight_cancel(self):
        eng = self.engine
        received = []
        started = threading.Event()

        def request(cfg, question, cancel):
            started.set()
            cancel.wait(3)
            return "late"

        with patch.object(ai, "invoke", return_value="RA_OK"):
            eng.test_api(
                "https://api.invalid",
                "chat",
                "demo-key",
                False,
                lambda *a: None,
                self.fail,
            )
            self.wait()
        with patch.object(ai, "invoke", request):
            eng.configure(ai=True)
            eng.expires = time.monotonic() + 120
            eng.run_ai("sample", received.append, received.append)
            self.assertTrue(started.wait(1))
            eng.configure(ai=False)
            self.wait()
            self.assertFalse(received)
            self.assertEqual(eng.expires, 0)

    def test_fragmented_response_can_pause_or_cancel_without_retaining_socket(self):
        import http.client
        import io

        cancel = threading.Event()
        wire = io.BytesIO()

        class Slow:
            pieces = [
                b"HTTP/1.1 200 OK\r\n",
                None,
                b"Content-Length: 5\r\n\r\n",
                b"he",
                None,
                b"llo",
            ]

            def makefile(self, *args, **kwargs):
                return wire

            def settimeout(self, value):
                self.timeout = value

            def recv_into(self, target):
                chunk = self.pieces.pop(0)
                if chunk is None:
                    raise TimeoutError()
                target[: len(chunk)] = chunk
                return len(chunk)

        sock = Slow()
        with http.client.HTTPResponse(
            ai.ReplyStream(sock, cancel, time.monotonic() + 4)
        ) as reply:
            reply.begin()
            self.assertEqual(reply.read(), b"hello")
            self.assertLessEqual(sock.timeout, 0.25)
        self.assertTrue(wire.closed)
        wire = io.BytesIO()
        with ai.ReplyStream(sock, cancel, time.monotonic() + 4) as stream:
            cancel.set()
            with self.assertRaisesRegex(ValueError, "取消"):
                stream.readinto(bytearray(16))
            cancel.clear()
        self.assertTrue(wire.closed)
        wire = io.BytesIO()
        with ai.ReplyStream(sock, cancel, time.monotonic() - 1) as stream:
            with self.assertRaises(TimeoutError):
                stream.readinto(bytearray(16))
        self.assertTrue(wire.closed)

    def test_limits_and_no_redirect(self):
        with patch.object(ai.http.client, "HTTPSConnection") as cls:
            conn = cls.return_value
            response = conn.getresponse.return_value.__enter__.return_value
            for status in [301, 307, 401, 429]:
                response.status = status
                with self.assertRaises(ValueError) as error:
                    ai.request(
                        "https://api.invalid/models", "mock-key", threading.Event(), 3
                    )
                self.assertNotIn("mock-key", str(error.exception))
                self.assertEqual(conn.request.call_count, 1)
                conn.reset_mock()
            response.status = 200
            response.read.return_value = b"a" * (ai.MAX_REPLY + 1)
            with self.assertRaises(ValueError):
                ai.request(
                    "https://api.invalid/models", "mock-key", threading.Event(), 3
                )

    def test_advisor_schema_and_minimum_evidence(self):
        rule = d.rule("private-rule")
        e = {
            "task": "private-job",
            "member": "private-owner",
            "cwd": "/private/data",
            "scope": "job",
            "stamp": 42,
            "since": 12,
            "rules": [rule],
            "data": {"rss": 44, "other": "private-field"},
        }
        prompt = ai.prompt(e)
        self.assertNotIn("private", prompt)
        self.assertIn("30", prompt)
        answer = {
            "summary": "a",
            "evidence": "b",
            "uncertainty": "c",
            "suggestion": "d",
            "action": "review",
        }
        self.assertEqual(len(ai.parse(json.dumps(answer)).splitlines()), 4)
        with self.assertRaises(ValueError):
            ai.parse(json.dumps(dict(answer, action="kill")))
