import os
import socket
import subprocess
import sys
import tempfile
import threading
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtWidgets import QApplication
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest

from app import Node, Window, application
from boards.port_allocator import bind, switch
from desktop import Tray, data_root
from instance import Instance
from dialogs import BoardEditor
from fleet import Server, Board
from session import Config, Tunnel
from tasks.operations import PROGRAM, local_info
from tasks.process_history import ProcessHistory
from tasks.task_panel import Ports, Processes
from telemetry import Host
from transfer.transfer_worker import copy_batch


class LocalClient:
    lstat = staticmethod(os.lstat)
    rename = staticmethod(os.rename)
    posix_rename = staticmethod(os.replace)
    remove = staticmethod(os.remove)
    mkdir = staticmethod(os.mkdir)

    def open(self, path, mode):
        return open(path, "xb" if mode == "wx" else "rb")


class TransferTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.src = Path(tmp.name) / "source"
        self.dst = Path(tmp.name) / "dest"
        self.src.mkdir()
        self.dst.mkdir()
        self.srcfile = self.src / "demo.txt"
        self.dstfile = self.dst / "demo.txt"
        self.srcfile.write_bytes(b"x" * 900000)
        self.dstfile.write_bytes(b"original")
        self.stop = threading.Event()
        self.pause = threading.Event()
        self.client = LocalClient()
        self.reports = []

    def send(self, action, upload=True, report=None):
        return copy_batch(
            self.client,
            upload,
            self.src.as_posix(),
            self.dst.as_posix(),
            ["demo.txt"],
            self.stop,
            report or (lambda *x: self.reports.append(x)),
            pause=self.pause,
            resolve=lambda *_: (action, True),
        )

    def test_all_conflicts_and_download(self):
        self.assertEqual(self.send("skip"), 0)
        self.send("both")
        self.assertEqual((self.dst / "demo (1).txt").stat().st_size, 900000)
        self.assertRaises(InterruptedError, self.send, "cancel")
        self.assertEqual(self.dstfile.read_bytes(), b"original")
        self.send("overwrite", False)
        self.assertEqual(self.dstfile.read_bytes(), self.srcfile.read_bytes())
        self.assertEqual(self.reports[-1][:2], (900000, 900000))

    def test_pause_and_resume(self):
        halted = threading.Event()

        def report(*values):
            if not halted.is_set():
                self.pause.set()
                halted.set()

        worker = threading.Thread(
            target=lambda: self.send("overwrite", report=report), daemon=True
        )
        worker.start()
        self.assertTrue(halted.wait(3))
        self.assertTrue(worker.is_alive())
        self.assertEqual(self.dstfile.read_bytes(), b"original")
        self.pause.clear()
        worker.join(3)
        self.assertEqual(self.dstfile.read_bytes(), self.srcfile.read_bytes())
        self.assertFalse(list(self.dst.glob("*.part")))

    def test_failed_copy_keeps_original(self):
        self.assertRaises(
            InterruptedError, self.send, "overwrite", True, lambda *_: self.stop.set()
        )
        self.assertEqual(self.dstfile.read_bytes(), b"original")
        self.assertEqual(len(list(self.dst.iterdir())), 1)

    def test_concurrent_target_changes(self):
        with self.assertRaises(OSError):
            self.send(
                "overwrite",
                report=lambda *_: self.dstfile.write_bytes(b"updated externally"),
            )
        self.assertEqual(self.dstfile.read_bytes(), b"updated externally")


