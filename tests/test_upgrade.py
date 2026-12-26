"""Bounded functional checks. Never use the user's credentials, SSH or public network."""

import os
import shutil
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QToolButton
from app import Device, Node, Window, application
from files import Transfer
from fleet import Server
from gitgraph.client import query
from gitgraph.reader import github_heads
from gitgraph.watch import Subscription
from notifications import GitStatus, git_alert
from preferences import Preferences
from session_log import History, Journals, MIN_KIB
from test_gitgraph import Transport, git
from visual import envelope


class WorkflowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or application()

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        w = self.w = Window(root, root)
        w.setAttribute(Qt.WA_DontShowOnScreen)
        w.timer.stop()
        w.clock.stop()
        n = self.n = Node(Server("Training A", "192.0.2.10", "train"))
        w.nodes.append(n)
        n.conn = Mock(transport=Transport())
        n.state = "在线"
        w.show()
        self.addCleanup(self.shutdown)

    def shutdown(self):
        self.w.release_tools(self.n)
        self.n.conn = None
        self.w.exit_app()
        self.w.deleteLater()
        self.app.processEvents()

    def graph(self):
        self.w.activate(self.n, 9)
        p = self.n.tools[9]
        p.info = {
            "github": "example/demo",
            "root": "/project",
            "current": "refs/heads/main",
            "head": "abc",
            "refs": {},
        }
        p.path.setEditText("/project")
        p.controls.sync()
        return p.controls

    def test_network_scope_and_consent(self):
        c = self.graph()
        with (
            patch("gitgraph.network.background") as bg,
            patch.object(c.reader, "request") as request,
        ):
            c.clicked()
            request.assert_called_once()
            c.received({"error": "denied"})
            self.assertIsNone(c.dialog)
            c.received({"error": "tls"})
            self.assertIsNone(c.dialog)
            c.received({"error": "network"})
            self.assertIsNotNone(c.dialog)
            c.dialog.reject()
            bg.assert_not_called()
            c.clicked()
            c.dialog.accept()
            self.assertTrue(c.granted)
            bg.assert_called_once()
            c.local.put({"refs": {"main": "abc"}})
            c.poll()
            self.assertEqual(c.state, "本地网络辅助")
            self.assertIn("main", c.note)
            c.check()
            c.received({"refs": {}})
            self.assertFalse(c.granted)
            self.assertEqual(c.state, "服务器直连")
            c.granted = True
            c.graph.info["root"] = "/project-2"
            c.sync()
            self.assertFalse(c.granted)

    def test_hidden_authorization_and_tray_routing(self):
        c = self.graph()
        with patch.object(c.reader, "request"):
            c.clicked()
        self.w.hide()
        tray = self.w.tray
        self.w.tray = Mock()
        try:
            with (
                patch(
                    "notifications.QSystemTrayIcon.supportsMessages", return_value=True
                ),
                patch("gitgraph.network.background") as bg,
            ):
                c.received({"error": "network"})
                self.assertTrue(c.pending)
                self.assertIsNone(c.dialog)
                self.assertEqual(self.w.notice.entries[0].status, GitStatus.CONSENT)
                self.w.tray.showMessage.assert_called_once()
                bg.assert_not_called()
                self.w.show()
                c.tick()
                self.assertIsNotNone(c.dialog)
                c.dialog.reject()
                git_alert(self.w, self.n, GitStatus.COMMIT, "demo", "a32b82b")
                self.w.tray.showMessage.assert_called_once()
                self.assertEqual(self.w.notice.entries[0].status, GitStatus.COMMIT)
        finally:
            self.w.tray = tray

    def test_watch_when_switching_and_reconnecting(self):
        w, n = self.w, self.n
        self.graph()
        key = n, "/project"
        sub = w.watches.entries[key] = Subscription()
        event = ["commit", "main", "abc", "123", "trainer"]
        with patch("gitgraph.watch.background"):

            def sample(rows):
                sub.due = 0
                w.watches.tick()
                self.assertEqual(len(w.watches.pending), 1)
                token = next(iter(w.watches.pending))
                w.watches.results.put((token, {"events": rows}))
                w.watches.tick()

            sample([])
            w.activate(n, 6)
            sample([event])
            self.assertEqual(len(w.notice.entries), 1)
            sample([event])
            self.assertEqual(len(w.notice.entries), 1)
            n.state = "断开中"
            w.release_tools(n)
            w.watches.tick()
            self.assertFalse(w.watches.pending)
            n.state = "在线"
            sample([["push", "origin/main", "abc", "124", "trainer"], event])
            self.assertEqual(w.notice.entries[0].status, GitStatus.PUSH)
            self.assertEqual(len(w.notice.entries), 2)

    def test_radar_recalculates_without_resampling(self):
        w, n = self.w, self.n
        device = Device()
        device.add(123, ["0", "GPU", "5", "1024", "2048", "57", "112"])
        n.devices["0"] = device
        w.activate(n, 6)
        panel = w.radar_view
        self.assertIn("1", panel.idle.text())
        panel.util.setValue(4)
        self.assertIn("0", panel.idle.text())
        panel.util.setValue(5)
        panel.notify.setChecked(True)
        self.assertFalse(w.radar.sample(n))
        self.assertTrue(w.radar.sample(n))
        panel.status.setCurrentIndex(2)
        panel.status.setCurrentIndex(0)
        self.assertFalse(w.radar.sample(n))
        self.assertEqual(len(device.samples), 1)
        self.assertEqual(panel.table.rowCount(), 1)
        n.state = "未连接"
        panel.update_data()
        self.assertEqual(panel.table.rowCount(), 0)

    def test_radar_adapts_without_footer_or_extra_samples(self):
        w, n = self.w, self.n
        w.resize(1380, 960)
        for i in range(8):
            device = Device()
            for offset in (2, 1):
                device.add(
                    time.time() - offset,
                    [str(i), "GPU", str(i * 4), "512", "2048", "57", "112"],
                )
            n.devices[str(i)] = device
        w.activate(n, 6)
        self.app.processEvents()
        panel = w.radar_view
        self.assertTrue(w.footer.parentWidget().isHidden())
        self.assertFalse(w.hint.text())
        self.assertGreaterEqual(panel.table.rowHeight(0), 40)
        panel.status.setCurrentIndex(1)
        self.app.processEvents()
        self.assertEqual(panel.table.rowCount(), 2)
        self.assertTrue(panel.trends.parentWidget().isVisible())
        panel.table.setCurrentCell(1, 1)
        self.assertIn("GPU 1", panel.plots[0][0].text())
        self.assertEqual(len(n.devices["1"].samples), 2)
        panel.model.setText("nonexistent")
        self.assertTrue(panel.empty.isVisible())
        self.assertFalse(panel.trends.parentWidget().isVisible())
        panel.model.clear()
        panel.status.setCurrentIndex(0)
        self.assertEqual(panel.table.rowCount(), 8)
        w.activate(n, 0)
        self.assertTrue(w.footer.parentWidget().isVisible())

    def test_installed_fonts_are_independent(self):
        from PySide6.QtWidgets import QComboBox, QPushButton
        from ui_fonts import family_css

        p = Preferences(self.w)
        en = p.findChild(QComboBox, "font/en")
        zh = p.findChild(QComboBox, "font/zh")
        for combo in (en, zh):
            if combo.count() > 1:
                combo.setCurrentIndex(1)
                self.assertIn(combo.currentData(), family_css(self.w.preferences))
        if en.count() > 1 and zh.count() > 1:
            self.assertIn(en.currentData(), family_css(self.w.preferences))
            self.assertIn(zh.currentData(), self.app.styleSheet())
        p.reject()
        p.deleteLater()
        dialog = Preferences(self.w)
        for combo in (en, zh):
            self.assertEqual(
                dialog.findChild(QComboBox, combo.objectName()).currentData(),
                combo.currentData(),
            )
        next(
            b for b in dialog.findChildren(QPushButton) if b.text() == "恢复默认字体"
        ).click()
        self.assertEqual(family_css(self.w.preferences), "")
        dialog.reject()
        dialog.deleteLater()

    def test_corner_selectors(self):
        p = Preferences(self.w)
        for key in ("bl", "tl", "tr", "br"):
            b = p.findChild(QToolButton, "corner_" + key)
            b.click()
            self.assertTrue(b.isChecked())
            self.assertEqual(self.w.preferences.value("ui/corner"), key)
        p.reject()
        p.deleteLater()

    def test_transfer_direction(self):
        with patch("files.Pane.load"):
            view = Transfer(self.n.conn.transport)
        try:
            self.assertIsNone(view.upload)
            for arrow, expected in [
                (view.send, True),
                (view.send, None),
                (view.receive, False),
                (view.send, True),
            ]:
                arrow.click()
                self.assertIs(view.upload, expected)
                self.assertFalse(view.start_btn.isEnabled())
            view.busy = True
            view.controls()
            self.assertFalse(view.receive.isEnabled())
        finally:
            view.stop()
            view.deleteLater()


