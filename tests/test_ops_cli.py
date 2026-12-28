"""Keep startup probes local and verify network/model gating independently of user CLIs."""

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

    def test_discovery_then_independent_provider_tests(self):
        eng = self.engine
        calls = []

        def cli(cfg, question, cancel, version=False):
            calls.append((cfg["provider"], version))
            if version:
                return "fixture 1.0"
            return "unexpected" if cfg["provider"] == "gemini" else "RA_OK"

        with (
            patch.object(ai, "invoke", cli),
            patch.object(ai, "network", return_value="service.invalid") as network,
            patch.object(ai, "executable", side_effect=lambda c: sys.executable),
        ):
            self.wait(lambda: len(eng.cli_state) == len(ai.PROVIDERS))
            self.assertTrue(all(v["stage"] == "待测试" for v in eng.cli_state.values()))
            network.assert_not_called()
            self.assertTrue(calls and all(local for _, local in calls))
            self.assertFalse(eng.config["ai"])
            for k in ai.PROVIDERS:
                eng.test_provider(k)
                eng.test_provider(k)
            self.wait()
            self.assertEqual(network.call_count, len(ai.PROVIDERS))
            self.assertFalse(eng.cli_state["gemini"]["ok"])
            self.assertTrue(eng.cli_state["codex"]["ok"])
            self.assertFalse(eng.config["ai"])

    def test_disabled_or_offline_means_no_analysis(self):
        eng = self.engine
        received, errors = [], []
        with (
            patch.object(ai, "invoke", return_value="cli 1") as invoke,
            patch.object(ai, "network", side_effect=ValueError("offline")),
        ):
            eng.run_ai("payload", received.append, errors.append)
            self.assertEqual(len(errors), 1)
            invoke.assert_not_called()
            eng.configure(ai=True)
            eng.run_ai("payload", received.append, errors.append)
            self.wait()
            self.assertEqual(errors[-1], "offline")
            self.assertFalse(received)
            self.assertEqual(invoke.call_count, 1)
            self.assertTrue(invoke.call_args.args[3])

    def test_switch_off_discards_inflight_answer(self):
        eng = self.engine
        received = []
        started = threading.Event()

        def request(cfg, question, cancel):
            started.set()
            cancel.wait(3)
            return "late"

        with patch.object(ai, "invoke", request):
            eng.configure(ai=True)
            eng.expires = time.monotonic() + 120
            eng.run_ai("sample", received.append, received.append)
            self.assertTrue(started.wait(1))
            eng.configure(ai=False)
            self.wait()
            self.assertFalse(received)
            self.assertEqual(eng.expires, 0)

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

    def test_discovery_ignores_working_directory(self):
        with (
            patch.object(
                os, "get_exec_path", return_value=[str(Path.cwd()), "", "relative"]
            ),
            self.assertRaises(ValueError),
        ):
            ai.executable(dict(d.DEFAULTS, provider="codex"))
