"""Directory process dialog, startup choice, cancellation and tunnel ownership."""

import os
import threading
import unittest
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtWidgets import QApplication, QCheckBox, QDialog, QPushButton, QWidget

from app import Node, application
from fleet import Board, Server, Task
from i18n import tr
from training.related_dialog import RelatedDialog, show_related


def snapshot():
    common = dict(
        uid=1000, user="train", boot="abc", start=12, since=1, directory=[1, 2]
    )
    rows = [
        dict(
            common,
            pid=101,
            name="tensorboard",
            kind="board",
            port=6006,
            configured=6006,
        ),
        dict(
            common,
            pid=102,
            name="tensorboard",
            kind="board",
            port=7007,
            configured=7007,
        ),
        dict(
            common,
            pid=103,
            name="python",
            kind="writer",
            script="train.py",
            modified=9,
            files=["events.out.tfevents.test"],
            rss=12,
            cpu=1.0,
            cwd="/work",
        ),
    ]
    return dict(rows=rows, path="/logs", now=10, partial=False)


def node():
    n = Node(
        Server("Lab", "server", "train", boards=[Board("Run", 0, 0, logdir="/logs")])
    )
    n.state = "在线"
    n.conn = Mock()
    return n


class RelatedDialogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or application()

    def setUp(self):
        self.w = QWidget()
        self.w.tb_owner = "test"
        self.w.closing = False
        self.w.log = self.w.start_job = Mock()
        self.n = node()
        self.j = self.n.jobs[0]
        self.j.worker = Task(
            self.n.conn.transport, self.n.server.config(self.j.board), Mock()
        )
        self.choice = threading.Event()
        self.choice.choice = None
        self.d = RelatedDialog(self.w, self.n, self.j, self.choice)
        self.d.open()
        self.d.populate(snapshot())
        self.app.processEvents()

    def tearDown(self):
        self.w.close()
        self.w.deleteLater()
        self.app.processEvents()

    def test_no_default_termination_and_reuse_second(self):
        self.assertFalse(self.d.stop.isEnabled())
        self.assertFalse(self.d.selected())
        self.d.links[1].click()
        self.assertTrue(self.choice.is_set())
        self.assertEqual(self.choice.choice["pid"], 102)

    def test_disconnect_cancels_waiting_worker(self):
        self.n.generation += 1
        self.d.poll()
        self.assertTrue(self.choice.is_set())
        self.assertIsNone(self.choice.choice)

    def test_manual_menu_uses_selected_service_without_editing_board(self):
        self.d.reject()
        self.j.worker = None
        d = RelatedDialog(self.w, self.n, self.j)
        d.populate(snapshot())
        d.links[1].click()
        self.w.start_job.assert_called_once_with(
            self.n, self.j, reuse=snapshot()["rows"][1]
        )
        self.assertEqual(self.j.board.mode, "launch")

    def test_cancel_and_multi_select_require_explicit_writer_ack(self):
        for i in (0, 2):
            self.d.checks[i][0].click()
        self.assertFalse(any(b.isEnabled() for b in self.d.links))
        self.assertTrue(self.d.force.isHidden())
        with patch.object(self.d, "run") as run:
            self.d.stop.click()
            dialog = self.d.findChild(QDialog)
            yes = next(
                b
                for b in dialog.findChildren(QPushButton)
                if b.text() == tr("确认结束")
            )
            self.assertFalse(yes.isEnabled())
            dialog.findChild(QCheckBox).click()
            self.assertTrue(yes.isEnabled())
            dialog.reject()
            run.assert_not_called()
            self.d.stop.click()
            dialog = self.d.findChildren(QDialog)[-1]
            dialog.findChild(QCheckBox).click()
            next(
                b
                for b in dialog.findChildren(QPushButton)
                if b.text() == tr("确认结束")
            ).click()
            run.assert_called_once_with("stop", self.d.selected(), False)

    def test_only_pending_items_are_eligible_for_force(self):
        with (
            patch.object(self.d, "scan"),
            patch("training.related_dialog.operation_failed") as failed,
        ):
            self.d.stopped(
                self.d.rows[:2],
                [dict(pid=101, state="已退出"), dict(pid=102, state="仍在运行")],
            )
        failed.assert_called_once()
        self.d.populate(snapshot())
        self.d.checks[1][0].click()
        self.assertTrue(self.d.force.isVisible())
        self.d.checks[2][0].click()
        self.assertFalse(self.d.force.isVisible())

    def test_stop_current_service_and_refresh(self):
        worker = self.j.worker
        worker.pid, worker.birth = 101, "12"

        def run(*args, **kwargs):
            if args[2] == "stop":
                self.assertTrue(worker.related_stop.is_set())
                return [dict(pid=101, state="已退出")]
            return dict(snapshot(), rows=[])

        with (
            patch("training.related_dialog.request", run),
            patch("training.related_dialog.background", lambda f: f()),
        ):
            self.d.run("stop", self.d.rows[:1])
            self.assertTrue(worker.stop.is_set())
            self.assertFalse(worker.terminate)
            self.assertFalse(worker.related_stop.is_set())

    def test_serial_batch_prompts(self):
        with patch.object(RelatedDialog, "scan"):
            first = threading.Event()
            second = threading.Event()
            show_related(self.w, self.n, self.j, first)
            show_related(self.w, self.n, self.j, second)
            self.w.related_dialog.reject()
            self.assertTrue(first.is_set())
            self.assertFalse(second.is_set())
            self.w.related_dialog.reject()
            self.assertTrue(second.is_set())
            self.assertIsNone(self.w.related_dialog)

    def test_start_only_when_remaining_writers_are_unchecked(self):
        self.d.populate(dict(snapshot(), rows=self.d.rows[2:]))
        self.assertTrue(self.d.retry.isVisible())
        self.d.checks[0][0].click()
        self.assertFalse(self.d.retry.isEnabled())
        self.d.checks[0][0].click()
        self.d.retry.click()
        self.assertEqual(self.choice.choice, "retry")
        self.assertTrue(self.choice.is_set())


