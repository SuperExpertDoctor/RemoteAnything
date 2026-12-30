"""Policy decisions are bound to fresh incidents, local consent and a single launch."""

import json
import os
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from PySide6.QtCore import QObject, QSettings
from PySide6.QtWidgets import QApplication

from ops import ai, domain as d, store
from ops.engine import Engine, State


def response(action="observe", risk="low", confidence=95, **more):
    return json.dumps(
        dict(
            summary="内存超过配置值",
            evidence="40 GiB",
            uncertainty="尚无原因",
            suggestion="继续观察",
            action=action,
            risk=risk,
            confidence=confidence,
            **more,
        )
    )


class Decisions(unittest.TestCase):
    def test_required_fields_duplicates_unknown_enums_and_untrusted_text(self):
        for bad in (
            response(command="stop"),
            response("kill"),
            response(confidence=True),
            response(confidence=101),
            response(risk="other"),
            response().replace("95", "NaN"),
            response()[:-1] + ',"risk":"high"}',
            response().replace("40 GiB", "<img src='danger'>"),
            response().replace("40 GiB", "Bearer secret"),
            response().replace("40 GiB", "x" * 600),
            "[]",
            "text",
            "{}",
        ):
            with self.subTest(bad=bad[:50]), self.assertRaises(ValueError):
                ai.decision(bad)
        self.assertEqual(ai.decision(response()).confidence, 95)

    def test_routes_require_local_permission_and_full_evidence(self):
        e = {"rules": [d.rule(action="triage")]}
        for mode in ("manual", "assisted", "autonomous"):

            def route(*args, eligible=False):
                return ai.route(mode, ai.decision(response(*args)), e, eligible)

            self.assertEqual(route("review"), "review")
            self.assertEqual(route("observe", "low", 45), "review")
            self.assertEqual(route("observe", "high"), "review")
            self.assertEqual(route("request_exit", "high"), "review")
            self.assertEqual(
                route("notify"), "review" if mode == "manual" else "notify"
            )
            self.assertEqual(
                route("observe", "medium"),
                "observe" if mode == "autonomous" else "review",
            )
            e["rules"][0]["action"] = "review"
            self.assertEqual(route("observe"), "review")
            e["rules"][0]["action"] = "stop"
            self.assertEqual(route("request_exit", "high", 86, eligible=True), "review")
            self.assertEqual(
                route("request_exit", "high", 95, eligible=True),
                "request_exit" if mode == "autonomous" else "review",
            )
            e["rules"][0]["action"] = "triage"

    def test_role_and_data_are_separate_no_secrets_or_identifiers(self):
        r = d.rule("private", action="stop")
        event = dict(
            scope="job",
            stamp=59,
            since=10,
            task="private",
            server="private",
            rules=[r],
            data={"rss": 40, "password": "private"},
        )
        cfg = dict(
            api_url="https://example.test", model="m", api_key="temporary", timeout=10
        )
        with patch.object(
            ai,
            "request",
            return_value={"choices": [{"message": {"content": response()}}]},
        ) as send:
            ai.invoke(
                cfg, ai.prompt(event, "只比较第一个窗口", "assisted"), threading.Event()
            )
        body = send.call_args.args[4]
        messages = body["messages"]
        self.assertEqual([x["role"] for x in messages], ["system", "user"])
        self.assertNotIn("private", str(messages))
        self.assertNotIn("只比较第一个窗口", messages[0]["content"])
        self.assertNotIn(
            "request_exit", json.loads(messages[1]["content"])["allowed_actions"]
        )
        self.assertIn("confidence", messages[0]["content"])
        with self.assertRaises(ValueError):
            ai.prompt(event, "sk-1234567890")
        event["data"]["rss"] = "private"
        with self.assertRaises(ValueError):
            ai.prompt(event)

    def test_draft_ignores_no_actions_and_disallows_wrong_shape(self):
        raw = dict(name="test", scope="job", hold=10, conditions=[["rss", ">", 12]])
        rule = ai.parse_draft(json.dumps(raw))
        self.assertFalse(rule["enabled"])
        self.assertEqual(rule["action"], "review")
        for fields in (
            dict(action="stop"),
            dict(enabled=True),
            dict(hold=True),
            dict(conditions=[["rss", ">", True]]),
            dict(name={"x": 1}),
        ):
            with self.assertRaises(ValueError):
                ai.parse_draft(json.dumps(dict(raw, **fields)))


