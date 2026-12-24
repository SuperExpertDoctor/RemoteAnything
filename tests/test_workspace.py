import os
import time
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMessageBox

from app import Window, application
from dashboard import endpoint
from files import safe_name
from fleet import Board, Server, load_profiles
from monitor import CPU, existing_port, update_processes
from records import load_record, persist, remove_profile, snapshot


class WorkspaceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or application()

    def setUp(self):
        self.folder = TemporaryDirectory()
        root = Path(self.folder.name)
        self.w = Window(root, root)
        self.w.connect_node = Mock()
        self.w.ask = Mock(return_value=True)
        self.form = self.w.form

    def tearDown(self):
        for n in self.w.nodes:
            n.conn = None
        self.w.exit_app()
        self.w.deleteLater()
        self.app.processEvents()
        self.folder.cleanup()

    def submit(self, choice):
        self.form.name.setText("训练主机")
        self.form.host.setText("GPU.lab")
        self.form.ssh.setValue(2201)
        self.form.user.setText("alice")
        self.form.auth.setCurrentIndex(self.form.auth.findData("inline"))
        self.form.inline_key.setText("synthetic test")
        with (
            patch("dialogs.signer", return_value="mock-signing-object"),
            patch.object(QMessageBox, "question", return_value=choice) as prompt,
        ):
            self.form.submit()
            prompt.assert_called_once()

    def test_auth_options_and_exclusive_inputs(self):
        f = self.form
        self.w.show()
        self.app.processEvents()
        self.assertEqual(
            [f.auth.itemText(i) for i in range(f.auth.count())],
            ["密码登录", "密钥登录（文件路径）", "密钥登录（粘贴密钥）"],
        )
        fields = (f.password, f.key, f.inline_key)
        for idx in (0, 1, 2, 0):
            f.auth.setCurrentIndex(idx)
            self.assertTrue(all(w.isVisible() for w in fields))
            self.assertEqual(
                [w.isEnabled() for w in fields], [idx == j for j in range(3)]
            )
            self.assertEqual(f.browse.isEnabled(), idx == 1)
            self.assertEqual(f.paste_button.isEnabled(), idx == 2)
            self.assertFalse(f.password.text() or f.inline_key.text())
            fields[idx].setText("temporary")

    def test_password_submitted_once_and_not_archived(self):
        f = self.form
        f.host.setText("gpu.lab")
        f.user.setText("train")
        f.password.setText("only-in-memory")
        with patch.object(QMessageBox, "question", return_value=QMessageBox.Yes):
            f.submit()
        self.w.connect_node.assert_called_once_with(
            self.w.nodes[0], secret="only-in-memory"
        )
        self.assertNotIn("only-in-memory", self.w.file.read_text(encoding="utf8"))
        self.assertFalse(f.password.text())

    def test_encrypted_paste_and_clear(self):
        from cryptography.hazmat.primitives import serialization as fmt
        from cryptography.hazmat.primitives.asymmetric import ed25519

        pem = (
            ed25519.Ed25519PrivateKey.generate()
            .private_bytes(
                fmt.Encoding.PEM,
                fmt.PrivateFormat.PKCS8,
                fmt.BestAvailableEncryption(b"unlock"),
            )
            .decode("ascii")
        )
        f = self.form
        f.auth.setCurrentIndex(2)
        with patch("dialogs.QApplication.clipboard") as clipboard:
            clipboard.return_value.text.return_value = pem
            f.paste_button.click()
        with patch(
            "dialogs.QInputDialog.getText", return_value=("unlock", True)
        ) as ask:
            self.assertTrue(f.form_secret().can_sign())
            ask.assert_called_once()
        f.clear_fields()
        self.assertFalse(f.inline_key.text())

    def test_invalid_login_does_not_create_profile(self):
        f = self.form
        f.host.setText("gpu.lab")
        f.user.setText("train")
        with patch.object(QMessageBox, "warning") as warning:
            f.submit()
            warning.assert_called_once()
        self.assertFalse(self.w.nodes)
        self.w.connect_node.assert_not_called()

    def test_saved_completion_and_forget_connected(self):
        self.submit(QMessageBox.Yes)
        (n,) = self.w.nodes
        (stored,) = load_profiles(self.w.file)
        self.assertEqual((stored.auth, stored.key), ("inline", ""))
        self.assertNotIn("password", self.w.file.read_text(encoding="utf8"))
        for field, part in [
            (self.form.host, "pu.l"),
            (self.form.name, "训练"),
            (self.form.user, "LIC"),
        ]:
            c = field.completer()
            c.setCompletionPrefix(part)
            self.assertEqual(c.completionCount(), 1)
            c.activated[str].emit(c.currentCompletion())
            self.app.processEvents()
            self.assertEqual(self.form.host.text(), "GPU.lab")
            self.assertEqual(self.form.name.text(), "训练主机")
            self.assertEqual(self.form.ssh.value(), 2201)
            self.assertEqual(self.form.user.text(), "alice")
            self.assertEqual(self.form.auth.currentData(), "inline")
        n.conn = object()
        self.w.view(5)
        remove_profile(self.w, n)
        self.assertIsNotNone(n.conn)
        self.assertFalse(n.archived)
        self.w.save()
        self.assertEqual(self.form.model.rowCount(), 0)
        self.assertEqual(load_profiles(self.w.file), [])

    def test_accept_suggestion_by_keyboard(self):
        self.submit(QMessageBox.Yes)
        self.w.home(True)
        self.w.show()
        for field, part in [
            (self.form.name, "pu.l"),
            (self.form.host, "PU"),
            (self.form.user, "lic"),
        ]:
            self.form.clear_fields()
            field.setFocus()
            QTest.qWait(60)
            QTest.keyClicks(field, part)
            popup = field.completer().popup()
            self.assertTrue(popup.isVisible())
            self.assertEqual(popup.model().rowCount(), 1)
            QTest.keyClick(popup, Qt.Key_Down)
            QTest.keyClick(popup, Qt.Key_Return)
            QTest.qWait(40)
            self.assertEqual(self.form.host.text(), "GPU.lab")
            self.assertEqual(self.form.name.text(), "训练主机")
            self.assertEqual(self.form.user.text(), "alice")
            self.assertEqual(self.form.ssh.value(), 2201)

    def test_temporary_connection_and_duplicate_jump(self):
        self.submit(QMessageBox.No)
        self.assertEqual(load_profiles(self.w.file), [])
        self.assertEqual(self.form.model.rowCount(), 0)
        (n,) = self.w.nodes
        n.conn = object()
        self.w.home(True)
        self.form.host.setText("gpu.LAB.")
        self.form.user.setText("alice")
        self.form.ssh.setValue(2201)
        with patch.object(QMessageBox, "question") as prompt:
            self.form.submit()
            prompt.assert_not_called()
        self.assertIs(self.w.filter, n)
        self.w.connect_node.assert_called_once_with(n, secret="mock-signing-object")

    def test_cancel_and_delete_offline(self):
        self.submit(QMessageBox.Cancel)
        self.assertFalse(self.w.nodes)
        self.w.connect_node.assert_not_called()
        self.submit(QMessageBox.Yes)
        remove_profile(self.w, self.w.nodes[0])
        self.assertFalse(self.w.nodes)
        self.assertEqual(load_profiles(self.w.file), [])

    def test_ip_user_port_tree_and_repeat(self):
        w, f = self.w, self.form
        for user, port in [("root", 22), ("alice", 2222), ("alice", 22)]:
            f.host.setText("192.0.2.40")
            f.user.setText(user)
            f.ssh.setValue(port)
            f.password.setText("mock")
            with patch.object(QMessageBox, "question", return_value=QMessageBox.Yes):
                f.submit()
        w.home(True)
        tree = w.saved_tree
        self.assertEqual(len(w.nodes), 3)
        self.assertEqual(tree.topLevelItemCount(), 1)
        host = tree.topLevelItem(0)
        self.assertEqual(host.childCount(), 2)
        self.assertEqual(host.child(0).text(0), "alice")
        self.assertEqual(host.child(0).childCount(), 2)
        self.assertEqual(w.nodes[2].server.name, "192.0.2.40@alice")
        for n in w.nodes:
            n.conn = object()
        f.host.setText("192.0.2.40")
        f.user.setText("alice")
        f.ssh.setValue(22)
        f.submit()
        self.assertIs(w.filter, w.nodes[2])
        self.assertEqual(w.connect_node.call_count, 3)

    def test_reconnect_stops_after_five_failures(self):
        from app import Node

        n = Node(Server("a", "host", "test"))
        self.w.nodes.append(n)
        n.recover = True
        n.secret = "mock"
        with patch("app.alert") as notify:
            for i in range(5):
                n.conn = Mock(retryable=True)
                n.error = "connection lost"
                self.w.node_event(n, "offline", None)
                self.assertGreater(n.retry_at, 0)
                self.assertEqual(n.failures, i + 1)
                notify.assert_not_called()
            n.conn = Mock(retryable=True)
            n.error = "connection lost"
            self.w.node_event(n, "offline", None)
            notify.assert_called_once()
            self.assertIn("5 次", notify.call_args.args[1])
            self.assertFalse(n.retry_at)
            self.assertIsNone(n.secret)

    def test_directory_actions_require_active_tensorboard_page(self):
        from PySide6.QtWidgets import QPushButton

        from app import Node

        w = self.w
        n = Node(Server("a", "host", "test"))
        w.nodes.append(n)
        w.show()

        def add_actions():
            self.app.processEvents()
            return [
                b.text()
                for b in w.findChildren(QPushButton)
                if b.isVisible() and "目录" in b.text()
            ]

        self.assertFalse(add_actions())
        w.view(1)
        self.assertFalse(add_actions())
        with patch("app.BoardEditor") as dialog:
            w.edit_task(n)
            dialog.assert_not_called()
            n.state = "在线"
            n.conn = object()
            w.view(0)
            w.edit_task(n)
            dialog.assert_not_called()
            w.view(1)
            self.assertIn("添加日志目录", add_actions())
            dialog.return_value.exec.return_value = False
            w.add_task()
            dialog.assert_called_once()
        w.home(True)
        self.assertFalse(add_actions())

    def test_conda_path_follows_board_and_legacy_defaults(self):
        from dialogs import BoardEditor

        s = Server("node", "host", "test", conda="/opt/conda")
        legacy = Board("train", 0, 0)
        self.assertEqual(s.config(legacy).conda, "/opt/conda")
        editor = BoardEditor(self.w, [s], s, legacy)
        self.assertEqual(editor.conda.text(), "/opt/conda")
        editor.conda.setText("~/miniforge/bin/conda")
        self.assertEqual(s.config(editor.read()).conda, "~/miniforge/bin/conda")
        editor.conda.clear()
        self.assertEqual(s.config(editor.read()).conda, "")
        self.assertFalse(hasattr(self.form, "conda"))
        self.assertFalse(hasattr(self.form, "reconnect"))
        self.assertFalse(hasattr(self.form, "group"))

    def test_experiment_parent_and_override(self):
        from dialogs import BoardEditor

        old = Board(
            "默认实验",
            16006,
            6006,
            env="agentopsd",
            logdir="/training/GeoOPSD/tf-logs/",
        )
        self.assertEqual(old.name, "GeoOPSD")
        self.assertTrue(old.auto_name)
        server = Server("node", "test", "alice", boards=[old])
        editor = BoardEditor(self.w, [server], server, old)
        editor.path.setText("/training/GeoOPSD2/tf-logs")
        self.assertEqual(editor.read().name, "GeoOPSD2")
        editor.name.setText("Custom")
        custom = editor.read()
        self.assertEqual(custom.name, "Custom")
        self.assertFalse(custom.auto_name)
        self.assertEqual(server.config(custom).env, "agentopsd")

    def test_independent_append_logs_and_viewer(self):
        from app import Node

        w = self.w
        a = Node(Server("same", "gpu.lab", "a"))
        b = Node(Server("same", "gpu.lab", "b"))
        w.nodes.extend((a, b))
        w.log("SSH", "alpha", a)
        w.log("SSH", "beta", b)
        w.flush_logs()
        root = Path(self.folder.name) / "logs"
        a_path = root / (w.log_key(a) + ".log")
        b_path = root / (w.log_key(b) + ".log")
        before = a_path.read_bytes()
        w.log("TensorBoard", "train", a)
        w.log("终端", "open", a)
        w.flush_logs()
        self.assertTrue(a_path.read_bytes().startswith(before))
        self.assertIn("train", a_path.read_text(encoding="utf8"))
        self.assertNotIn("beta", a_path.read_text(encoding="utf8"))
        self.assertNotIn("train", b_path.read_text(encoding="utf8"))
        self.assertEqual(len(list(root.glob("server-*.log"))), 2)
        w.show_logs(a)
        box = w.logbox
        self.assertEqual(box.history.path, a_path)
        box.limit.setValue(64)
        box.apply_limit()
        self.assertEqual(box.active_kib, 64)
        box.source.setCurrentIndex(box.source.findData(w.log_key(b)))
        self.assertEqual(box.active_kib, 1024)
        box.close()
        for i in range(1600):
            w.log("监视", "日志记录" * 10 + str(i), a)
        w.flush_logs()
        self.assertLessEqual(a_path.stat().st_size, 65536)
        self.assertTrue(a_path.read_bytes().endswith(b"1599\n"))
        self.assertIn(b"beta", b_path.read_bytes())

    def test_close_minimize_remember_and_cancel(self):
        from PySide6.QtCore import QTimer

        w = self.w
        w.show()

        def click(text):
            def handle():
                dlg = QApplication.activeModalWidget()
                dlg.checkBox().setChecked(True)
                next(b for b in dlg.buttons() if b.text() == text).click()

            QTimer.singleShot(20, handle)

        click("取消")
        self.assertFalse(w.close())
        self.assertTrue(w.isVisible())
        self.assertEqual(w.preferences.value("close", "ask"), "ask")
        click("最小化")
        self.assertFalse(w.close())
        self.assertTrue(w.isMinimized())
        self.assertTrue(w.timer.isActive())
        self.assertEqual(w.preferences.value("close"), "minimize")
        w.showNormal()
        self.assertFalse(w.close())
        w.showNormal()
        w.preferences.setValue("close", "ask")
        click("直接退出")
        self.assertTrue(w.close())
        self.assertEqual(w.preferences.value("close"), "exit")

    def test_menus_and_splitter(self):
        w = self.w
        w.show()
        self.app.processEvents()
        self.assertEqual(
            [a.text() for a in w.menuBar().actions()], ["设置", "视图", "帮助"]
        )
        for split in (w.entry_split, w.workspace_split, w.nav_split):
            self.assertEqual(split.count(), 2)
            self.assertFalse(split.childrenCollapsible())
        left = w.entry_split.sizes()[0]
        w.entry_split.moveSplitter(left + 55, 1)
        self.assertNotEqual(w.entry_split.sizes()[0], left)
        self.assertTrue(w.preferences.contains("split/entry"))

    def test_snapshot_only_current_samples(self):
        self.submit(QMessageBox.No)
        n = self.w.nodes[0]
        n.state = "在线"
        now = time.time()
        n.cpu.add(now - 80, [500, 200, 8, 5, 16])
        n.cpu.add(now, [600, 220, 8, 6, 16])
        rec = snapshot([n], "test", 60)
        loaded = load_record(persist(self.w.record_dir, rec))
        self.assertEqual(loaded["servers"][0]["cpu"], [[now, 80, 6]])
        self.assertNotIn("alice", str(loaded))


