"""Regression checks for v1.3. No external servers or interactive accounts."""

import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch
from urllib.parse import urlsplit, parse_qs

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtWidgets import (
    QApplication,
    QSpinBox,
    QCheckBox,
    QPushButton,
)
from PySide6.QtCore import Qt, QTimer
from PySide6.QtTest import QTest
from app import Window, Node, application
from connection import RetryPolicy
from fleet import Board, Server
from integration import gateway_url, ssh_target, detect
from key_input import PastedKey
from notifications import SSHStatus, alert
from preferences import Preferences
from preview.cache import Cache, LargeFile, entry_path
from prompts import compose
from vault import Stored, VaultError
from records import persist
from cleanup import reset_archive, confirm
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

    def test_ssh_events_once_per_transition(self):
        w, n = self.w, self.n

        def transport():
            n.conn = Mock(retryable=True)
            n.conn.stop.is_set.return_value = False

        transport()
        w.node_event(n, "connected", None)
        w.node_event(n, "connected", None)
        self.assertEqual([x.status for x in w.notice.entries], [SSHStatus.CONNECTED])
        w.policy = RetryPolicy(seconds=1, attempts=1)
        with patch("connection.time.monotonic", return_value=100) as clock:
            w.node_event(n, "error", "unavailable")
            w.node_event(n, "offline", None)
            w.tick()
            self.assertEqual(len(w.notice.entries), 1)
            clock.return_value = 101
            w.tick()
            self.assertEqual(w.notice.entries[0].status, SSHStatus.DISCONNECTED)
            transport()
            w.node_event(n, "offline", None)
            self.assertEqual(len(w.notice.entries), 2)
        transport()
        w.node_event(n, "error", "unreachable")
        w.node_event(n, "offline", None)
        self.assertEqual(w.notice.entries[0].status, SSHStatus.FAILED)
        self.assertEqual(len(w.notice.entries), 3)
        transport()
        w.toggle(n, confirmed=True)
        w.node_event(n, "offline", None)
        self.assertEqual(len(w.notice.entries), 3)

    def test_inbox_click_and_mark_all(self):
        w, n = self.w, self.n
        w.tray = Mock()
        alert(w, "SSH 连接中断", [], n)
        self.assertEqual(w.notice.unread, 0)
        alert(w, "SSH 连接中断", ["30 seconds"], n, status=SSHStatus.DISCONNECTED)
        alert(w, "SSH 连接已恢复", ["reconnected"], n, status=SSHStatus.RECOVERED)
        self.assertEqual(w.notice.unread, 2)
        w.tray.showMessage.assert_not_called()
        w.tray = None
        self.assertIsNone(w.notice.panel)
        self.assertEqual(len(w.notice.buttons), 3)
        for button in w.notice.buttons:
            self.assertIn("2", button.accessibleName())
        next(b for b in w.notice.buttons if b.isVisible()).click()
        self.app.processEvents()
        panel = w.notice.panel
        self.assertEqual(w.notice.unread, 2)
        listing = panel.listing
        pos = listing.visualItemRect(listing.item(0)).center()
        QTest.mouseClick(listing.viewport(), Qt.LeftButton, pos=pos)
        self.assertEqual(w.notice.unread, 1)
        card = listing.item(0).text()
        self.assertEqual(
            card.splitlines()[:3],
            [
                "服务器名称：Example",
                "用户名@IP：demo@example.test",
                "连接状态：重连成功",
            ],
        )
        self.assertRegex(
            card.splitlines()[3], r"^当前时间：\d{4}-\d{2}-\d{2}\s+\d{2}:\d{2}:\d{2}$"
        )
        self.assertFalse(
            any(b.text() == "查看服务器" for b in panel.findChildren(QPushButton))
        )
        self.assertFalse(w.notice.entries[1].read)
        panel.dismiss.click()
        self.assertIsNone(w.notice.panel)
        w.notice.open()
        self.assertEqual(w.notice.unread, 1)
        w.notice.panel.all.click()
        self.assertEqual(w.notice.unread, 0)
        self.assertFalse(w.notice.panel.all.isEnabled())
        alert(w, "GPU", ["idle"], n)
        self.assertEqual(w.notice.unread, 0)
        self.assertEqual(w.notice.panel.listing.count(), 2)
        alert(w, "SSH", ["ok"], n, status=SSHStatus.CONNECTED)
        self.assertEqual(w.notice.unread, 1)
        self.assertTrue(w.notice.panel.all.isEnabled())
        self.assertEqual(w.notice.panel.listing.count(), 3)
        from PySide6.QtWidgets import QMessageBox

        panel = w.notice.panel
        with patch(
            "PySide6.QtWidgets.QMessageBox.question", return_value=QMessageBox.No
        ):
            panel.sweep.click()
        self.assertGreater(len(w.notice.entries), 0)
        with patch(
            "PySide6.QtWidgets.QMessageBox.question", return_value=QMessageBox.Yes
        ):
            panel.sweep.click()
        self.assertEqual(w.notice.unread, 0)
        self.assertEqual(len(w.notice.entries), 0)
        self.assertTrue(panel.empty.isVisible())
        self.assertFalse(panel.listing.isVisible())
        self.assertFalse(panel.sweep.isEnabled())
        self.assertFalse(panel.all.isEnabled())
        alert(w, "SSH", ["ok"], n, status=SSHStatus.CONNECTED)
        self.assertTrue(panel.sweep.isEnabled())
        self.assertTrue(panel.listing.isVisible())
        self.assertEqual(w.notice.unread, 1)
        w.notice.hide()

    def test_inbox_bound_and_language(self):
        inbox = self.w.notice
        inbox.open()
        self.assertTrue(inbox.panel.empty.isVisible())
        for i in range(102):
            self.n.server.name = str(i)
            inbox.post(self.n, SSHStatus.CONNECTED)
        self.assertEqual(inbox.panel.listing.count(), 100)
        self.assertEqual(inbox.unread, 100)
        self.assertEqual(inbox.entries[-1].name, "2")
        change_language(self.w, "en")
        self.assertIsNone(inbox.panel)
        self.assertIn("100 unread", inbox.buttons[0].accessibleName())
        inbox.open()
        self.assertIn("Status: Connected", inbox.panel.listing.item(0).text())
        change_language(self.w, "zh")

    def test_tray_notification(self):
        w = self.w
        w.hide()
        w.tray = Mock()
        with patch("notifications.QSystemTrayIcon.supportsMessages", return_value=True):
            for title in ["GPU 空闲", "进程已退出", "文件已同步"]:
                alert(w, title, ["test"], self.n)
            self.assertEqual(w.notice.unread, 0)
            w.tray.showMessage.assert_not_called()
            alert(w, "SSH", ["example"], self.n, status=SSHStatus.FAILED)
            text = w.tray.showMessage.call_args.args[1]
            self.assertEqual(len(text.splitlines()), 4)
            self.assertIn("连接状态：连接失败", text)
            self.assertIn("用户名@IP：demo@example.test", text)
            w.tray.showMessage.assert_called_once()
            self.assertEqual(len(w.tray.showMessage.call_args.args), 3)
            self.assertIsNone(w.notice.panel)
            self.assertEqual(w.notice.unread, 1)
        with patch(
            "notifications.QSystemTrayIcon.supportsMessages", return_value=False
        ):
            alert(w, "SSH", ["ok"], self.n, status=SSHStatus.CONNECTED)
            w.tray.showMessage.assert_called_once()
            self.assertEqual(w.notice.unread, 2)
        w.tray = None

    def test_destructive_confirmation_defaults_to_cancel(self):
        observations = []

        def inspect():
            box = QApplication.activeModalWidget()
            observations.append(
                (box.text(), box.defaultButton().text(), box.informativeText())
            )
            QTest.keyClick(box, Qt.Key_Return)

        QTimer.singleShot(0, inspect)
        self.assertFalse(confirm(self.w, "清空日志缓存", "范围", "确认清空"))
        self.assertEqual(observations, [("清理后不可复原。是否继续？", "取消", "范围")])

    def test_clear_log_cache_scoped_and_confirmed(self):
        w = self.w
        d = Preferences(w)
        btn = next(b for b in d.findChildren(QPushButton) if b.text() == "清空日志缓存")
        w.log("app", "prior")
        previous = Node(Server("past", "past.test", "demo"))
        inactive = w.journals.folder / (w.log_key(previous) + ".log")
        w.log("server", "offline", previous)
        w.log("server", "active viewer", self.n)
        w.flush_logs()
        server = w.journals.folder / (w.log_key(self.n) + ".log")
        self.assertTrue(server.is_file())
        self.assertTrue(inactive.is_file())
        unrelated = server.with_name("server-unrelated.log")
        unrelated.write_bytes(b"keep")
        w.log("app", "pending")
        w.show_logs(self.n)
        w.log("app", "another pending entry")
        with patch("cleanup.confirm", return_value=False):
            btn.click()
        self.assertTrue(w.logs.snapshot().used)
        self.assertTrue(server.exists())
        with patch("cleanup.confirm", return_value=True):
            btn.click()
        w.flush_logs()
        self.assertEqual(w.logs.snapshot().used, 0)
        self.assertEqual(w.logs.path.stat().st_size, 0)
        self.assertFalse(inactive.exists())
        self.assertEqual(server.stat().st_size, 0)
        self.assertEqual(unrelated.read_bytes(), b"keep")
        self.assertEqual(w.logbox.viewer.toPlainText(), "")
        w.log("app", "fresh")
        w.flush_logs()
        self.assertIn(b"fresh", w.logs.path.read_bytes())
        w.logbox.close()
        d.close()

    def test_reset_archive_preserves_sessions_and_other_files(self):
        w, n = self.w, self.n
        n.archived = True
        n.conn = Mock()
        n.state = "在线"
        n.server.credential_id = "a" * 32
        offline = Node(Server("offline", "offline.example", "user"))
        w.nodes.append(offline)
        w.save()
        w.hosts.write_bytes(b"keep")
        rec = persist(w.record_dir, {"title": "example"})
        other = rec.parent / "unrelated.json.gz"
        other.write_bytes(b"keep")
        d = Preferences(w)
        btn = next(
            b for b in d.findChildren(QPushButton) if b.text() == "格式化存档信息"
        )
        with patch.object(w.vault, "access") as vault:
            with patch("cleanup.confirm", return_value=False):
                btn.click()
            self.assertTrue(rec.exists())
            vault.assert_not_called()
            with patch("cleanup.confirm", return_value=True):
                btn.click()
            vault.assert_called_once_with(n.server, "a" * 32, "remove")
        self.assertFalse(n.archived)
        self.assertTrue(n.active)
        self.assertEqual(w.nodes, [n])
        self.assertFalse(n.server.credential_id)
        self.assertFalse(w.form.suggestions)
        w.save()
        self.assertEqual(json.loads(w.file.read_text(encoding="utf8"))["servers"], [])
        self.assertEqual(w.hosts.read_bytes(), b"keep")
        self.assertFalse(rec.exists())
        self.assertTrue(other.exists())
        d.close()

    def test_reset_archive_keeps_locked_profile(self):
        w, n = self.w, self.n
        n.archived = True
        n.server.credential_id = "b" * 32
        w.save()
        with patch.object(w.vault, "access", side_effect=VaultError):
            self.assertEqual(reset_archive(w), 1)
        self.assertTrue(n.archived)
        self.assertEqual(
            len(json.loads(w.file.read_text(encoding="utf8"))["servers"]), 1
        )

    def test_preferences(self):
        w = self.w
        d = Preferences(w)
        self.assertIsNone(d.findChild(QSpinBox, "notifications/duration"))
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
        with (
            patch(
                "integration.os.get_exec_path",
                return_value=[str(folder), str(self.root / "missing")],
            ),
            patch.dict(
                os.environ,
                {
                    "VSCODE_PATH": "",
                    "VSCODE_HOME": "",
                    "PYCHARM_PATH": "",
                    "PYCHARM_HOME": "",
                },
            ),
        ):
            result = detect()
        self.assertFalse(result["VS Code"].path)
        self.assertFalse(result["PyCharm"].path)