class Workflow(unittest.TestCase):
    def setUp(self):
        from app import application

        self.app = QApplication.instance() or application()
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.w = QObject()
        self.w.preferences = QSettings(
            str(Path(self.tmp.name) / "prefs.ini"), QSettings.IniFormat
        )
        self.w.page = 0
        self.w.log_key = lambda _: "isolated"
        self.w.log = lambda *args: None
        self.node = n = QObject()
        n.generation = 1
        n.active = True
        n.conn = SimpleNamespace(transport=object())
        self.w.nodes = [n]
        self.engine = eng = Engine(self.w, self.tmp.name)
        self.addCleanup(self.close)
        self.state = eng.states[n] = State("isolated", generation=1)
        self.state.frame = dict(complete=True, boot="b")
        self.r = dict(d.rule(hold=5, action="stop"), enabled=True, grace=15)
        eng.rules = [self.r]
        self.group = dict(
            key="job",
            pid=6,
            start=107,
            uid=200,
            boot="b",
            managed=True,
            foreign=False,
            member="person",
            rss=40960,
            name="work",
        )
        n.launches = [
            dict(
                self.group,
                running=True,
                token="sensitive",
                auto_allowed=True,
                allowed_rules=[(self.r["id"], 1)],
            )
        ]
        self.state.last = {"p": self.group}
        eng.verified = True
        eng.session_key = "temporary"
        eng.expires = time.monotonic() + 300
        eng.config.update(
            ai=True, model="m", api_url="https://example.test", review_mode="autonomous"
        )
        self.clock = time.time()
        for mod, name in (
            ("ops.engine.remote", "remote"),
            ("ops.engine.notify", "notifications"),
            ("ops.engine.operation_failed", "failed"),
            ("ops.engine.ai.invoke", "invoke"),
            ("ops.engine.Engine.collect", "collect"),
        ):
            p = patch(mod)
            setattr(self, name, p.start())
            self.addCleanup(p.stop)
        self.remote.return_value = ["已退出"]
        self.invoke.return_value = response("request_exit", "high")

    def close(self):
        self.engine.shutdown()
        self.w.preferences.sync()
        self.w.deleteLater()
        self.node.deleteLater()
        self.app.processEvents()

    def drain(self):
        end = time.monotonic() + 4
        while time.monotonic() < end:
            self.engine.drain()
            if not self.engine.busy:
                return
            time.sleep(0.005)
        self.fail(str(self.engine.busy))

    def sample(self, t, groups=None, drain=True):
        self.state.touched = time.time()
        self.engine.evaluate(
            self.node,
            self.state,
            {"job": groups if groups is not None else [self.group]},
            self.clock + t,
            5,
        )
        if drain:
            self.drain()

    def events(self):
        return store.investigate(self.engine.db(self.node))[0]

    def start(self):
        self.sample(-5)
        self.sample(0)
        return self.events()[0]["id"]

    def progress(self):
        for t in (5, 10, 15, 20, 25):
            self.sample(t)

    def test_no_automatic_requests_or_stops_in_manual_mode(self):
        self.engine.configure(review_mode="manual")
        self.start()
        self.progress()
        self.invoke.assert_not_called()
        self.remote.assert_not_called()
        row = self.events()[0]
        self.assertEqual(row["status"], "待复核")
        self.engine.analyse(self.node, row)
        self.drain()
        self.assertIn("40 GiB", self.events()[0]["analysis"])
        self.assertFalse(self.state.pending)

    def test_assisted_handles_all_low_risk_events_then_escalates_exit(self):
        self.engine.configure(review_mode="assisted")
        self.r["action"] = "triage"
        self.invoke.side_effect = [
            response(),
            response("notify"),
            response("review", "high"),
        ]
        groups = [dict(self.group, key=str(k), pid=k) for k in range(3)]
        for t in (-5, 0):
            self.sample(t, groups)
        self.assertEqual(self.invoke.call_count, 3)
        self.assertEqual(
            sorted(r["status"] for r in self.events()), ["已复核", "已复核", "待复核"]
        )
        self.assertTrue(all(r["analysis"] for r in self.events()))
        self.remote.assert_not_called()

    def test_automatic_grace_and_one_shot_claim(self):
        rid = self.start()
        self.assertIn(rid, self.state.pending)
        self.assertEqual(self.events()[0]["status"], "等待退出")
        self.remote.assert_not_called()
        self.progress()
        self.remote.assert_called_once()
        self.assertEqual(self.remote.call_args.args[1], "end")
        self.assertEqual(self.events()[0]["status"], "已结束")
        self.assertNotIn("sensitive", str(self.events()))

    def test_mode_change_revokes_grace_even_when_changed_back(self):
        rid = self.start()
        self.engine.configure(review_mode="assisted")
        self.engine.configure(review_mode="autonomous")
        self.progress()
        self.assertNotIn(rid, self.state.pending)
        self.remote.assert_not_called()
        self.assertEqual(self.events()[0]["status"], "待复核")

    def test_token_replacement_invalidates_authorisation(self):
        self.start()
        self.node.launches[0]["token"] = "different"
        self.progress()
        self.remote.assert_not_called()
        self.assertNotEqual(self.events()[0]["status"], "等待退出")

    def test_malformed_result_is_audited_and_preserves_review(self):
        self.invoke.return_value = response(command="evil")
        rid = self.start()
        self.progress()
        self.remote.assert_not_called()
        self.assertEqual(self.events()[0]["status"], "待复核")
        self.assertTrue(self.failed.called)
        self.assertIn(
            "AI 分析未完成", str(store.case_log(self.engine.db(self.node), rid))
        )

    def test_resolved_while_waiting_never_overwrites_recovery(self):
        started, ready = threading.Event(), threading.Event()

        def slow(*args):
            started.set()
            ready.wait(2)
            return response("request_exit", "high")

        self.invoke.side_effect = slow
        self.sample(-5)
        self.sample(0, drain=False)
        for _ in range(150):
            self.engine.drain()
            if started.wait(0.005):
                break
        self.assertTrue(started.is_set())
        self.sample(5, [], False)
        ready.set()
        self.drain()
        self.assertEqual(self.events()[0]["status"], "已恢复")
        self.assertFalse(self.state.pending)
        self.remote.assert_not_called()

    def test_unapproved_rule_never_contacts_provider(self):
        self.r["ai"] = False
        self.start()
        self.progress()
        self.engine.analyse(self.node, self.events()[0])
        self.drain()
        self.invoke.assert_not_called()
        self.remote.assert_not_called()

    def test_assisted_cannot_stop_and_missing_manual_optin_cannot_stop(self):
        self.engine.configure(review_mode="assisted")
        self.start()
        self.progress()
        self.assertEqual(self.events()[0]["status"], "待复核")
        self.remote.assert_not_called()

    def test_user_cancellation_wins_during_grace(self):
        rid = self.start()
        self.state.policy.cancelled.add(rid)
        self.progress()
        self.remote.assert_not_called()

    def test_lost_eligibility_and_manual_requirement_hold(self):
        self.node.launches[0]["allowed_rules"] = []
        self.start()
        self.progress()
        self.assertEqual(self.events()[0]["status"], "待复核")
        self.assertNotIn(
            "request_exit", json.loads(self.invoke.call_args.args[1])["allowed_actions"]
        )
        self.remote.assert_not_called()

    def test_switch_interrupts_inflight_and_logs_cancellation(self):
        started = threading.Event()
        cancelled = threading.Event()

        def wait_for_gate(_config, _prompt, token):
            started.set()
            if token.wait(2):
                cancelled.set()
            return response("request_exit", "high")

        self.invoke.side_effect = wait_for_gate
        self.sample(-5)
        self.sample(0, drain=False)
        for _ in range(160):
            self.engine.drain()
            if started.wait(0.005):
                break
        self.assertTrue(started.is_set())
        self.engine.configure(review_mode="manual")
        self.drain()
        self.assertTrue(cancelled.is_set())
        self.assertFalse(self.engine.triage.items)
        event = self.events()[0]
        self.assertEqual(event["status"], "待复核")
        self.assertFalse(event["analysis"])
        self.assertIn(
            "取消分析", str(store.case_log(self.engine.db(self.node), event["id"]))
        )
        self.remote.assert_not_called()

    def test_backlog_is_bounded_and_budget_excess_leaves_no_approvals(self):
        self.engine.configure(budget=1)
        self.r["action"] = "triage"
        self.invoke.return_value = response()
        jobs = [dict(self.group, key=str(k), pid=1000 + k) for k in range(38)]
        self.sample(-5, jobs)
        self.sample(0, jobs)
        self.assertFalse(self.engine.triage.items)
        self.assertFalse(self.state.pending)
        self.invoke.assert_called_once()
        self.assertFalse(self.remote.called)
        self.assertTrue(self.failed.called)
        self.assertEqual(self.failed.call_count, 1)
        self.assertEqual(len(self.events()), 38)
        self.assertEqual(sum(x["status"] == "待复核" for x in self.events()), 37)

    def test_user_handled_while_request_inflight(self):
        started, ready = threading.Event(), threading.Event()

        def slow(*args):
            started.set()
            ready.wait(3)
            return response("request_exit", "high")

        self.invoke.side_effect = slow
        self.sample(-5)
        self.sample(0, drain=False)
        for _ in range(160):
            self.engine.drain()
            if started.wait(0.005):
                break
        self.assertTrue(started.is_set())
        original = self.events()[0]
        self.assertTrue(
            store.mark_reviewed(self.engine.db(self.node), original, "human")
        )
        ready.set()
        self.drain()
        self.progress()
        self.assertEqual(self.events()[0]["status"], "已复核")
        self.assertFalse(self.state.pending)
        self.remote.assert_not_called()
