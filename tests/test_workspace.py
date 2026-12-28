import os
import time
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMessageBox

from app import Window, application
from dashboard import endpoint
from files import safe_name
from fleet import Board, Server, load_profiles
from monitor import CPU, existing_port, group_processes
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
            (self.form.name, "训练主机"),
            (self.form.user, "LICE"),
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
            (self.form.host, "PU.L"),
            (self.form.user, "lice"),
        ]:
            self.form.clear_fields()
            field.setFocus()
            QTest.qWait(60)
            QTest.mouseClick(field, Qt.LeftButton)
            QTest.keyClicks(field, part[:3])
            popup = field.completer().popup()
            self.assertFalse(popup.isVisible())
            QTest.keyClicks(field, part[3:])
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
        listing = w.gateway.listing
        self.assertEqual(listing.topLevelItemCount(), 3)
        self.assertFalse(listing.rootIsDecorated())
        self.assertEqual(
            listing.topLevelItem(2).text(0), "IP：192.0.2.40   User：alice   Port：22"
        )
        self.assertEqual(listing.topLevelItem(2).childCount(), 0)
        w.tabs.manager.click()
        tree = w.manager.map
        self.assertEqual(len(w.nodes), 3)
        self.assertEqual(tree.branches[()].title, "服务器")
        self.assertEqual(len(tree.leaves), 3)
        self.assertEqual(len(tree.branches[("192.0.2.40",)].nodes), 3)
        self.assertEqual(
            [n.server.ssh for n in tree.branches[("192.0.2.40", "alice")].nodes],
            [22, 2222],
        )
        self.assertEqual(w.nodes[2].server.name, "192.0.2.40-alice-22")
        for n in w.nodes:
            n.conn = object()
        f.host.setText("192.0.2.40")
        f.user.setText("alice")
        f.ssh.setValue(22)
        f.submit()
        self.assertIs(w.filter, w.nodes[2])
        self.assertEqual(w.connect_node.call_count, 3)

    def sample_nodes(self):
        from app import Node

        nodes = [
            Node(Server("", "192.0.2.12", user, port))
            for user, port in (("a", 22), ("a", 2233), ("b", 22))
        ]
        for n in nodes:
            n.server.name = n.server.default_name
        self.w.nodes.extend(nodes)
        self.w.save()
        self.w.show()
        self.app.processEvents()
        return nodes

    def test_management_single_toggle_follows_connection(self):
        from PySide6.QtWidgets import QPushButton

        w = self.w
        a, b, c = self.sample_nodes()
        a.conn = Mock()
        a.state = "在线"
        c.state = "重连中"
        c.retry_at = time.monotonic() + 60
        w.manage()
        self.app.processEvents()
        for n in (a, b, c):
            row, button = w.manager.rows[n]
            self.assertEqual(
                w.manager.table.itemWidget(row, 5).findChildren(QPushButton), [button]
            )
            self.assertTrue(button.isVisible())
            self.assertEqual(button.isChecked(), n is not b)
            self.assertEqual(button.text(), "连接" if n is b else "断开")
        btn = w.manager.rows[b][1]
        btn.click()
        w.connect_node.assert_called_once_with(b)
        self.assertFalse(btn.isChecked())
        b.state = "连接中"
        b.conn = Mock()
        w.render()
        self.assertFalse(btn.isEnabled())
        w.node_event(b, "error", "failed")
        w.node_event(b, "offline", None)
        w.render()
        self.assertTrue(btn.isEnabled())
        self.assertFalse(btn.isChecked())
        self.assertEqual(btn.text(), "连接")
        b.conn = Mock()
        b.state = "在线"
        w.render()
        self.assertTrue(btn.isChecked())
        self.assertEqual(btn.text(), "断开")
        btn.click()
        b.conn.cancel.assert_called_once()
        w.node_event(b, "offline", None)
        w.render()
        self.assertEqual(btn.text(), "连接")
        self.assertFalse(btn.isChecked())
        w.manager.rows[c][1].click()
        self.assertFalse(c.retry_at)
        self.assertEqual(w.manager.rows[c][1].text(), "连接")

    def test_multi_select_and_credential_cancel(self):
        a, b, c = self.sample_nodes()
        w = self.w
        w.tabs.manager.click()
        m = w.manager
        root = m.map.branches[()]
        user = m.map.branches[("192.0.2.12", "a")]
        QTest.mouseClick(user, Qt.LeftButton)
        self.assertEqual(m.picked, {a, b})
        self.assertEqual(root.checkState(), Qt.PartiallyChecked)
        self.assertEqual(m.rows[b][0].checkState(0), Qt.Checked)
        m.rows[b][0].setCheckState(0, Qt.Unchecked)
        self.assertEqual(user.checkState(), Qt.PartiallyChecked)
        root.click()
        self.assertEqual(m.picked, {a, b, c})
        c.conn = Mock()
        c.state = "在线"
        w.render()
        self.assertEqual(m.picked, {a, b, c})
        w.credentials = Mock(side_effect=["sample", None])
        m.connect.click()
        self.assertEqual(w.tabs.count(), 2)
        self.assertIs(w.filter, a)
        w.connect_node.assert_called_once_with(a, secret="sample", render=False)
        self.assertEqual(w.tabs.index(b), -1)
        self.assertGreaterEqual(w.tabs.index(c), 0)

    def test_tabs_preserve_panel_and_close_only_target(self):
        a, b, c = self.sample_nodes()
        w = self.w
        for n in (a, b):
            n.conn = Mock()
            n.state = "在线"
        w.open_nodes([a, b])
        w.view(1)
        w.window_change(900)
        self.app.processEvents()

        def switch(n):
            QTest.mouseClick(
                w.tabs, Qt.LeftButton, pos=w.tabs.tabRect(w.tabs.index(n)).center()
            )
            self.app.processEvents()

        switch(b)
        self.assertEqual(w.page, 0)
        self.assertEqual(w.seconds, 60)
        w.view(2)
        w.tabs.moveTab(1, 0)
        w.tabs.manager.click()
        self.assertIs(w.screens.currentWidget(), w.manager)
        switch(b)
        self.assertIs(w.filter, b)
        self.assertEqual(w.page, 2)
        switch(a)
        self.assertEqual((w.page, w.seconds), (1, 900))
        self.assertIn(a.server.display, w.tabs.accessibleTabName(w.tabs.index(a)))
        w.open_nodes([b, a])
        self.assertEqual(w.tabs.count(), 2)
        w.tabs.close_tab(w.tabs.index(b))
        b.conn.cancel.assert_not_called()
        a.conn.cancel.assert_not_called()
        self.assertIs(w.filter, a)
        self.assertEqual(w.page, 1)
        w.tabs.close_tab(w.tabs.index(a))
        self.assertIs(w.screens.currentWidget(), w.manager)
        self.assertEqual(w.tabs.count(), 0)
        self.assertEqual(len(load_profiles(w.file)), 3)

    def test_rename_only_from_manager(self):
        from PySide6.QtWidgets import QPushButton

        w = self.w
        a, b, c = self.sample_nodes()
        key = w.log_key(a)
        a.conn = Mock()
        a.state = "在线"
        item = w.gateway.items[a]
        self.assertIsNone(
            w.gateway.listing.itemWidget(item, 0).findChild(QPushButton, "rename")
        )
        old = a.server.name
        w.enter(a)
        w.view(1)
        self.app.processEvents()
        with patch("app.QInputDialog.getText") as prompt:
            QTest.mouseClick(w.tabs, Qt.LeftButton, pos=w.tabs.tabRect(0).center())
            prompt.assert_not_called()
        self.assertEqual(w.tabs.tabText(0), old)
        w.manage()
        with patch("app.QInputDialog.getText", return_value=("新名称", True)):
            w.manager.table.itemClicked.emit(w.manager.rows[a][0], 4)
        self.assertEqual(w.tabs.tabText(0), "新名称")
        self.assertEqual(w.manager.rows[a][0].text(4), "新名称")
        self.assertIn(
            "新名称", w.gateway.items[a].data(0, Qt.AccessibleDescriptionRole)
        )
        self.assertIn("新名称", w.form.model.stringList()[0])
        self.assertEqual(w.page, 1)
        w.tabs.manager.click()
        self.app.processEvents()
        table = w.manager.table
        item = w.manager.rows[a][0]
        with patch("app.QInputDialog.getText", return_value=(" ", True)):
            QTest.mouseClick(
                table.viewport(),
                Qt.LeftButton,
                pos=QPoint(
                    table.columnViewportPosition(4) + 12,
                    table.visualItemRect(item).center().y(),
                ),
            )
        self.assertEqual(a.server.name, "192.0.2.12-a-22")
        self.assertEqual(w.tabs.tabText(0), a.server.default_name)
        self.assertEqual(load_profiles(w.file)[0].name, a.server.default_name)
        self.assertEqual(key, w.log_key(a))
        a.conn.cancel.assert_not_called()
        w.connect_node.assert_not_called()

    def test_switch_waits_for_authentication_and_resets_after_failure(self):
        w = self.w
        a, b, c = self.sample_nodes()
        ctrl = w.gateway.switches[a]
        self.assertGreaterEqual(ctrl.height(), 32)
        self.assertTrue(ctrl.isVisible())
        row = w.gateway.listing.itemWidget(w.gateway.items[a], 0)
        initial = row.styleSheet()
        w.gateway.open_row(w.gateway.items[a], 0)
        w.form.password.setText("synthetic-pass")
        QTest.mouseClick(ctrl, Qt.LeftButton)
        w.connect_node.assert_called_once_with(a, secret="synthetic-pass")
        self.assertFalse(w.form.password.text())
        self.assertFalse(ctrl.isChecked())
        a.conn = Mock()
        a.conn.stop.is_set.return_value = False
        a.state = "连接中"
        w.render()
        self.assertFalse(ctrl.isChecked())
        self.assertEqual(ctrl.text(), "连接中")
        w.node_event(a, "error", "failed test")
        w.node_event(a, "offline", None)
        w.render()
        self.assertFalse(ctrl.isChecked())
        self.assertEqual(ctrl.text(), "未连接")
        self.assertEqual(row.styleSheet(), initial)
        self.assertIn("failed test", ctrl.accessibleDescription())
        a.conn = Mock()
        a.conn.stop.is_set.return_value = False
        a.error = ""
        w.node_event(a, "connected", None)
        w.render()
        self.assertTrue(ctrl.isChecked())
        self.assertNotEqual(row.styleSheet(), initial)
        self.assertFalse(w.gateway.switches[b].isChecked())
        w.gateway.open_row(w.gateway.items[a], 0)
        self.assertIs(w.filter, a)
        a.conn.cancel.assert_not_called()
        w.home(True)
        QTest.mouseClick(ctrl, Qt.LeftButton)
        self.assertIs(w.screens.currentWidget(), w.gateway)
        self.assertEqual(a.state, "断开中")
        self.assertFalse(a.recover)
        a.conn.cancel.assert_called_once()
        self.assertFalse(ctrl.isChecked())
        w.node_event(a, "offline", None)
        w.render()
        self.assertEqual(row.styleSheet(), initial)

    def test_window_buttons_share_menu_row(self):
        w = self.w
        w.show()
        self.app.processEvents()
        bar = w.menuBar()
        self.assertTrue(w.windowFlags() & Qt.FramelessWindowHint)
        buttons = bar.cornerWidget(Qt.TopRightCorner)
        self.assertGreater(buttons.x(), bar.actionGeometry(bar.actions()[-1]).right())
        self.assertEqual(buttons.geometry().right(), w.width() - 1)
        self.assertEqual(
            [
                b.accessibleName()
                for b in (bar.minimize, bar.maximize, bar.close_button)
            ],
            ["最小化", "最大化", "关闭"],
        )
        QTest.mouseClick(bar.maximize, Qt.LeftButton)
        self.app.processEvents()
        self.assertTrue(w.isMaximized())
        self.assertEqual(bar.maximize.accessibleDescription(), "还原")
        self.assertFalse(any(h.isVisible() for h in bar.handles))
        QTest.mouseDClick(bar, Qt.LeftButton, pos=QPoint(480, 16))
        self.app.processEvents()
        self.assertFalse(w.isMaximized())
        self.assertEqual(bar.maximize.accessibleDescription(), "最大化")
        self.assertTrue(all(h.isVisible() for h in bar.handles))
        QTest.mouseClick(bar.minimize, Qt.LeftButton)
        self.assertTrue(w.isMinimized())
        w.showNormal()
        with patch("app.choose_close", return_value=None) as ask:
            QTest.mouseClick(bar.close_button, Qt.LeftButton)
            ask.assert_called_once_with(w)
        self.assertTrue(w.isVisible())

    def test_title_drag_and_resize_use_system_operations(self):
        w = self.w
        w.show()
        self.app.processEvents()
        bar = w.menuBar()
        handle = w.windowHandle()
        with patch.object(handle, "startSystemMove") as move:
            QTest.mousePress(bar, Qt.LeftButton, pos=QPoint(465, 14))
            QTest.mouseMove(bar, QPoint(502, 16))
            QTest.mouseRelease(bar, Qt.LeftButton, pos=QPoint(502, 16))
            move.assert_called_once()
        with patch.object(handle, "startSystemResize") as resize:
            for grip in bar.handles:
                QTest.mouseClick(grip, Qt.LeftButton)
                resize.assert_called_with(grip.edges)
            self.assertEqual(resize.call_count, 8)

    def test_app_brand_stays_on_left(self):
        w = self.w
        self.sample_nodes()
        brand = w.menuBar().cornerWidget(Qt.TopLeftCorner)
        self.assertEqual(brand.objectName(), "applicationBrand")
        for navigate in (w.manage, lambda: w.activate("fleet"), w.home):
            navigate()
            self.app.processEvents()
            self.assertTrue(brand.isVisible())
            self.assertLess(
                brand.geometry().right() - brand.layout().contentsMargins().right(),
                w.menuBar().actionGeometry(w.menuBar().actions()[0]).left(),
            )

    def test_name_migration_and_temporary_rename(self):
        import json

        w = self.w
        a, b, c = self.sample_nodes()
        data = json.loads(w.file.read_text(encoding="utf8"))
        data["version"] = 2
        data["servers"][0]["name"] = "192.0.2.12@a"
        data["servers"][1]["name"] = "custom"
        w.file.write_text(json.dumps(data), encoding="utf8")
        legacy = load_profiles(w.file)
        self.assertEqual([x.name for x in legacy[:2]], ["192.0.2.12-a-22", "custom"])
        c.archived = False
        with patch("app.QInputDialog.getText", return_value=("temporary", True)):
            w.rename_server(c)
        self.assertEqual(c.server.name, "temporary")
        self.assertEqual(len(load_profiles(w.file)), 2)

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

    def test_close_tray_remember_and_cancel(self):
        from PySide6.QtCore import QTimer
        from PySide6.QtWidgets import QCheckBox, QPushButton

        w = self.w
        w.show()
        choices = []

        def click(text):
            def handle():
                dlg = QApplication.activeModalWidget()
                dlg.findChild(QCheckBox).setChecked(True)
                buttons = {b.text(): b for b in dlg.findChildren(QPushButton)}
                choices.append(set(buttons))
                if text in buttons:
                    buttons[text].click()
                else:
                    dlg.reject()

            QTimer.singleShot(20, handle)

        w.preferences.setValue("close", "minimize")
        click(None)
        self.assertFalse(w.close())
        self.assertTrue(w.isVisible())
        self.assertEqual(choices, [{"最小化到系统托盘", "直接退出"}])
        w.tray = Mock()
        w.tray.park.side_effect = w.hide
        try:
            click("最小化到系统托盘")
            self.assertFalse(w.close())
            self.assertFalse(w.isVisible())
            self.assertTrue(w.timer.isActive())
            self.assertEqual(w.preferences.value("close"), "tray")
            w.show()
            self.assertFalse(w.close())
            self.assertEqual(w.tray.park.call_count, 2)
        finally:
            w.tray = None
        w.show()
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
        for split in (w.entry_split, w.workspace_split, w.manager_split):
            self.assertEqual(split.count(), 2)
            self.assertFalse(split.childrenCollapsible())
        w.resize(1220, 740)
        self.app.processEvents()
        left = w.entry_split.sizes()[0]
        w.entry_split.moveSplitter(left + 55, 1)
        self.assertNotEqual(w.entry_split.sizes()[0], left)
        self.assertTrue(w.preferences.contains("split/login"))

    def test_live_pid_stats_and_empty_watch_charts(self):
        from visual import Plot

        w = self.w
        a, b, c = self.sample_nodes()
        a.conn = Mock()
        a.conn.stop.is_set.return_value = False
        a.state = "在线"
        a.task_page = 2
        w.activate(a, 2)
        t = time.time()

        def push(i, vram, rss):
            w.node_event(
                a,
                "processes",
                (
                    t + i,
                    (
                        [i * 100, i * 40, 8, 5, 16],
                        [
                            [2, 13, "/usr/train", vram, rss, 99],
                            [1, 13, "/usr/train", 444, rss, 99],
                        ],
                        "",
                        [None, [], [], [], [], True],
                    ),
                ),
            )
            if w.dirty:
                w.render()

        push(1, 462, 1024)
        table = w.process_tables[a]
        self.assertEqual(table.topLevelItemCount(), 1)
        self.assertEqual(table.items[13].text(3), "444 / 462")
        push(2, 900, 1152)
        self.assertIs(w.process_tables[a], table)
        self.assertEqual(table.items[13].text(3), "444 / 900")
        self.assertEqual(table.items[13].text(4), "1152")
        self.app.processEvents()
        graphs = [p for p in w.findChildren(Plot) if p.isVisible()]
        self.assertEqual(len(graphs), 2)
        self.assertTrue(all(p.traces == [] for p in graphs))
        table.query.setText("train")
        w.watch_fields[a].value.setText("train.py")
        w.node_event(
            a,
            "processes",
            (
                t + 3,
                (
                    [300, 130, 8, 5, 16],
                    [[3, 19, "/env/python", 77, 600, 39]],
                    "",
                    [None, [], [], [], [], True],
                ),
            ),
        )
        self.app.processEvents()
        self.assertIs(w.process_tables[a], table)
        self.assertEqual(table.query.text(), "train")
        self.assertEqual(w.watch_fields[a].value.text(), "train.py")
        self.assertEqual(set(table.items), {19})
        self.assertTrue(table.items[19].isHidden())
        table.query.clear()
        self.assertFalse(table.items[19].isHidden())

    def test_browser_and_no_record_or_disconnect_controls(self):
        from PySide6.QtWidgets import QLabel, QPushButton

        from app import Job

        w = self.w
        a, b, c = self.sample_nodes()
        a.conn = Mock()
        a.state = "在线"
        j = Job(Board("test", 16006, 6006))
        j.worker = Mock(cfg=a.server.config(j.board), managed=None, pid=1876)
        a.jobs = [j]
        w.node_event(a, "connected", None)
        j.worker.stop.is_set.return_value = False
        w.task_event(a, j, "ready", j.worker.cfg.url)
        w.activate(a, 1)
        self.app.processEvents()
        controls = {
            btn.text(): btn for btn in w.findChildren(QPushButton) if btn.isVisible()
        }
        self.assertFalse(set(controls) & {"断开", "保存记录", "软件内打开"})
        self.assertFalse(
            any(
                "Run / Tag" in item.text()
                for item in w.findChildren(QLabel)
                if item.isVisible()
            )
        )
        with patch("board_view.QDesktopServices.openUrl", return_value=True) as opened:
            next(
                btn
                for btn in w.findChildren(QPushButton)
                if btn.isVisible() and btn.accessibleName() == "在本地浏览器打开"
            ).click()
            self.assertEqual(opened.call_args.args[0].toString(), j.worker.cfg.url)
        self.assertIn("在本地浏览器打开", j.instructions)

    def test_network_charts_and_disk_usage(self):
        from host_charts import disk_parts

        w = self.w
        a, b, c = self.sample_nodes()
        a.conn = Mock()
        a.state = "在线"
        t = time.time()
        a.host.network.extend(
            [
                (t - 80, 1048576, 80),
                (t - 10, 1024, 64),
                (t - 8, None, 128),
                (t - 6, 2048, 256),
            ]
        )
        a.host.disks = [["/", 20, 100, 75], ["/mnt/vol", 8, 12, 4]]
        w.activate(a, 0)
        self.app.processEvents()
        charts = w.host_fields[a]
        rx, tx = charts.series
        self.assertEqual(rx[-1].unit, " KiB/s")
        self.assertEqual(tx[-1].unit, " B/s")
        self.assertEqual(rx[-1].data, [[(t - 10, 1)], [(t - 6, 2)]])
        self.assertEqual(
            charts.bars.rows, [("/", 75, 20, 5, 100), ("/mnt/vol", 4, 8, 0, 12)]
        )
        self.assertEqual(disk_parts(["/", 10, 30]), ("/", 20, 10, 0, 30))
        w.window_change(300)
        self.assertEqual(rx[-1].unit, " MiB/s")
        self.assertEqual(len(rx[-1].data), 3)
        w.activate(b, 0)
        self.assertNotIn(a, w.host_fields)

    def test_network_status_distinguishes_sampling_timeout_and_disconnect(self):
        from PySide6.QtWidgets import QLabel

        w = self.w
        n = self.sample_nodes()[0]
        n.conn = Mock()
        n.state = "在线"
        w.activate(n, 0)
        self.app.processEvents()
        charts = w.host_fields[n]
        tx = charts.series[1][2]
        stamp = time.time() - 3

        def sample(counters):
            nonlocal stamp
            stamp += 0.01
            n.host.update([counters, [], [], [], [], True], [], stamp)
            w.tick()

        self.assertIn("采样中", charts.status.text())
        sample([1, 100, 110])
        self.assertIn("采样中", charts.status.text())
        self.assertEqual(tx.text(), "—")
        w.node_event(n, "latency", 12)
        sample([2, 100, 110])
        self.assertIn("SSH 已连接", charts.status.text())
        self.assertIn("12 ms", charts.status.text())
        self.assertEqual(tx.text(), "0.0 B/s")
        w.node_event(n, "latency", None)
        w.tick()
        self.assertIn("探测超时", charts.status.text())
        self.assertNotIn("12 ms", charts.status.text())
        self.assertTrue(n.active)
        w.node_event(n, "latency", 5)
        sample([3, 350, 112])
        self.assertIn("5 ms", charts.status.text())
        self.assertEqual(tx.text(), "2.0 B/s")
        n.host.updated -= 16
        w.tick()
        self.assertIn("采样延迟", charts.status.text())
        self.assertEqual(tx.text(), "—")
        record = snapshot([n], "network", 60)["servers"][0]
        self.assertFalse(record["network_current"])
        self.assertIn("采样延迟", record["connection"][0])
        self.assertNotIn("B/s", record["connection"][1])
        sample(None)
        self.assertIn("速率不可用", charts.status.text())
        self.assertEqual(tx.text(), "—")
        n.state = "重连中"
        w.render()
        self.app.processEvents()
        states = [
            x.text() for x in w.findChildren(QLabel, "networkStatus") if x.isVisible()
        ]
        self.assertEqual(states, ["●  SSH 重连中"])

    def test_snapshot_only_current_samples(self):
        self.submit(QMessageBox.No)
        n = self.w.nodes[0]
        n.state = "在线"
        now = time.time()
        n.cpu.add(now - 80, [500, 200, 8, 5, 16])
        n.cpu.add(now, [600, 220, 8, 6, 16])
        n.host.network.extend([(now - 70, 2, 5), (now, 128, 256)])
        n.host.disks = [["/", 1000, 2100, 1000]]
        rec = snapshot([n], "test", 60)
        loaded = load_record(persist(self.w.record_dir, rec))
        self.assertEqual(loaded["servers"][0]["cpu"], [[now, 80, 6]])
        self.assertEqual(loaded["servers"][0]["network"], [[now, 128, 256]])
        self.assertEqual(loaded["servers"][0]["disks"], [["/", 1000, 2100, 1000]])
        self.assertNotIn("alice", str(loaded))


class MonitoringTests(unittest.TestCase):
    def test_cpu_first_sample_and_counter_reset(self):
        cpu = CPU()
        for t, total in enumerate([20, 10, 30]):
            cpu.add(t, [total, 3, 8, 2, 8])
        self.assertEqual([p[1] for p in cpu.samples], [None, None, 100])

    def test_process_per_gpu_and_pid_reuse(self):
        current = group_processes(
            [[2, 43, "/opt/train", 462, 1024, 7], [1, 43, "train", 444, 1024, 7]]
        )
        self.assertEqual(len(current), 1)
        self.assertEqual(
            current[43].cells(), ("43", "train", "1/2", "444 MiB/462 MiB", "1024 MiB")
        )
        current = group_processes([[0, 43, "new", None, None, 8]])
        self.assertEqual(current[43].cells(), ("43", "new", "0", "—", "—"))
        self.assertEqual(group_processes([]), {})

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
