"""Isolated settings, archive and editor-path regressions. No remote SSH access."""

import os
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import MagicMock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMessageBox
from app import Window, Node, application
from connection import RetryPolicy
from dashboard import set_theme
from fleet import Server
from integration import detect, Editor
from preferences import Preferences
from records import persist


class EditorTests(unittest.TestCase):
    def test_overrides_home_and_path_independently(self):
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch("integration.WIN", True),
            patch("integration.shutil.which", return_value="ssh"),
        ):
            # Windows runners can expose TEMP via an 8.3 alias. Editor paths
            # are resolved to their full form by find_editor().
            root = Path(tmp).resolve()
            for folder in ("env", "manual"):
                base = root / folder
                (base / "resources/app/out").mkdir(parents=True)
                (base / "resources/app/out/cli.js").touch()
                (base / "Code.exe").touch(mode=0o755)
                (base / "bin").mkdir()
                (base / "bin/code.cmd").touch()
                (base / "bin/pycharm64.exe").touch(mode=0o755)
            with (
                patch.dict(
                    os.environ,
                    {
                        "VSCODE_HOME": str(root / "env"),
                        "VSCODE_PATH": "",
                        "PYCHARM_PATH": "",
                        "PYCHARM_HOME": str(root / "env"),
                    },
                ),
                patch("integration.os.get_exec_path", return_value=[]),
                patch.dict("sys.modules", {"winreg": MagicMock()}),
            ):
                result = detect()
                self.assertEqual(result["VS Code"].path, str(root / "env/Code.exe"))
                self.assertEqual(
                    result["PyCharm"].path, str(root / "env/bin/pycharm64.exe")
                )
                result = detect({"VS Code": str(root / "manual/bin/code.cmd")})
                self.assertEqual(result["VS Code"].path, str(root / "manual/Code.exe"))
                self.assertEqual(
                    result["PyCharm"].path, str(root / "env/bin/pycharm64.exe")
                )
                self.assertFalse(
                    detect({"PyCharm": str(root / "missing")})["PyCharm"].path
                )
                with (
                    patch.dict(os.environ, {"VSCODE_HOME": "", "PYCHARM_HOME": ""}),
                    patch(
                        "integration.os.get_exec_path",
                        return_value=[str(root / "manual/bin"), str(root / "env/bin")],
                    ),
                ):
                    self.assertEqual(
                        detect()["VS Code"].path, str(root / "manual/Code.exe")
                    )
                    self.assertEqual(
                        detect()["PyCharm"].path, str(root / "manual/bin/pycharm64.exe")
                    )


class SettingsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or application()

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.w = w = Window(self.root, self.root)
        w.setAttribute(Qt.WA_DontShowOnScreen)
        w.show()
        self.nodes = [
            Node(Server("Lab " + str(i), "server%d.test" % i, "demo", 22 + i))
            for i in range(3)
        ]
        w.nodes.extend(self.nodes)
        w.save()
        self.d = d = Preferences(w)
        d.setAttribute(Qt.WA_DontShowOnScreen)
        d.show()
        self.app.processEvents()

    def tearDown(self):
        self.d.close()
        self.d.deleteLater()
        self.w.exit_app()
        self.w.deleteLater()
        self.app.processEvents()
        self.tmp.cleanup()

    def test_paths_and_reset_automatic(self):
        self.d.list.setCurrentRow(4)
        field = self.d.locations["VS Code"]
        with patch.object(self.w.editors, "refresh") as reload:
            field.setText("C:/manual/Code.exe")
            field.editingFinished.emit()
            self.assertEqual(self.w.preferences.value("ide/vscode"), field.text())
            field.clear()
            self.assertFalse(self.w.preferences.contains("ide/vscode"))
            self.assertEqual(reload.call_count, 2)
        self.w.editors.items = {"VS Code": Editor("C:/auto/Code.exe")}
        self.w.editors.busy = False
        self.w.editors.changed.emit()
        self.assertFalse(field.text())
        self.assertIn("C:/auto", field.placeholderText())

    def test_profile_add_without_connecting(self):
        self.d.list.setCurrentRow(7)

        def enter():
            dlg = QApplication.activeModalWidget()
            dlg.host.setText("lab.example")
            dlg.user.setText("user")
            dlg.ssh.setValue(2208)
            dlg.submit()

        QTimer.singleShot(0, enter)
        with patch.object(self.w, "enter") as connect:
            self.d.archives.add.click()
            connect.assert_not_called()
        self.assertEqual(self.d.archives.table.topLevelItemCount(), 4)
        profile = json.loads(self.w.file.read_text(encoding="utf-8"))["servers"][-1]
        self.assertEqual(profile["name"], "lab.example-user-2208")

    def test_filter_selected_only_and_preserve_active(self):
        self.d.list.setCurrentRow(7)
        view = self.d.archives
        a, b, c = self.nodes
        b.state = "在线"
        b.server.credential_id = "a" * 32
        c.archived = False
        self.w.save()
        view.sync()
        view.all.click()
        self.assertEqual(view.picked, {a, b})
        view.search.setText("server1")
        self.assertEqual(view.picked, {b})
        view.search.clear()
        view.sync()
        with patch("cleanup.confirm", return_value=False):
            view.remove.click()
        self.assertTrue(b.archived)
        with (
            patch("cleanup.confirm", return_value=True),
            patch.object(self.w.vault, "access") as vault,
        ):
            view.remove.click()
            vault.assert_called_once_with(b.server, "a" * 32, "remove")
        self.assertEqual(self.w.nodes, [a, b, c])
        self.assertTrue(b.active)
        self.assertFalse(b.archived)
        self.assertFalse(view.picked)
        self.assertFalse(view.remove.isEnabled())
        self.assertFalse(view.rows[b].data(0, Qt.CheckStateRole))
        self.assertTrue(a.archived)
        profiles = json.loads(self.w.file.read_text(encoding="utf-8"))["servers"]
        self.assertEqual([s["name"] for s in profiles], [a.server.name])
        self.w.view(5)
        self.w.archives.rows[a].setCheckState(0, Qt.Checked)
        self.w.render()
        self.assertEqual(self.w.archives.picked, {a})

    def test_selected_snapshots_only(self):
        a = persist(self.w.record_dir, dict(title="one", time=1, servers=[]))
        b = persist(self.w.record_dir, dict(title="two", time=2, servers=[]))
        self.d.list.setCurrentRow(7)
        view = self.d.archives
        view.kind.setCurrentIndex(1)
        view.rows[a].setCheckState(0, Qt.Checked)
        with patch("cleanup.confirm", return_value=True):
            view.remove.click()
        self.assertFalse(a.exists())
        self.assertTrue(b.exists())
        self.assertEqual(len(self.w.nodes), 3)

    def test_embedded_log_does_not_drop_live_entries(self):
        self.d.list.setCurrentRow(6)
        panel = self.d.log_view
        self.assertTrue(panel.timer.isActive())
        self.w.log("test", "hello", self.nodes[0])
        self.w.flush_logs()
        self.w.log("test", "second", self.nodes[0])
        panel.refresh()
        self.assertIn("hello", panel.viewer.toPlainText())
        self.assertIn("second", panel.viewer.toPlainText())
        self.assertGreater(panel.meter.value(), 0)
        self.d.list.setCurrentRow(0)
        self.assertFalse(panel.timer.isActive())
        self.assertNotIn(panel, self.w.log_views)

    def test_config_cancel_and_restore_preserves_user_data(self):
        w = self.w
        w.radar.configure(dict(w.radar.filters, free=12))
        w.preferences.setValue("close", "exit")
        w.preferences.setValue("ssh/seconds", 86)
        w.preferences.setValue("vaultEnabled", False)
        self.d.locations["VS Code"].setText("C:/bogus/Code.exe")
        w.hosts.write_bytes(b"testing")
        w.log("test", "keep")
        w.flush_logs()
        previous = w.file.read_bytes()
        set_theme(w, "深夜")
        responses = []

        def answer(allowed):
            box = QApplication.activeModalWidget()
            responses.append(
                (box.text(), box.defaultButton().text(), box.informativeText())
            )
            if allowed:
                next(
                    b
                    for b in box.buttons()
                    if box.buttonRole(b) == QMessageBox.DestructiveRole
                ).click()
            else:
                QTest.keyClick(box, Qt.Key_Escape)

        QTimer.singleShot(0, lambda: answer(False))
        self.d.reset_settings()
        self.assertTrue(self.d.isVisible())
        self.assertEqual(w.preferences.value("close"), "exit")
        self.assertIn("格式化当前", responses[0][0])
        self.assertIn("不可复原", responses[0][0])
        self.assertEqual(responses[0][1], "取消")
        QTimer.singleShot(0, lambda: answer(True))
        self.d.reset_settings()
        self.assertFalse(self.d.isVisible())
        self.assertEqual(w.theme, "云白")
        self.assertTrue(w.vault_enabled)
        self.assertFalse(w.preferences.contains("ide/vscode"))
        self.assertFalse(w.preferences.contains("close"))
        self.assertFalse(w.preferences.contains("ssh/seconds"))
        self.assertEqual(w.radar.filters["free"], 0)
        self.assertEqual(w.policy, RetryPolicy())
        self.assertEqual(w.file.read_bytes(), previous)
        self.assertEqual(w.hosts.read_bytes(), b"testing")
        self.assertIn(b"keep", w.logs.path.read_bytes())
