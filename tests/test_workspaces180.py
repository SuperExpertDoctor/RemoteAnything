"""UI contracts for actions which continue while the user changes panels."""

import os
import time
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QWidget
from app import Node, Window, application
from adaptive import Details
from fleet import Server
from gitgraph.worktree import dispatch
from i18n import change_language, select_language
from notifications import Event
from tasks.launch import Launcher, Launches
from tasks.task_panel import Ports, RequestPanel
from test_gitgraph import build_repo, git, Transport
from training.media import MediaPool, Preview


class Operations(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or application()

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        w = self.w = Window(self.base, self.base)
        self.n = n = Node(Server("lab", "192.0.2.21", "train"))
        w.nodes.append(n)
        n.state = "在线"
        n.conn = Mock(transport=Transport())
        n.conn.stop.is_set.return_value = False
        w.setAttribute(Qt.WA_DontShowOnScreen)
        w.resize(1240, 820)
        w.show()

    def tearDown(self):
        self.n.conn = None
        self.w.exit_app()
        self.w.deleteLater()
        self.app.processEvents()
        select_language("zh")

    def wait(self, test):
        until = time.monotonic() + 24
        while not test() and time.monotonic() < until:
            self.app.processEvents()
            time.sleep(0.01)
        self.assertTrue(test())

    def test_process_errors_retry_and_stopped_status(self):
        w, n = self.w, self.n
        packet = dict(
            tools={"bash": "/bin/bash", "nohup": "/bin/nohup", "pip": "/bin/pip"},
            envs=[],
        )
        job = dict(
            script="/lab/sample.sh",
            mode="nohup",
            pid=987,
            session="",
            cwd="/lab",
            code=2,
            running=False,
        )
        with patch(
            "tasks.launch.remote",
            side_effect=[ValueError("password=not-shown"), packet, job],
        ) as action:
            launcher = Launcher(w, n)
            launcher.show()
            self.wait(lambda: not launcher.panel.timer.isActive())
            self.assertIn("失败", launcher.panel.message.text())
            self.assertFalse(launcher.start.isEnabled())
            self.assertTrue(launcher.probe_btn.isEnabled())
            event = w.notice.entries[0]
            self.assertEqual(event.status, Event.OPERATION)
            self.assertNotIn("not-shown", event.text())
            launcher.script.setText(job["script"])
            launcher.probe_btn.click()
            self.wait(lambda: not launcher.panel.timer.isActive())
            self.assertTrue(launcher.start.isEnabled())
            self.assertEqual(launcher.mode.currentData(), "nohup")
            self.assertTrue(launcher.env.parentWidget().isHidden())
            launcher.start.click()
            self.wait(lambda: len(n.launches) == 1)
            self.assertEqual(action.call_args.kwargs["interpreter"], "bash")
            self.assertEqual(w.notice.unread, 2)
            self.assertTrue(n.launches[0]["failed"])
            panel = Launches(w, n)
            self.assertIn("启动失败", panel.message.text())
            self.assertFalse(panel.stop.isEnabled())
            panel.deleteLater()
            launcher.deleteLater()

    def test_dialog_wraps_and_port_failure_is_reported(self):
        w, n = self.w, self.n
        fields = [("PID", "52"), ("工作目录", "/data/" + "模型_" * 3000)]
        popup = Details(w, "进程详情", "", fields=fields)
        popup.show()
        self.app.processEvents()
        self.assertLessEqual(
            popup.height(), popup.screen().availableGeometry().height()
        )
        self.assertIn(fields[1][1], popup.contents.toPlainText())
        self.assertTrue(popup.contents.isReadOnly())
        self.assertGreater(popup.contents.verticalScrollBar().maximum(), 0)
        popup.close()
        ports = Ports(w, n, 6006)
        with patch("tasks.task_panel.remote", side_effect=RuntimeError("offline")):
            ports.check()
            self.wait(lambda: not ports.timer.isActive())
        self.assertIn("失败", ports.message.text())
        self.assertFalse(ports.rows[0][2].isEnabled())
        self.assertEqual(w.notice.unread, 1)
        ports.deleteLater()

    def test_batch_failure_and_disposal(self):
        w, n = self.w, self.n
        panel = RequestPanel(w, n)
        panel.setParent(w)
        finished = Mock()
        panel.run(
            lambda: ["1 已发送退出请求", "2 仍在运行"], finished, operation="结束"
        )
        self.wait(lambda: not panel.timer.isActive())
        self.assertIn("失败", panel.message.text())
        self.assertEqual(w.notice.unread, 1)
        finished.assert_not_called()
        panel.run(lambda: ["124 已发送退出请求"], finished, operation="结束")
        self.wait(lambda: not panel.timer.isActive())
        self.assertIn("成功", panel.message.text())
        self.assertEqual(w.notice.unread, 1)
        gate = threading.Event()

        def slow():
            gate.wait(4)
            raise ValueError("请求失败")

        panel.run(slow, finished, operation="结束")
        panel.deleteLater()
        from PySide6.QtCore import QCoreApplication, QEvent

        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
        gate.set()
        self.wait(lambda: w.notice.unread == 2)
        finished.assert_called_once()

    def test_git_write_requires_unlock_and_terminal_dies_on_lock(self):
        root = self.base / "lab"
        root.mkdir()
        build_repo(root)
        (root / "other.txt").write_bytes(b"after\n")
        w, n = self.w, self.n

        def rpc(transport, program, request, **kwargs):
            return dispatch(request)

        with patch("gitgraph.workbench.run_request", side_effect=rpc), patch(
            "gitgraph.workbench.confirm_action", return_value=False
        ) as confirm:
            w.activate(n, 9)
            graph = n.tools[9]
            graph.open_path(str(root))
            self.wait(lambda: graph.info)
            dock = graph.dock
            dock.tabs.setCurrentIndex(1)
            self.wait(lambda: not dock.busy and dock.snapshot)
            dock.files.setCurrentItem(dock.files.topLevelItem(0))
            self.wait(lambda: not dock.busy)
            self.assertFalse(dock.writable)
            for b in (dock.stage, dock.commit, dock.create, *dock.net):
                self.assertFalse(b.isEnabled())
            self.assertFalse(dock.tabs.isTabEnabled(3))
            dock.switch.click()
            self.assertTrue(dock.switch.isChecked())
            confirm.return_value = True
            dock.switch.click()
            self.assertTrue(dock.writable)
            self.assertTrue(dock.stage.isEnabled())
            dock.stage.click()
            self.wait(lambda: not dock.busy and not graph.loading and dock.snapshot)
            self.assertIn("成功", dock.note.text())
            self.assertIn(b"other.txt", git(root, "diff", "--name-only", "--cached"))
            dock.maximize.click()
            self.assertTrue(graph.split.widget(0).isHidden())
            dock.maximize.click()
            self.assertFalse(graph.split.widget(0).isHidden())
            change_language(w, "en")
            self.assertEqual(dock.tabs.tabText(0), "Commit details")
            change_language(w, "zh")
            shell = QWidget()
            shell.stop = Mock()
            with patch("shell_view.ShellView", return_value=shell) as terminal:
                dock.tabs.setCurrentIndex(3)
                terminal.assert_called_once_with(
                    n.conn.transport, git_directory=str(root.resolve())
                )
                self.assertIs(dock.shell, shell)
                dock.switch.click()
                self.assertIsNone(dock.shell)
                shell.stop.assert_called_once()
                self.assertFalse(dock.tabs.isTabEnabled(3))
            dock.switch.click()
            self.assertTrue(dock.writable)
            self.wait(lambda: not dock.busy)
            with patch(
                "gitgraph.workbench.run_request",
                side_effect=ValueError("bad token=private"),
            ):
                dock.run("status", {})
                self.wait(lambda: not dock.busy)
            self.assertIn("失败", dock.note.text())
            self.assertNotIn("private", w.notice.entries[0].text())
            graph.path.setEditText(str(root.parent))
            self.assertFalse(dock.writable)
            self.assertFalse(dock.snapshot)
            self.assertTrue(dock.switch.isChecked())
            w.release_tools(n)

    def test_mini_window_reuses_session_and_restores_maximized_layout(self):
        from mini import show_mini

        w, n = self.w, self.n
        w.activate(n, 0)
        w.showMaximized()
        self.app.processEvents()
        show_mini(w)
        self.app.processEvents()
        mini = w.mini
        self.assertIs(mini.node, n)
        self.assertTrue(mini.timer.isActive())
        self.assertTrue(w.isMinimized())
        self.assertTrue(mini.was_maximized)
        mini.close()
        self.app.processEvents()
        self.assertTrue(w.isMaximized())
        self.assertFalse(mini.timer.isActive())
        self.assertIsNone(mini.source)
        self.assertIsNone(mini.node)
        self.assertEqual(mini.options.count(), 0)
        show_mini(w)
        self.assertIs(w.mini, mini)
        mini.close()

    def test_bounded_media_queue_and_eviction(self):
        cache = MediaPool(self.w)
        src = SimpleNamespace(
            key="training",
            node=self.n,
            generation=self.n.generation,
            cancel=threading.Event(),
            fallback=False,
            config={},
            job=Mock(),
        )
        loc = dict(file="x", crc=0, index=0, slot=0)
        for offset in range(100):
            cache.find(src, dict(loc, offset=offset))
        self.assertEqual(len(cache.waiting), 16)
        cache.seek(src.key, 50)
        self.assertFalse(cache.waiting)
        with patch("training.media.MAX_BYTES", 2200), patch(
            "training.media.background"
        ) as start:
            for offset in range(4):
                cache.find(src, dict(loc, offset=offset))
            cache.poll()
            self.assertEqual(start.call_count, 0)
            cache.settle_after = 0
            cache.poll()
            self.assertEqual(len(cache.jobs), 2)
            while cache.jobs:
                for key, (flag, _) in cache.jobs.items():
                    cache.output.put((key, flag, Preview(b"123", [], [])))
                cache.poll()
            self.assertLessEqual(cache.used, 2200)
            self.assertEqual(len(cache.items), 2)
            self.assertTrue(cache.deferred)
            self.assertTrue(cache.find(src, dict(loc, offset=3)).error)
            cache.find(src, dict(loc, offset=3), priority=True)
            cache.poll()
            cache.suspend()
            for key, (flag, _) in cache.jobs.items():
                self.assertTrue(flag.is_set())
                cache.output.put((key, flag, Preview(b"123", [], [])))
            cache.poll()
            cache.clear()
            self.assertEqual(cache.used, 0)
            self.assertFalse(cache.timer.isActive())
            self.assertFalse(cache.jobs)