class RelatedTaskTests(unittest.TestCase):
    def run_task(self, choice, valid=True, scan=None, port=0):
        n = node()
        out = []

        def emit(kind, val):
            out.append(kind)
            if kind == "external":
                val.choice = choice
                val.set()
            if kind == "ready":
                task.stop.set()

        from dataclasses import replace

        cfg = replace(
            n.server.config(n.jobs[0].board), related_popup=scan is None, remote=port
        )
        task = Task(n.conn.transport, cfg, emit)
        channel = Mock()
        channel.exit_status_ready.return_value = True
        channel.recv_exit_status.return_value = 0
        tunnel = Mock()
        tunnel.server_address = ("127.0.0.1", 16009)
        tunnel.denied.is_set.return_value = False
        tunnel.ready.return_value = True
        with (
            patch("fleet.bind", return_value=tunnel),
            patch("fleet.background"),
            patch("fleet.stop_instance") as terminate,
            patch.object(task, "launch", return_value=channel),
            patch(
                "fleet.read_available",
                side_effect=[
                    b"RA_EXTERNAL 6006\n",
                    b"",
                    b'RA_MANAGED {"pid":23,"birth":"42","port":6008}\nRA_STARTED 6008\n',
                    b"",
                ],
            ),
            patch(
                "boards.related.request",
                side_effect=lambda t, f, action, **kw: (
                    scan if action == "services" else valid
                ),
            ),
        ):
            task.run()
        terminate.assert_not_called()
        tunnel.server_close.assert_called_once()
        return task, out

    def test_bundled_wire_program_is_executable(self):
        from boards.related import PROGRAM_WIRE, SOURCE

        # The decompression must compile on every platform. The process
        # helper itself runs only on Linux and imports pwd, /proc, etc.
        receive = Mock()
        exec(PROGRAM_WIRE, {"exec": receive})
        receive.assert_called_once()
        self.assertIn("dispatch_related", receive.call_args.args[0].co_names)
        self.assertLess(len(PROGRAM_WIRE), len(SOURCE))

    def test_replaced_listener_ends_only_the_borrowed_tunnel(self):
        from dataclasses import replace

        n = node()
        cfg = replace(n.server.config(n.jobs[0].board), remote=6006)
        out = []
        task = Task(n.conn.transport, cfg, lambda kind, val: out.append(kind))
        task.reused = snapshot()["rows"][0]
        tunnel = Mock()
        tunnel.server_address = ("127.0.0.1", 16009)
        tunnel.denied.is_set.return_value = False
        tunnel.ready.return_value = True
        with (
            patch("fleet.bind", return_value=tunnel),
            patch("fleet.background"),
            patch("fleet.stop_instance") as terminate,
            patch("fleet.time.monotonic", side_effect=[1, 1, 1, 35]),
            patch("boards.related.request", side_effect=[True, False]) as verify,
        ):
            task.run()
        self.assertEqual(verify.call_count, 2)
        self.assertIn("ready", out)
        self.assertIn("error", out)
        terminate.assert_not_called()
        tunnel.server_close.assert_called_once()

    def test_silent_unique_verified_forward_only(self):
        report = snapshot()
        del report["rows"][1]
        self.assertFalse(node().server.config(node().jobs[0].board).related_popup)
        task, out = self.run_task(None, scan=report)
        self.assertEqual(out, ["ready"])
        self.assertEqual(
            (task.cfg.mode, task.cfg.remote, task.pid), ("forward", 6006, 101)
        )
        self.assertIsNone(task.managed)
        _, out = self.run_task(None, False, scan=report)
        self.assertEqual(out, ["error"])

    def test_silent_unresolved_yields_inline_choices_without_owning_tunnel(self):
        for report, port in [
            (snapshot(), 0),
            (dict(snapshot(), rows=[]), 0),
            (dict(snapshot(), rows=snapshot()["rows"][:1], partial=True), 0),
            (dict(snapshot(), rows=snapshot()["rows"][:1]), 7007),
            (dict(snapshot(), rows=[dict(snapshot()["rows"][0], port=0)]), 0),
        ]:
            with self.subTest(report=report, port=port):
                task, out = self.run_task(None, scan=report, port=port)
                self.assertEqual(out, ["candidates"])
                self.assertIsNone(task.managed)
                self.assertIsNone(task.reused)

    def test_select_another_service_and_do_not_own_it(self):
        task, out = self.run_task(snapshot()["rows"][1])
        self.assertEqual(out, ["external", "ready"])
        self.assertEqual(
            (task.cfg.remote, task.cfg.mode, task.pid), (7007, "forward", 102)
        )
        self.assertIsNone(task.managed)

    def test_cancel_or_stale_service_never_opens_tunnel(self):
        _, out = self.run_task(None)
        self.assertEqual(out, ["external"])
        _, out = self.run_task(snapshot()["rows"][0], False)
        self.assertEqual(out, ["external", "error"])

    def test_retry_after_stop_reenters_normal_launch(self):
        task, out = self.run_task("retry")
        self.assertEqual(out, ["external", "ready"])
        self.assertEqual(
            (task.cfg.remote, task.cfg.mode, task.pid), (6008, "launch", 23)
        )
        self.assertIsNone(task.reused)
