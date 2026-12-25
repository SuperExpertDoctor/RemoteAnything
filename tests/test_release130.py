"""Regression checks for v1.3. No external servers or interactive accounts."""

import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch
from urllib.parse import urlsplit, parse_qs

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtWidgets import QApplication, QSpinBox, QCheckBox
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from app import Window, Node, application
from connection import RetryPolicy
from fleet import Board, Server
from integration import gateway_url, ssh_target, detect
from key_input import PastedKey
from notifications import alert
from preferences import Preferences
from preview.cache import Cache, LargeFile, entry_path
from prompts import compose
from vault import Stored
from i18n import change_language


class Features(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or application()

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        path = Path(self.tmp.name)
        w = self.w = Window(path, path)
        w.setAttribute(Qt.WA_DontShowOnScreen)
        w.show()
        self.n = Node(Server("Example", "example.test", "demo"))
        self.n.archived = False
        w.nodes.append(self.n)

    def tearDown(self):
        for n in self.w.nodes:
            n.conn = None
        self.w.exit_app()
        self.w.deleteLater()
        self.app.processEvents()
        self.tmp.cleanup()

    def test_time_independent_of_retries(self):
        w, n = self.w, self.n
        n.recover = True
        n.state = "在线"
        n.conn = Mock(retryable=True)
        n.conn.stop.is_set.return_value = False
        with (
            patch("connection.time.monotonic", return_value=100) as clock,
            patch("app.alert") as notify,
        ):
            w.node_event(n, "error", "network")
            self.assertFalse(n.active)
            clock.return_value = 129
            w.tick()
            notify.assert_not_called()
            clock.return_value = 130
            w.tick()
            w.tick()
            notify.assert_called_once()
            self.assertIn("中断", notify.call_args.args[1])
            clock.return_value = 150
            w.node_event(n, "connected", None)
            self.assertEqual(notify.call_count, 2)
            self.assertIn("恢复", notify.call_args.args[1])
            self.assertIsNone(n.outage.start)
            w.toggle(n, confirmed=True)
            w.node_event(n, "offline", None)
            w.tick()
            self.assertEqual(notify.call_count, 2)

    def test_failure_before_threshold_and_retry_cap(self):
        w, n = self.w, self.n
        w.policy = RetryPolicy(attempts=1)
        n.recover = True
        with patch("app.alert") as notify:
            for _ in range(2):
                n.conn = Mock(retryable=True)
                n.error = "network"
                w.node_event(n, "offline", None)
            self.assertIsNone(n.outage.start)
            w.tick()
            notify.assert_called_once()
            self.assertIn("1 次", notify.call_args.args[1])
        self.assertEqual(RetryPolicy.delay(99), 48)

    def test_short_interrupt_silent_when_recovery_disabled(self):
        w, n = self.w, self.n
        w.policy = RetryPolicy(recovery=False)
        n.conn = Mock()
        n.conn.stop.is_set.return_value = False
        n.recover = True
        with patch("app.alert") as notify:
            n.outage.begin()
            w.tick()
            w.node_event(n, "connected", None)
            notify.assert_not_called()

    def test_online_dot_for_any_server(self):
        b = Node(Server("other", "server.test", "dev"))
        self.w.nodes.append(b)
        for a_state, b_state, show in [
            ("重连中", "连接中", False),
            ("在线", "重连中", True),
            ("在线", "在线", True),
            ("未连接", "在线", True),
            ("连接失败", "重连中", False),
        ]:
            self.n.state, b.state = a_state, b_state
            self.w.update_connection_icon()
            self.assertEqual(self.w.has_online, show)

    def test_nonblocking_popup_expiry_and_dedup(self):
        w, n = self.w, self.n
        w.preferences.setValue("notifications/duration", 1)
        alert(w, "SSH 连接中断", [], n)
        self.assertIsNone(w.notice)
        alert(w, "SSH 连接中断", ["30 seconds"], n)
        self.assertTrue(w.notice.isVisible())
        alert(w, "SSH 连接已恢复", ["reconnected"], n)
        self.assertEqual(len(w.notice.entries), 1)
        for i in range(5):
            alert(w, f"message {i}", ["ok"], n)
        self.assertEqual(len(w.notice.entries), 3)
        QTest.qWait(1300)
        self.assertFalse(w.notice.isVisible())

    def test_tray_notification(self):
        w = self.w
        w.hide()
        w.tray = Mock()
        with patch("notifications.QSystemTrayIcon.supportsMessages", return_value=True):
            alert(w, "SSH", ["example"], self.n)
            self.assertEqual(w.tray.showMessage.call_args.args[-1], 10000)
            self.assertIsNone(w.notice)
        w.tray = None

    def test_preferences(self):
        w = self.w
        d = Preferences(w)
        for i in range(d.list.count()):
            d.list.setCurrentRow(i)
            self.app.processEvents()
        d.findChild(QSpinBox, "ssh/seconds").setValue(6)
        d.findChild(QSpinBox, "ssh/attempts").setValue(8)
        d.findChild(QCheckBox, "ssh/recovery").setChecked(False)
        d.findChild(QCheckBox, "ssh/alerts").setChecked(False)
        self.assertEqual(w.policy, RetryPolicy(False, 6, False, 8))
        self.assertFalse(d.findChild(QSpinBox, "ssh/seconds").isEnabled())
        d.close()

    def test_reveal_only_on_consent_and_mask_between_tabs(self):
        w, n = self.w, self.n
        n.state = "在线"
        n.secret = "fictional-value"
        w.activate(n, 8)
        p = w.templates
        with patch.object(w, "ask", return_value=False):
            p.reveal.click()
        self.assertNotIn(n.secret, p.body.toPlainText())
        with patch.object(w, "ask", return_value=True):
            p.reveal.click()
            self.assertIn(n.secret, p.body.toPlainText())
            p.kind.setCurrentIndex(1)
            p.logs.setText("~/experiment one")
            self.assertNotIn(n.secret, p.body.toPlainText())
            p.reveal.click()
            self.assertIn(n.secret, p.body.toPlainText())
            p.expiry.timeout.emit()
            self.assertNotIn(n.secret, p.body.toPlainText())
            p.reveal.click()
            w.view(0)
            self.assertNotIn(n.secret, p.body.toPlainText())
            self.assertIsNone(p.revealed)

    def test_saved_profile_prompt(self):
        w, n = self.w, self.n
        n.archived = True
        n.server.credential_id = "d" * 32
        with (
            patch.object(w.vault, "read", return_value=Stored("demo-password")) as read,
            patch.object(w, "ask", return_value=True),
        ):
            w.activate(n, 8)
            p = w.templates
            read.assert_not_called()
            p.reveal.click()
            self.assertIn("demo-password", p.body.toPlainText())
            change_language(w, "en")
            self.assertNotIn("demo-password", p.body.toPlainText())
            self.assertIn("fingerprint", p.body.toPlainText())
            change_language(w, "zh")

    def test_prompts_private_key_modes_and_forwarding(self):
        server = self.n.server
        server.auth = "inline"
        secret = PastedKey(None, "test-key", "example-passphrase")
        self.assertNotIn("test-key", compose(server))
        text = compose(server, Board("exp", 0, 0, "lab", "~/logs"), secret=secret)
        data = json.loads(text.split("\n\n")[-1])
        self.assertEqual(data["ssh"]["private_key"], secret.text)
        self.assertEqual(data["ssh"]["passphrase"], secret.phrase)
        self.assertEqual(data["tensorboard"]["local_port"], "auto")
        server.auth = "key"
        path = Path(self.tmp.name) / "demo"
        path.write_text(
            "-----BEGIN PRIVATE KEY-----\nTEST DATA\n-----END PRIVATE KEY-----\n"
        )
        server.key = str(path)
        task = Board("example", 12345, 6666, mode="forward")
        self.assertNotIn("TEST DATA", compose(server, task, secret="mock"))
        text = compose(
            server, task, secret="mock", include_file=True, running=server.config(task)
        )
        self.assertIn("TEST DATA", text)
        self.assertIn("http://127.0.0.1:12345/", text)
        self.assertNotIn("logdir", text)


class LocalSFTP:
    lstat = staticmethod(os.lstat)
    chmod = staticmethod(os.chmod)
    posix_rename = staticmethod(os.replace)
    remove = staticmethod(os.remove)

    def open(self, path, mode):
        return open(path, "xb" if mode == "wx" else mode)


class Files(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.source = self.root / "source.txt"
        self.source.write_bytes(b"train")
        self.cache = Cache(self.root / "cache")
        self.client = LocalSFTP()
        self.server = Server("a", "server.test", "dev", 2200)
        self.args = [self.client, self.server, self.source.as_posix(), 100, 10, 20]

    def test_large_files_pins_and_eviction(self):
        self.args[-1] = 1
        with self.assertRaises(LargeFile):
            self.cache.fetch(*self.args)
        path, _ = self.cache.fetch(*self.args, confirmed=True)
        self.cache.pinned.add(path)
        self.assertEqual(self.cache.trim(1, 24, all_unused=True), 5)
        self.cache.pinned.clear()
        self.assertEqual(self.cache.trim(1, 24), 0)
        self.assertFalse(path.exists())

    def test_cache_avoids_download_and_separates_ports(self):
        local, dirty = self.cache.fetch(*self.args)
        self.assertFalse(dirty)
        with patch.object(self.client, "open", side_effect=AssertionError):
            self.assertEqual(self.cache.fetch(*self.args), (local, False))
        self.server.ssh = 22
        self.assertNotEqual(
            entry_path(self.cache.root, self.server, self.args[2]), local
        )

    def test_edited_copy_and_remote_conflict_same_mtime(self):
        local, _ = self.cache.fetch(*self.args)
        original = self.source.stat()
        self.source.write_bytes(b"other")
        os.utime(self.source, ns=(original.st_atime_ns, original.st_mtime_ns))
        local.write_bytes(b"user edits")
        self.assertEqual(self.cache.trim(1, 24, all_unused=True), 10)
        self.assertTrue(self.cache.fetch(*self.args)[1])
        with self.assertRaises(OSError):
            self.cache.sync(self.client, local, self.args[2], 100)
        self.assertEqual(self.source.read_bytes(), b"other")
        self.assertEqual(local.read_bytes(), b"user edits")

    def test_sync_changes_only_on_confirmation_call(self):
        path, _ = self.cache.fetch(*self.args)
        path.write_bytes(b"new file")
        self.assertEqual(self.source.read_bytes(), b"train")
        self.cache.sync(self.client, path, self.args[2], 100)
        self.assertEqual(self.source.read_bytes(), b"new file")
        self.assertEqual(self.cache.fetch(*self.args), (path, False))

    def test_vscode_alias_and_gateway_url(self):
        config = self.root / "config"
        config.write_bytes(b"Host existing\n    HostName example.org\n")
        before = config.read_bytes()
        self.assertIsNone(ssh_target(self.server, config, lambda _: False))
        self.assertEqual(config.read_bytes(), before)
        alias = ssh_target(self.server, config, lambda _: True)
        self.assertEqual(alias, ssh_target(self.server, config, lambda _: False))
        text = config.read_text()
        self.assertTrue(text.startswith(before.decode()))
        self.assertEqual(text.count("Port 2200"), 1)
        self.assertNotIn("password", text)
        url = gateway_url(self.server, "/home/test #测试", "/opt/pycharm")
        self.assertEqual(
            parse_qs(urlsplit(url).fragment)["projectPath"], ["/home/test #测试"]
        )
        self.server.user = "demo\nanother"
        with self.assertRaises(ValueError):
            ssh_target(self.server, config, lambda _: True)

    def test_broken_path_and_cursor_do_not_count(self):
        folder = self.root / "Cursor" / "bin"
        folder.mkdir(parents=True)
        for name in ("code.cmd", "code"):
            (folder / name).touch(mode=0o700)
        with patch(
            "integration.os.get_exec_path",
            return_value=[str(folder), str(self.root / "missing")],
        ):
            result = detect()
        self.assertFalse(result["VS Code"].path)
        self.assertFalse(result["PyCharm"].path)
