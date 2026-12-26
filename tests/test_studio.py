"""Exercise real Qt chart rendering, notification routing and file formats."""

import csv
import math
import os
import unittest
import time
import zipfile
import xml.etree.ElementTree as ET
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtWidgets import QApplication, QMenu, QLineEdit, QTreeWidget, QScrollArea
from PySide6.QtCore import QPoint, QTimer
from PySide6.QtGui import QContextMenuEvent
from app import application, Window, Node
from dialogs import BoardEditor
from fleet import Board, Server
from training.model import (
    append_points,
    Detector,
    smooth,
    downsample,
    finite_segments,
    stats,
)
from training.export import write
from training.scan import preview
from notifications import Event, notify


class ScalarTests(unittest.TestCase):
    def test_history_then_target_cooldown_and_recovery(self):
        d = Detector()
        cfg = dict(
            high=True, target=True, value=0.8, repeat=2, stall=True, minutes=1, cool=30
        )

        def assess(k, now, initial=False):
            return d.assess([(i, now, v) for i, v in enumerate(k)], now, cfg, initial)

        self.assertFalse(assess([0.9, 0.91, 0.5], 0, True))
        self.assertFalse(assess([0.82], 5))
        self.assertIn("target", assess([0.83], 9))
        self.assertFalse(assess([0.94, 0.7, 0.92, 0.9], 20))
        self.assertIn("invalid", assess([math.inf], 22))
        self.assertIn("stall", assess([], 90))
        self.assertFalse(assess([], 92))
        d.pause()
        self.assertFalse(assess([], 200))
        self.assertIn("target", assess([0.5, 0.9, 0.91], 210))

    def test_purge_and_bounded_history(self):
        a = {("v1", "loss"): [(i, i, i) for i in range(100)]}
        b = append_points(
            a, {"v1": {"loss": [(61, 65, 0.8)]}}, set(), {"v1": {"*": 60}}, per_line=4
        )
        self.assertEqual([p[0] for p in b[("v1", "loss")]], [57, 58, 59, 61])
        self.assertEqual(len(a[("v1", "loss")]), 100)
        self.assertEqual(append_points(b, {}, {"v1"}, {}), {})
        self.assertEqual(stats(b[("v1", "loss")], False, 1)["hit"], 61)

    def test_curves_preserve_raw_observations(self):
        pts = [(i, 100 if i == 700 else 2) for i in range(1001)]
        for method in ("minmax", "lttb"):
            out = downsample(pts, 40, method)
            self.assertLessEqual(len(out), 40)
            self.assertIn((700, 100), out)
            self.assertEqual([out[0], out[-1]], [pts[0], pts[-1]])
        self.assertEqual(smooth(pts, "ema", 0.5)[700][1], 51)
        self.assertEqual(pts[700][1], 100)
        self.assertEqual(
            len(list(finite_segments([(1, 1, 2), (2, 2, math.nan), (3, 3, 4)]))), 2
        )


class StudioTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or application()

    def setUp(self):
        self.tmp = TemporaryDirectory()
        root = self.root = Path(self.tmp.name)
        self.w = w = Window(root, root)
        self.s = w.training
        w.preferences.setValue("train/disk", False)
        self.n = n = Node(
            Server(
                "Demo",
                "192.0.2.2",
                "train",
                boards=[Board("Run", 0, 0, logdir="/work/run")],
            )
        )
        w.nodes.append(n)
        n.state = "在线"
        src = self.src = self.s.get(n, n.jobs[0])
        src.timestamp = time.time()
        src.files = 2
        src.points = {
            (name, "train/loss"): [(0, 100, 4), (5, 110, 0.2)]
            for name in ["=unsafe", "B"]
        }
        w.resize(1360, 918)
        w.show()
        w.activate(n, 1)
        self.app.processEvents()

    def tearDown(self):
        self.w.exit_app()
        self.w.deleteLater()
        self.app.processEvents()
        self.tmp.cleanup()

    def test_final_disconnect_releases_samples_but_retry_preserves_them(self):
        from collections import deque

        w, n = self.w, self.n
        n.history.lines["pid"] = deque([(0, 1, 2)])
        n.history.ended.add(("name", "python"))
        n.recover = True
        n.error = "connection lost"
        n.conn = Mock(retryable=True)
        w.node_event(n, "offline", None)
        self.s._sync_jobs()
        self.assertTrue(n.retry_at)
        self.assertIn(self.src.key, self.s.pool)
        self.assertTrue(n.history.lines)
        w.toggle(n)
        self.assertFalse(n.history.lines or n.history.ended)
        self.assertTrue(self.src.cancel.is_set())
        self.assertTrue(n.jobs)
        self.assertTrue(all(not s.points for s in self.s.pool.values()))

    def test_process_budget_redistributes_short_streams(self):
        from collections import deque

        from tasks.process_history import ProcessHistory

        histories = [ProcessHistory(), ProcessHistory()]
        histories[0].lines["short"] = deque([10])
        for history in histories:
            history.lines["long"] = deque(range(10))
        ProcessHistory.balance(histories, budget=7)
        self.assertEqual(list(histories[0].lines["short"]), [10])
        for history in histories:
            self.assertEqual(list(history.lines["long"]), [7, 8, 9])

    def test_compact_dashboard_stays_within_the_viewport(self):
        self.w.resize(930, 690)
        self.app.processEvents()
        self.w.render()
        self.app.processEvents()
        self.assertTrue(self.s.compact)
        self.assertEqual(self.w.scroll.horizontalScrollBar().maximum(), 0)
        self.assertEqual(self.s.columns(), 1)

    def test_dashboard_cards_share_top_and_bottom_edges(self):
        w, studio = self.w, self.s
        root = w.scroll.widget()

        def top(widget):
            return widget.mapTo(root, QPoint(0, 0)).y()

        for tag in ("train/lr", "val/accuracy", "val/loss"):
            self.src.points[("B", tag)] = [(0, 100, 2), (5, 110, 1)]
        for size in [(1260, 850), (1440, 960)]:
            w.resize(*size)
            self.app.processEvents()
            for focus in (None, "train/loss"):
                self.src.focus = focus
                w.render(False)
                self.app.processEvents()
                tree = next(t for t in root.findChildren(QTreeWidget) if t.isVisible())
                side = tree.parentWidget()
                first = studio.charts[0].parentWidget()
                last = (studio.table if focus else studio.charts[-1]).parentWidget()

                self.assertEqual(top(side), top(first))
                self.assertEqual(top(side) + side.height(), top(last) + last.height())
                self.assertEqual(w.scroll.horizontalScrollBar().maximum(), 0)
        w.resize(930, 690)
        self.src.focus = None
        self.app.processEvents()
        w.render(False)
        self.app.processEvents()
        pane = next(p for p in root.findChildren(QScrollArea) if p.isVisible())
        bar = pane.verticalScrollBar()
        self.assertGreater(bar.maximum(), 0)
        bar.setValue(70)
        w.render()
        for _ in range(3):
            self.app.processEvents()
        current = next(p for p in root.findChildren(QScrollArea) if p.isVisible())
        self.assertEqual(current.verticalScrollBar().value(), 70)

    def test_runs_switch_zoom_and_export(self):
        self.assertTrue(self.s.viewing)
        self.s.focus("train/loss")
        self.assertEqual(self.s.table.rowCount(), 2)
        self.assertEqual(self.s.table.columnCount(), 6)
        chart = self.s.charts[0]
        self.s.zoom((1, 5))
        self.assertEqual(chart.left, 1)
        self.assertEqual(chart.right, 5)
        self.s.zoom(None)
        self.assertFalse(chart.grab().isNull())

        def file(s):
            return self.root / ("chart." + s)

        for suffix in ["svg", "png", "pdf", "xlsx", "csv", "tex"]:
            write(chart, suffix, file(suffix))
            self.assertGreater(file(suffix).stat().st_size, 50)
        self.assertTrue(ET.parse(file("svg")).getroot().tag.endswith("svg"))
        self.assertTrue(file("pdf").read_bytes().startswith(b"%PDF"))
        self.assertIn("tabular", file("tex").read_text("utf-8"))
        with zipfile.ZipFile(file("xlsx")) as z:
            sheet = z.read("xl/worksheets/sheet1.xml")
            self.assertNotIn(b"<f>", sheet)
        with file("csv").open(encoding="utf-8-sig") as f:
            rows = list(csv.reader(f))
            self.assertEqual(rows[1][0], "'=unsafe")
            self.assertEqual(rows[2][-1], "0.2")
        self.s.switch(True)
        self.assertFalse(self.s.viewing)
        self.s.switch(False)
        self.assertIs(self.s.current, self.src)
        self.assertIsNone(self.n.jobs[0].worker)

    def test_new_job_and_preview_do_not_start_service(self):
        editor = BoardEditor(self.w, [self.n.server], self.n.server)
        self.assertFalse(editor.auto.isChecked())
        editor.deleteLater()
        with patch("training.scan.Reader") as reader:
            reader.return_value.read.return_value = {"run": {"loss": [(1, 1, 0.5)]}}
            QTimer.singleShot(250, lambda: self.app.activeModalWidget().accept())
            preview(self.w, Mock(), "/work/run")
            reader.return_value.read.assert_called_once()
        self.assertIsNone(self.n.jobs[0].worker)

    def test_notifications_obey_quiet_hours_and_categories(self):
        w = self.w
        w.hide()
        old = w.tray
        w.tray = Mock()
        try:
            w.preferences.setValue("notify/quiet", True)
            with (
                patch(
                    "notifications.QSystemTrayIcon.supportsMessages", return_value=True
                ),
                patch("notifications.time.localtime", return_value=time.gmtime(82800)),
            ):
                notify(w, self.n, Event.THRESHOLD, "test", "complete")
                w.tray.showMessage.assert_not_called()
                self.assertEqual(len(w.notice.entries), 1)
                notify(w, self.n, Event.OOM, "test", "oom")
                w.tray.showMessage.assert_called_once()
                w.preferences.setValue("notify/training", False)
                notify(w, self.n, Event.OOM, "test", "oom")
                self.assertEqual(len(w.notice.entries), 2)
        finally:
            w.tray = old

    def test_context_menu_masks_password_and_allows_paste(self):
        v = QLineEdit(self.w)
        v.setText("test")
        v.setEchoMode(QLineEdit.Password)
        v.selectAll()
        QApplication.clipboard().setText("hello")
        e = QContextMenuEvent(QContextMenuEvent.Mouse, QPoint(2, 2), QPoint(60, 60))
        with patch.object(QMenu, "popup"):
            self.assertTrue(self.w.edits.eventFilter(v, e))
        actions = {a.text().split("\t")[0]: a for a in v.findChild(QMenu).actions()}
        self.assertFalse(actions["剪切"].isEnabled())
        self.assertFalse(actions["复制"].isEnabled())
        self.assertTrue(actions["粘贴"].isEnabled())
        actions["粘贴"].trigger()
        self.assertEqual(v.text(), "hello")
