"""Task identity, sampling coverage and independent alert lifetimes."""

from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from notifications import Event
from ops.engine import State
from ops.views import origin
from tasks import history
from telemetry import disk_condition
from training.service import Service


class LedgerTests(unittest.TestCase):
    def setUp(self):
        self.engine = Mock()
        self.engine.w.log_key.return_value = "server-a"
        self.item = dict(
            boot="boot",
            uid=101,
            pid=450,
            start=999,
            mode="nohup",
            receipt="f" * 64,
            name="python",
            script="/tmp/test.py",
            cwd="/tmp",
            running=True,
            since=10,
        )
        self.node = SimpleNamespace(active=True, launches=[self.item])

    def test_restored_records_never_grant_automation(self):
        self.item.update(
            args=["private"], token="secret", auto_allowed=True, allowed_rules=["A"]
        )
        history.persist(self.engine, self.node)
        key, data = self.engine.save.call_args.args
        self.assertEqual(key, "jobs/server-a")
        self.assertFalse(
            {"args", "token", "auto_allowed", "allowed_rules"} & data[0].keys()
        )
        self.node.launches = []
        self.engine.load.return_value = data
        history.restore(self.engine, self.node)
        self.assertEqual(self.node.launches, data)
        self.engine.w.log_key.return_value = "server-b"
        self.engine.load.return_value = []
        history.restore(self.engine, self.node)
        self.assertFalse(self.node.launches)

    def test_one_group_does_not_duplicate_its_record(self):
        record = self.item
        group = dict(
            record,
            key="job",
            managed=True,
            children=[record],
            origin="nohup",
            elapsed=65,
        )
        self.assertEqual(len(history.combined(self.node, [group])), 1)
        self.assertEqual(history.duration(group), "01:05:00")
        self.assertEqual(origin({"origin": "unknown"}), "-")
        self.assertEqual(origin({"origin": "tmux", "evidence": "tty"}), "-")
        for k, v in (("start", 998), ("uid", 103), ("boot", "other")):
            rows = history.combined(self.node, [dict(group, **{k: v})])
            self.assertEqual(len(rows), 2)
            self.assertIsNone(rows[0].get("record"))
            self.assertEqual(rows[1]["status"], "待核实")

    def test_incomplete_samples_cannot_end_or_reassign_a_job(self):
        state = State("server-a", sample_started=20)
        state.frame = dict(
            boot="boot", complete=True, stamp=40, rows=[dict(self.item, start=1000)]
        )
        for complete in (True, False, True):
            state.frame["complete"] = complete
            history.reconcile(self.engine, self.node, state)
            self.assertTrue(self.item["running"])
        history.reconcile(self.engine, self.node, state)
        self.assertFalse(self.item["running"])
        self.engine.save.assert_called_once()

    def test_english_filters(self):
        from english import MESSAGES

        for key in ("全部任务", "使用 GPU", "本软件启动", "外部发现", "历史记录"):
            self.assertTrue(MESSAGES[key].isascii())

    def test_memory_bounds(self):
        state = State("server-a", sample_started=20)
        state.frame = dict(boot="boot", complete=True, stamp=40, rows=[self.item])
        state.groups = {"job": [dict(key=i, rss=i, script="s.py") for i in range(140)]}
        for i in range(125):
            state.frame["stamp"] += 1
            history.reconcile(self.engine, self.node, state)
        self.assertEqual(len(state.job_traces), 128)
        self.assertEqual(len(state.job_traces[139]), 120)
        state.forget()
        self.assertFalse(state.job_traces)


class AlertTests(unittest.TestCase):
    def test_all_minimum_and_zero(self):
        disks = [("/", 0, 2**36), ("/data", 5 * 2**30, 2**36)]
        self.assertFalse(disk_condition(disks, True, 5, 0)[0])
        self.assertTrue(disk_condition(disks, True, 5, 1)[0])
        self.assertFalse(disk_condition(disks, True, 6, 3)[0])
        self.assertTrue(disk_condition(disks, True, 6, 0)[0])
        self.assertIsNone(disk_condition(disks, False, 6, 0)[0])
        self.assertIsNone(disk_condition([], True, 6, 0)[0])
        self.assertTrue(disk_condition(disks, True, 0, 1)[0])
        self.assertFalse(disk_condition([("/", 1, 2**36)], True, 0, 0)[0])

    @patch("training.service.notify")
    def test_only_alert_once_until_recovery(self, notify):
        service = Service.__new__(Service)
        service.w = Mock()
        service.prefs = Mock()
        service.prefs.value.side_effect = lambda key, default, **_: default
        service.resource = {}
        node = Mock()
        node.host.disks = [("/", 0, 100), ("/data", 0, 100)]
        for complete in [True, True, False, True, True]:
            node.host.disk_complete = complete
            service.check_storage(node)
        notify.assert_not_called()
        for complete in [True, True, False, True, True, True]:
            node.host.disk_complete = complete
            service.check_storage(node)
        notify.assert_called_once()
        self.assertEqual(notify.call_args.args[2], Event.DISK)
        node.host.disks = [("/", 0, 100), ("/data", 2**34, 2**35)]
        service.check_storage(node)
        node.host.disks = [("/", 0, 100), ("/data", 0, 2**35)]
        for _ in range(3):
            service.check_storage(node)
        self.assertEqual(notify.call_count, 2)