class TaskTests(unittest.TestCase):
    def test_pid_and_rss_samples(self):
        h = Host()
        history = ProcessHistory()
        rule = [["pid", "88"]]
        for i in range(5100):
            matches = [[0, 88, 500, "training", "R", i, 4, 123]]
            h.update([None, [], rule, [[88, 500]], matches, True], rule, i)
            history.sample(
                h, rule, [[0, 88, "a", 30, 123, 500], [1, 88, "a", 21, 123, 500]], i, ""
            )
        points = next(iter(history.lines.values()))
        self.assertLessEqual(len(points), 3601)
        self.assertEqual(points[-1], (5099, 51, 123))
        history.prune([])
        self.assertFalse(history.lines)

    def test_auto_and_manual_binding(self):
        with socket.socket() as busy:
            busy.bind(("127.0.0.1", 0))
            busy.listen()
            port = busy.getsockname()[1]
            cfg = Config("test", "local", local=0, last_local=port)
            with bind(Tunnel, None, cfg) as t:
                self.assertNotEqual(t.server_address[1], port)
            with self.assertRaises(ValueError):
                bind(Tunnel, None, replace(cfg, local=port))
            self.assertFalse(local_info(port).get("free"))

    def test_local_switch_rolls_back(self):
        cfg = Config("test", "local", local=16006)
        task = Mock(cfg=cfg, stop=threading.Event())
        old = Mock()
        trial = Mock()
        trial.ready.return_value = False
        with (
            patch("boards.port_allocator.background"),
            patch("boards.port_allocator.time.sleep"),
        ):
            self.assertRaises(
                RuntimeError,
                switch,
                task,
                old,
                replace(cfg, local=16007),
                Mock(return_value=trial),
            )
            old.shutdown.assert_not_called()
            trial.shutdown.assert_called_once()
            self.assertEqual(task.cfg.local, 16006)
            trial.ready.return_value = True
            self.assertIs(
                switch(task, old, replace(cfg, local=16007), Mock(return_value=trial)),
                trial,
            )
            self.assertEqual(task.cfg.local, 16007)
            old.shutdown.assert_called_once()

    @unittest.skipUnless(sys.platform.startswith("linux"), "Linux process APIs")
    def test_real_owned_listener_and_rechecked_identity(self):
        ns = {}
        exec(PROGRAM, ns)
        proc = subprocess.Popen(
            [
                sys.executable,
                "-u",
                "-c",
                "import socket,time;s=socket.socket();s.bind(('127.0.0.1',0));s.listen();print(s.getsockname()[1]);time.sleep(30)",
            ],
            stdout=subprocess.PIPE,
        )
        with proc:
            try:
                port = int(proc.stdout.readline())
                row = ns["inspect_port"](port)
                self.assertEqual(row["pid"], proc.pid)
                self.assertEqual(row["cwd"], os.getcwd())
                ns["act"](dict(row, start=0), port, False)
                self.assertIsNone(proc.poll())
                ns["act"](row, port, False)
                proc.wait(5)
                self.assertTrue(ns["inspect_port"](port)["free"])
            finally:
                if proc.poll() is None:
                    proc.terminate()

    def test_portable_and_install_paths(self):
        with (
            tempfile.TemporaryDirectory() as temp,
            patch.object(sys, "frozen", True, create=True),
            patch.object(sys, "executable", str(Path(temp) / "RemoteAnything")),
            patch.dict(
                os.environ, {"LOCALAPPDATA": temp, "XDG_DATA_HOME": temp, "APPDIR": ""}
            ),
        ):
            self.assertEqual(data_root(), Path(temp).resolve())
            (Path(temp) / "installed.flag").touch()
            self.assertEqual(data_root(), Path(temp) / "RemoteAnything")
            (Path(temp) / "portable.flag").touch()
            self.assertEqual(data_root(), Path(temp).resolve())


class PanelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or application()

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.w = Window(root, root)
        self.n = Node(Server("lab", "192.0.2.25", "demo"))
        self.w.nodes.append(self.n)
        self.w.show()
        self.app.processEvents()

    def tearDown(self):
        self.n.conn = None
        self.w.tray = None
        self.w.exit_app()
        self.w.deleteLater()
        self.app.processEvents()
        self.tmp.cleanup()

    def test_members_empty_registered_and_directory_search(self):
        from ops.views import View
        from i18n import tr
        from PySide6.QtWidgets import QPushButton

        registry = []
        self.n.state = "在线"
        with (
            patch.object(self.w.ops, "collect"),
            patch.object(self.w.ops, "members", return_value=registry),
        ):
            panel = View(self.w, self.n, 11)
            self.addCleanup(panel.deleteLater)
            self.assertEqual(panel.blank.text(), tr("登记远端目录后查看成员资源"))
            self.assertFalse(panel.member_guide.isHidden())
            self.assertTrue(
                any(
                    b.text() == tr("登记目录") and b.isEnabled()
                    for b in panel.findChildren(QPushButton)
                )
            )
            registry.extend(
                [
                    {"name": "Amy", "path": "/work/vision", "size": 2**30},
                    {"name": "Bo", "path": "/work/control", "size": 2**31},
                ]
            )
            panel.live()
            self.assertEqual(panel.list.topLevelItemCount(), 2)
            for query, count in [("VISION", 1), ("Bo", 1), ("absent", 0), ("", 2)]:
                panel.search.setText(query)
                panel.live()
                self.assertEqual(panel.list.topLevelItemCount(), count, query)
                self.assertEqual(panel.blank.isHidden(), count > 0)
                self.assertTrue(panel.member_guide.isHidden())
                if not count:
                    self.assertEqual(
                        panel.blank.text(), tr("暂无匹配成员，试试其他名称或目录")
                    )

    def test_history_and_audit_callbacks_do_not_read_task_filters(self):
        from ops.views import View
        from i18n import tr

        with (
            patch.object(self.w.ops, "collect"),
            patch.object(self.w.ops, "submit", return_value=True) as submit,
        ):
            for page, empty, title in (
                (12, ([], [], None), "暂无历史，开启持续记录后将自动保存"),
                (14, [], "暂无处置记录"),
            ):
                panel = View(self.w, self.n, page)
                self.addCleanup(panel.deleteLater)
                submit.call_args.args[2](empty)
                self.assertEqual(panel.blank.text(), tr(title))
                self.assertFalse(panel.querying)
                panel.search.setText("missing")
                panel.update_rows()
                submit.call_args.args[2](empty)
                self.assertEqual(panel.blank.text(), tr("暂无匹配记录，请调整筛选条件"))
                panel.search.clear()
                panel.update_rows()
                submit.call_args.args[2](empty)
                self.assertEqual(panel.blank.text(), tr(title))

    def test_process_tree_keeps_ancestors_and_identity(self):
        from tasks.task_panel import Processes

        panel = Processes(self.w, self.n)

        def row(pid, ppid):
            return dict(
                pid=pid,
                ppid=ppid,
                start=pid,
                uid=10,
                name="worker" + str(pid),
                user="train",
                cpu=5,
                rss=42,
                since=100,
                cwd="/data",
            )

        panel.fill([row(3, 2), row(1, 0), row(2, 1), row(8, 0)])
        self.assertEqual(panel.grid.topLevelItemCount(), 4)
        panel.hierarchical.setChecked(True)
        self.assertEqual(panel.grid.topLevelItemCount(), 2)
        panel.find.setText("worker3")
        child = panel.items[0]
        self.assertFalse(child.parent().isHidden())
        self.assertTrue(child.parent().isExpanded())
        self.assertTrue(panel.items[3].isHidden())
        child.setSelected(True)
        self.assertEqual(panel.selected()[0]["pid"], 3)
        panel.hierarchical.setChecked(False)
        self.assertEqual(panel.grid.topLevelItemCount(), 4)
        self.assertFalse(panel.selected())
        panel.deleteLater()

    def test_task_table_and_timed_notification(self):
        from ops.views import Toast, toast, HEADS, AdaptiveGrid
        from notifications import Event, Message

        for page, columns in AdaptiveGrid.priorities.items():
            self.assertLess(max(columns), len(HEADS[page]))
        w, n = self.w, self.n
        w.activate(n, 2)
        w.resize(880, 625)
        self.app.processEvents()
        toast(w, n, Message("lab", "demo", Event.DISK, "12:34:56", detail="disk"))
        c = w.findChild(Toast)
        self.assertEqual(w.width() - c.geometry().right(), 17)
        self.assertEqual(w.height() - c.geometry().bottom(), 17)
        c.paused = True
        before = c.remaining
        c.last -= 6
        c.count()
        self.assertEqual(c.remaining, before)
        c.paused = False
        c.last -= 6
        c.count()
        self.assertTrue(c.isHidden())
        self.assertFalse(c.timer.isActive())

    def test_process_management_preserves_monitor_and_ports_on_switch(self):
        w, n = self.w, self.n
        from PySide6.QtWidgets import QPushButton
        from tasks.launch import Launches

        def monitor():
            self.assertIsNotNone(w.findChild(Launches))
            next(
                b
                for b in w.root.findChildren(QPushButton)
                if b.text().strip() == "进程监视"
            ).click()
            self.assertIn(n, w.watch_fields)

        w.activate(n, 2)
        monitor()
        self.assertFalse(w.findChildren(Ports))
        w.view(7)
        self.assertNotIn(n, w.watch_fields)
        panel = w.findChild(Ports)
        panel.rows[0][1].setText("6010")
        w.view(2)
        monitor()
        self.assertEqual(n.port_values[0], "6010")
        self.assertEqual(w.page, 2)

    def test_language_switch_keeps_values_and_selection(self):
        from i18n import change_language
        from PySide6.QtWidgets import QPushButton

        w, n = self.w, self.n
        n.server.name = "训练机"
        w.save()
        w.manager.choose([n], True)
        w.form.load_server(n)
        w.form.password.setText("synthetic")
        try:
            change_language(w, "en")
            self.assertEqual(w.form.auth.currentText(), "Password")
            self.assertEqual(w.menuBar().actions()[0].text(), "Settings")
            self.assertEqual(w.form.name.text(), "训练机")
            self.assertEqual(w.form.password.text(), "synthetic")
            self.assertEqual(w.manager.picked, {n})
            self.assertIn(
                "Connect to server",
                [b.text() for b in w.form.findChildren(QPushButton)],
            )
            self.assertEqual(w.preferences.value("language"), "en")
            w.activate(n, 2)
            nav = w.navigation[2]
            self.assertEqual(nav.accessibleName(), "Process management")
            if w.auto_fold or w.sidebar_compact:
                self.assertEqual(nav.text(), "")
                self.assertFalse(nav.icon().isNull())
            else:
                self.assertEqual(nav.text().strip(), nav.accessibleName())
        finally:
            change_language(w, "zh")
        self.assertEqual(w.menuBar().actions()[0].text(), "设置")
        self.assertEqual(w.form.auth.currentText(), "密码登录")
        self.assertEqual(w.page, 2)

    def test_single_instance_and_relaunch(self):
        name = "RA-test-" + Path(self.tmp.name).name
        main = Instance(name)
        other = Instance(name)
        try:
            self.assertTrue(main.start())
            self.w.hide()
            main.ready(self.w.restore_window)
            self.assertFalse(other.start())
            QTest.qWait(120)
            self.assertTrue(self.w.isVisible())
            main.close()
            self.assertTrue(other.start())
        finally:
            main.close()
            other.close()

    def test_connection_icon_counts_only_online_servers(self):
        w, n = self.w, self.n
        with patch.object(Tray, "show"):
            w.tray = Tray(w)
            w.hide()
            for state, online in [
                ("连接中", False),
                ("重连中", False),
                ("在线", True),
                ("连接中", False),
                ("连接失败", False),
            ]:
                n.state = state
                w.dirty = True
                w.events()
                self.assertEqual(w.has_online, online)
                self.assertEqual(w.tray.icon().cacheKey(), w.windowIcon().cacheKey())
                self.assertEqual(
                    w.windowIcon().cacheKey(),
                    (w.online_icon if online else w.normal_icon).cacheKey(),
                )
            w.tray = None

    def test_tray_close_restore(self):
        w = self.w
        with (
            patch.object(Tray, "show"),
            patch.object(Tray, "isSystemTrayAvailable", return_value=True),
        ):
            w.tray = Tray(w)
            w.preferences.setValue("close", "tray")
            w.close()
            self.assertFalse(w.isVisible())
            self.assertTrue(w.timer.isActive())
            self.assertTrue(any(a.text() == "退出程序" for a in w.tray.menu.actions()))
            w.tray.restore()
            self.assertTrue(w.isVisible())
            with patch.object(Tray, "isSystemTrayAvailable", return_value=False):
                w.close()
                self.assertTrue(w.isMinimized())

    def test_edit_ports(self):
        server = self.n.server
        dlg = BoardEditor(
            self.w, [server], server, Board("exp", 0, 6006, last_local=18900)
        )
        self.assertTrue(dlg.local_auto.isChecked())
        self.assertFalse(dlg.local.isEnabled())
        self.assertEqual(dlg.read().last_local, 18900)
        for i in (True, False):
            for j in (True, False):
                dlg.local_auto.setChecked(i)
                dlg.remote_auto.setChecked(j)
                self.assertEqual(
                    (dlg.read().local, dlg.read().remote),
                    (0 if i else 18900, 0 if j else 6006),
                )
        dlg.remote.clear()
        self.assertRaises(ValueError, dlg.read)

    def test_port_results_are_readonly_and_clear(self):
        panel = Ports(self.w, self.n, 0, 16006)
        item, edit, button = panel.rows[1]
        self.assertFalse(item.flags() & Qt.ItemIsEditable)
        with patch(
            "tasks.task_panel.local_info",
            return_value={"pid": 43, "name": "demo", "cwd": "/test"},
        ):
            panel.check()
            QTest.qWait(240)
        self.assertEqual(item.text(4), "/test")
        edit.setText("16007")
        self.assertEqual(item.text(4), "—")
        self.assertFalse(button.isEnabled())

    def test_process_filter_and_numeric_order(self):
        panel = Processes(self.w, self.n)
        panel.fill(
            [
                dict(
                    pid=i,
                    name=f"job{i}",
                    user="mock",
                    cpu=0,
                    rss=i,
                    since=72000,
                    cwd="/demo",
                    start=i,
                )
                for i in [20, 3]
            ]
        )
        panel.grid.sortItems(0, Qt.AscendingOrder)
        self.assertEqual(panel.grid.topLevelItem(0).text(0), "3")
        panel.find.setText("job20")
        self.assertTrue(panel.grid.topLevelItem(0).isHidden())