class MonitoringTests(unittest.TestCase):
    def test_cpu_first_sample_and_counter_reset(self):
        cpu = CPU()
        for t, total in enumerate([20, 10, 30]):
            cpu.add(t, [total, 3, 8, 2, 8])
        self.assertEqual([p[1] for p in cpu.samples], [None, None, 100])

    def test_process_per_gpu_and_pid_reuse(self):
        row = [0, 43, "train", 100, 110, 7]
        current = update_processes({}, 1, [row, [1, *row[1:]]])
        self.assertEqual(len(current), 2)
        current = update_processes(current, 2, [row])
        self.assertEqual(len(current[0, 43, 7, "train"].samples), 2)
        current = update_processes(current, 3, [[0, 43, "train", 10, None, 8]])
        self.assertEqual(list(current[0, 43, 8, "train"].samples), [(3, 10, None)])
        self.assertEqual(update_processes(current, 4, []), {})

    def test_auto_ports_and_multi_instance(self):
        Server("a", "gpu.lab", "test").config(Board("run", 0, 0)).validate()
        with patch("monitor.run_json", side_effect=[[7123], [], [6007, 7001]]):
            self.assertEqual(existing_port(None), 7123)
            self.assertEqual(existing_port(None), 6006)
            with self.assertRaises(ValueError):
                existing_port(None)

    def test_equivalent_hosts(self):
        self.assertEqual(endpoint("2001:0db8::1", 22), endpoint("2001:db8::1", 22))
        self.assertNotEqual(endpoint("gpu.lab", 2201), endpoint("gpu.lab", 22))

    def test_sftp_rejects_unsafe_names(self):
        for name in ["..", "/etc", r"a\b", "a:b", "../a", ""]:
            with self.assertRaises(ValueError):
                safe_name(name)
        self.assertEqual(safe_name("模型 1"), "模型 1")