class BoundedTests(unittest.TestCase):
    def test_log_queues(self):
        with tempfile.TemporaryDirectory() as temp:
            d = Path(temp)
            j = Journals(d, d / "config.json", History(MIN_KIB, d / "session.log"))
            with patch.object(
                History, "flush", side_effect=OSError("disk unavailable")
            ):
                for i in range(30):
                    j.append(str(i), "entry")
                j.flush(set())
                self.assertLessEqual(len(j.items), 17)
                self.assertGreater(j.discarded, 0)
            j.flush(set())
            self.assertEqual(list(j.items), ["session"])
            for _ in range(32):
                j.append("session", "a" * 1024)
                j.schedule(set())
            j.flush(set())
            self.assertLessEqual((d / "session.log").stat().st_size, MIN_KIB * 1024)
            self.assertTrue((d / "session.log").read_bytes().endswith(b"a\n"))

    def test_extrema_in_dense_chart(self):
        data = [[i, int(i == 557)] for i in range(10000)]
        slim = envelope(data, 200)
        self.assertLess(len(slim), 410)
        self.assertIn([557, 1], slim)

    def test_public_refs_scope(self):
        with patch("http.client.HTTPSConnection") as conn:
            self.assertIn("error", github_heads("example/../private", 3))
            conn.assert_not_called()
            response = conn.return_value.getresponse.return_value
            response.status = 200
            response.getheader.return_value = (
                "application/x-git-upload-pack-advertisement"
            )
            head = b"a" * 40 + b" refs/heads/main\n"
            response.read.return_value = b"%04x" % (len(head) + 4) + head + b"0000"
            self.assertEqual(
                github_heads("example/demo", 3), {"refs": {"main": "a" * 40}}
            )
            conn.assert_called_once_with("github.com", timeout=3)
            response.status = 302
            self.assertEqual(github_heads("example/demo", 3)["error"], "http")

    @unittest.skipUnless(shutil.which("git"), "Git required")
    def test_commit_then_push_and_no_duplicate(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)

            def read():
                return query(
                    Transport(),
                    {"action": "activity", "path": str(root)},
                    threading.Event(),
                )["events"]

            git(root, "init", "-b", "main")
            git(root, "init", "--bare", "origin.git")
            git(root, "remote", "add", "origin", str(root / "origin.git"))
            git(root, "commit", "--allow-empty", "-m", "one")
            git(root, "push", "-u", "origin", "main")
            sub = Subscription(branch="main")
            self.assertEqual(sub.changes(read()), [])
            git(root, "commit", "--allow-empty", "-m", "two")
            events = sub.changes(read())
            self.assertEqual([e[0] for e in events], ["commit"])
            git(root, "push", "origin", "main")
            changes = sub.changes(read())
            self.assertEqual([e[0] for e in changes], ["push"])
            self.assertEqual(changes[0][2], events[0][2])
            git(root, "push", "origin", "main")
            self.assertEqual(sub.changes(read()), [])
