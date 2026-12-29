"""Exercise real Qt chart rendering, notification routing and file formats."""

import csv
import math
import os
import time
import unittest
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import QPoint, Qt, QTimer
from PySide6.QtGui import QContextMenuEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QLineEdit,
    QMenu,
    QTreeWidget,
)

from app import Node, Window, application
from dialogs import BoardEditor
from fleet import Board, Server
from notifications import Event, notify
from training.export import write
from training.model import (
    Detector,
    append_points,
    downsample,
    finite_segments,
    smooth,
    stats,
)
from training.scan import preview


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

    def make_ready(self, job):
        job.worker = Mock(cfg=self.n.server.config(job.board), pid=1742, managed=None)
        job.worker.stop.is_set.return_value = False
        job.state = "运行中"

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
        self.make_ready(n.jobs[0])
        w.activate(n, 1)
        self.s.select(n, n.jobs[0])
        self.app.processEvents()

    def tearDown(self):
        self.w.exit_app()
        self.w.deleteLater()
        self.app.processEvents()
        self.tmp.cleanup()

    def test_instances_compare_and_recovery(self):
        from app import Job
        from training import cache

        s, w, n = self.s, self.w, self.n
        other = Job(Board("Other", 0, 0, logdir="/other"))
        n.jobs.append(other)
        self.make_ready(other)
        n.server.boards.append(other.board)
        second = s.get(n, other)
        second.points = {
            (".", "val/accuracy"): [(0, 99, 0.8)],
            (".", "train/loss"): [(1, 10, 0.1)],
        }
        s.switch(True)
        self.settle_board()
        m = s.manager
        self.assertEqual(len(m.rows), 2)
        self.assertEqual(w.scroll.horizontalScrollBar().maximum(), 0)
        m.search.setText("other")
        self.assertEqual(m.visible_keys, {cache.key(n, other)})
        m.search.clear()

        self.assertFalse(s._displayed(second))
        self.assertFalse(s._displayed(self.src))
        m.compare()
        self.settle_board()
        self.assertEqual(len(s.sources), 2)
        self.assertIn("val/accuracy", s.filters.tag_items)
        self.assertEqual(len(s.series(self.src, "val/accuracy")), 1)
        lines = s.series(self.src, "train/loss")
        self.assertEqual(len(lines), 3)
        self.assertEqual(len(set(c for _, c, _ in lines)), 3)
        s.filters.shared.click()
        self.assertEqual(s.selected_tags(s.current), ["train/loss"])
        s.filters.select_all.click()
        self.assertEqual(s.selected_tags(s.current), ["train/loss", "val/accuracy"])
        self.assertTrue(all(j.worker is not None for j in n.jobs))
        s.switch(True)
        other.worker = None
        other.state = "已停止"
        info = dict(pid=25, birth="88", name="ra-tb-test", port=6010)
        n.conn = Mock()
        n.conn.stop.is_set.return_value = False
        w.node_event(n, "instances", (["/other"], {"/other": info}))
        self.assertEqual(other.state, "待恢复")
        w.node_event(n, "instances", (["/other"], {}))
        n.conn = None
        self.assertEqual(other.state, "已停止")
        w.render(False)

    def test_switch_runtime_saves_only_after_the_old_service_stops(self):
        from PySide6.QtWidgets import QComboBox
        w, n, s = self.w, self.n, self.s
        s.switch(True)
        self.settle_board()
        j = n.jobs[0]
        m = s.manager
        picker = next(x for x in w.findChildren(QComboBox, "instanceRuntime") if x.isVisible())
        self.assertEqual(picker.currentData(), "tmux")
        with patch.object(w, "ask", return_value=False):
            picker.activated.emit(picker.findData("direct"))
        self.assertIsNone(j.restart)
        self.assertEqual(j.state, "运行中")
        n.conn = Mock()
        n.conn.stop.is_set.return_value = False
        try:
            with patch.object(w, "ask",return_value=True), patch.object(w, "start_job") as start:
                m.change_runtime(n, j, "direct")
                self.assertEqual(j.state, "停止中")
                self.assertEqual(j.board.runtime, "tmux")
                self.assertTrue(j.worker.terminate)
                j.worker.stop.set.assert_called_once()
                w.task_event(n,j,"error","未能确认远端停止。")
                w.task_event(n,j,"done",None)
                self.assertEqual(j.board.runtime, "tmux")
                start.assert_not_called()
                self.assertEqual(w.notice.entries[0].status,Event.OPERATION)
                self.make_ready(j)
                j.error = ""
                m.change_runtime(n,j,"direct")
                w.task_event(n,j,"done",None)
                start.assert_called_once_with(n,j)
                self.assertIs(n.server.boards[0],j.board)
                self.assertEqual(j.board.runtime,"direct")
                j.worker=None
                j.state="已停止"
                m.change_runtime(n,j,"tmux")
                self.assertEqual(j.board.runtime,"tmux")
                start.assert_called_once()
                self.make_ready(j)
                j.worker.cfg = Mock(mode="forward")
                self.assertFalse(m.switchable(n,j))
        finally:
            n.conn=None

    def test_tabs_ready_and_server_scope(self):
        from PySide6.QtWidgets import QPushButton

        from app import Job

        w, s, n = self.w, self.s, self.n
        m = s.manager
        s.switch(True)
        first = n.jobs[0]
        first.worker = None
        first.state = "启动中"
        w.render()
        self.settle_board()

        def visible():
            return {
                b.text(): b
                for b in w.findChildren(QPushButton)
                if b.isVisible() and b.text()
            }

        actions = ("打开内置看板", "打开 TensorBoard")
        self.assertTrue(all(not visible()[text].isEnabled() for text in actions))
        self.make_ready(first)
        other = Job(Board("Other", 0, 0, logdir="/other"))
        n.jobs.append(other)
        self.make_ready(other)
        s.get(n, other).points = self.src.points
        w.render()
        self.settle_board()
        self.assertTrue(all(visible()[text].isEnabled() for text in actions))
        self.assertNotIn("全部服务器", visible())
        visible()[actions[0]].click()
        self.settle_board()
        first_token = m.book.current
        self.assertNotIn("添加日志目录", visible())
        self.assertEqual(m.book.entries, [first_token])
        s.filters.search.setText("loss")
        s.primary(n, other)
        self.settle_board()
        second_token = m.book.current
        self.assertNotEqual(second_token, first_token)
        s.primary(n, first)
        self.settle_board()
        self.assertEqual(m.book.current, first_token)
        self.assertEqual(m.book.entries, [first_token, second_token])
        self.assertEqual(s.filters.search.text(), "loss")
        server = Node(
            Server(
                "B",
                "192.0.2.88",
                "train",
                boards=[Board("Run", 0, 0, logdir="/work/run")],
            )
        )
        w.nodes.append(server)
        w.activate(server, 1)
        self.assertFalse(m.book.entries)
        self.assertEqual(m.jobs, [(server, server.jobs[0])])
        w.activate(n, 1)
        self.assertEqual(m.book.current, first_token)
        m.close_tab(first_token)
        m.close_tab(second_token)
        self.assertFalse(m.book.entries)
        self.assertIsNone(m.book.current)
        for j in n.jobs:
            j.worker.stop.set.assert_not_called()
        s.select(n, other)
        other.state = "已停止"
        other.worker = None
        w.render()
        self.settle_board()
        self.assertIsNone(m.book.current)
        self.assertIn("最近使用", visible())

    def test_no_combined_instances_even_without_any_active_connection(self):
        other = Node(
            Server(
                "B", "192.0.2.88", "train", boards=[Board("B", 0, 0, logdir="/work/B")]
            )
        )
        self.w.nodes.append(other)
        self.w.activate("fleet", 0)
        self.w.view(1)
        self.assertIs(self.w.filter, self.n)
        self.assertEqual(self.s.manager.jobs, [(self.n, self.n.jobs[0])])
        self.n.state = "已停止"
        self.w.activate("fleet", 1)
        self.assertIs(self.w.screens.currentWidget(), self.w.manager)

    def test_browser_preference_and_url_isolation(self):
        from PySide6.QtCore import QUrl

        from board_view import show_board
        from training.browser import local_url

        w, j = self.w, self.n.jobs[0]
        with (
            patch("board_view.QDesktopServices.openUrl", return_value=True) as system,
            patch("board_view.browser_executable", return_value="browser") as browser,
            patch(
                "board_view.QProcess.startDetached", return_value=(True, 345)
            ) as launch,
        ):
            for name in ("chrome", "edge"):
                w.preferences.setValue("train/browser", name)
                show_board(w, j)
                browser.assert_called_with(name)
                launch.assert_called_with("browser", [j.worker.cfg.url])
            browser.return_value = None
            with patch.object(w, "ask", return_value=False) as ask:
                show_board(w, j)
                ask.assert_called_once()
                system.assert_not_called()
                ask.return_value = True
                show_board(w, j)
                system.assert_called_once_with(QUrl(j.worker.cfg.url))
            with patch.object(w.training.manager, "open_web") as show:
                w.preferences.setValue("train/browser", "internal")
                show_board(w, j)
                show.assert_called_once_with(j)
                j.state = "启动中"
                show_board(w, j)
                show.assert_called_once()
        self.assertTrue(local_url(QUrl("http://127.0.0.1:16333/#scalars"), 16333))
        for address in (
            "file:///test",
            "http://127.0.0.1:16334",
            "http://user@127.0.0.1:16333",
            "http://192.0.2.1:16333",
        ):
            self.assertFalse(local_url(QUrl(address), 16333))

    def test_failure_summary_distinguishes_cause_from_usage_hint(self):
        from training.instance_detail import summary

        detail = (
            "EnvironmentNameNotFound: Could not find conda environment: missing\n"
            "You can list all discoverable environments with `conda info --envs`."
        )
        self.assertIn("找不到指定的 Conda 环境", summary(detail))
        self.assertIn(
            "找不到指定的 Conda 环境", summary("EnvironmentLocationNotFound: /missing")
        )
        self.assertIn(
            "tmux", summary("tmux: unknown option -- e\nusage: new-session\n[cmd]")
        )
        self.assertEqual(summary("warning\nPermission denied"), "Permission denied")

    def test_web_types_are_reused_without_sharing_tunnel_authority(self):
        from PySide6.QtCore import QObject, QUrl

        from shell_view import _terminal_page_type
        from training.browser import _tunnel_type

        self.assertIs(_terminal_page_type(), _terminal_page_type())
        guard_type = _tunnel_type()
        self.assertIs(guard_type, _tunnel_type())
        parent = QObject()
        first, second = guard_type(16006, parent), guard_type(16007, parent)
        for guard, blocked in ((first, False), (second, True), (first, False)):
            request = Mock()
            request.requestUrl.return_value = QUrl("http://127.0.0.1:16006/data/runs")
            guard.interceptRequest(request)
            if blocked:
                request.block.assert_called_once_with(True)
            else:
                request.block.assert_not_called()

    def test_oversized_tag_groups_do_not_hide_late_matches(self):
        self.w.timer.stop()
        self.w.clock.stop()
        self.src.points = {
            ("run", f"agent/policy/{i:04}"): [(0, 1, i), (2, 3, i)] for i in range(1024)
        }
        self.w.render()
        self.settle_board()
        p = self.s.filters
        p.groups["agent/policy"].setExpanded(True)
        self.assertLessEqual(len(p.tag_items), 128)
        p.select_all.click()
        self.assertEqual(p.tag_count.text(), "1024 / 1024")
        self.assertEqual(len(self.s.charts), 16)
        self.assertLessEqual(len(p.tag_items), 128)
        self.w.render()
        self.settle_board()
        p = self.s.filters
        self.assertLessEqual(len(p.tag_items), 128)
        p.open_node(p.more["agent/policy"])
        self.assertIn("agent/policy/0230", p.tag_items)
        p.match("1023")
        p.open_node(p.tag_items["agent/policy/1023"])
        p.match("")
        self.assertEqual([c.tag for c in self.s.charts], ["agent/policy/1023"])
        self.assertLess(len(p.tag_items), 300)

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
        pane = studio.pane
        bar = pane.verticalScrollBar()
        self.assertGreater(bar.maximum(), 0)
        bar.setValue(70)
        w.render()
        for _ in range(3):
            self.app.processEvents()
        current = studio.pane
        self.assertEqual(current.verticalScrollBar().value(), 70)

    def populate_long_board(self):
        self.w.timer.stop()
        self.w.clock.stop()
        self.src.points = {
            (f"run-{i:02}", f"{group}/loss-{j:02}"): [(0, 1, 3), (1, 2, 1)]
            for i in range(16)
            for group in ("train", "val")
            for j in range(24)
        }
        self.src.config["tags"] = self.src.tags[:10]
        self.w.resize(1260, 850)
        self.w.render()
        self.settle_board()

    def settle_board(self):
        for _ in range(4):
            self.app.processEvents()

    def populate_run_metrics(self, extra=None):
        self.w.timer.stop()
        self.w.clock.stop()
        self.run = "alfworld/2026-12-28"
        self.metrics = [f"cold/skill/metric-{i:02}" for i in range(44)]
        self.src.points = {
            (self.run, tag): [(0, 1, 3), (1, 2, 1)] for tag in self.metrics
        }
        for run, tags in (extra or {}).items():
            for tag in tags:
                self.src.points[run, tag] = [(0, 1, 4)]
        self.src.config.update(runs=[self.run], tags=[self.metrics[37]])
        self.w.render()
        self.settle_board()

    def hit_run(self, run, checkbox=False):
        panel = self.s.filters
        tree = panel.runs
        row = panel.run_items[run]
        tree.scrollToItem(row)
        self.settle_board()
        rect = tree.visualItemRect(row)
        QTest.mouseClick(
            tree.viewport(),
            Qt.LeftButton,
            Qt.NoModifier,
            QPoint(rect.left() + (10 if checkbox else 70), rect.center().y()),
        )
        self.settle_board()

    def test_run_name_selects_all_pages_then_restores_preexisting_manual_filter(self):
        self.populate_run_metrics()
        s, src = self.s, self.src
        panel = s.filters
        self.assertEqual(panel.tag_count.text(), "1 / 44")
        panel.search.setText("metric-37")
        self.hit_run(self.run)
        self.assertEqual(panel.search.text(), "")
        self.assertEqual(panel.tag_count.text(), "44 / 44")
        self.assertTrue(
            all(item.checkState(0) == Qt.Checked for item in panel.tag_items.values())
        )
        self.assertFalse(s.previous_metrics.isEnabled())
        displayed = []
        for i, length in enumerate((16, 16, 12)):
            if i:
                s.next_metrics.click()
                self.settle_board()
            self.assertIs(s.filters, panel)
            self.assertEqual(len(s.charts), length)
            self.assertEqual(panel.tag_count.text(), "44 / 44")
            displayed.extend(c.tag for c in s.charts)
        self.assertEqual(displayed, self.metrics)
        self.assertFalse(s.next_metrics.isEnabled())
        self.assertIn("33–44 / 44", s.metric_range.text())
        self.assertEqual(src.config["tags"], [self.metrics[37]])
        self.w.render()
        self.settle_board()
        self.assertEqual([c.tag for c in s.charts], self.metrics[32:])
        s.filters.tag_items[self.metrics[3]].setCheckState(0, Qt.Unchecked)
        self.assertEqual(s.filters.tag_count.text(), "43 / 44")
        self.assertEqual([c.tag for c in s.charts], self.metrics[33:])
        self.assertNotIn(self.metrics[3], s.selected_tags(src))
        s.filters.restore.click()
        self.settle_board()
        self.assertEqual([c.tag for c in s.charts], [self.metrics[37]])
        self.assertEqual(s.filters.search.text(), "metric-37")
        self.assertFalse(s.filters.restore.isEnabled())
        self.assertFalse(s.pager.isVisible())

    def test_all_metric_controls_fit_short_windows_in_both_locales(self):
        from dashboard import set_theme
        from i18n import change_language

        self.populate_run_metrics({"b": ["cold/skill/metric-01"]})
        self.hit_run(self.run)
        self.hit_run("b", checkbox=True)
        w, s = self.w, self.s
        for code, theme in (("zh", "云白"), ("en", "深夜")):
            change_language(w, code)
            set_theme(w, theme)
            for height in (690, 615):
                w.resize(930, height)
                self.settle_board()
                w.render()
                self.settle_board()
                self.assertTrue(s.filters.runs.isVisible())
                self.assertTrue(s.filters.select_all.isVisible())
                self.assertTrue(s.filters.restore.isEnabled())
                self.assertTrue(s.filters.shared.isEnabled())
                self.assertEqual(w.scroll.horizontalScrollBar().maximum(), 0)
                self.assertEqual(w.scroll.verticalScrollBar().maximum(), 0)
                self.assertEqual(s.filters.tag_count.text(), "44 / 44")
        change_language(w, "zh")
        set_theme(w, "云白")

    def test_run_checkboxes_union_shared_and_exclusive_name_selection(self):
        common = [f"cold/skill/metric-{i:02}" for i in range(40)]
        self.populate_run_metrics({"b": common + ["rollout/extra"], "c": ["other"]})
        s, src = self.s, self.src
        panel = s.filters
        self.hit_run(self.run)
        self.hit_run("b", checkbox=True)
        self.assertEqual(s.chosen(src), [self.run, "b"])
        self.assertEqual(panel.tag_count.text(), "45 / 45")
        self.assertEqual(len(s.charts[0].lines), 2)
        self.assertEqual(len(s.series(src, "rollout/extra")), 1)
        self.assertEqual(len(s.series(src, self.metrics[-1])), 1)
        self.assertTrue(panel.shared.isEnabled())
        panel.shared.click()
        self.assertEqual(panel.tag_count.text(), "40 / 45")
        self.assertEqual(s.selected_tags(src), common)
        panel.shared.click()
        self.assertEqual(panel.tag_count.text(), "45 / 45")
        panel.shared.click()
        self.hit_run("c", checkbox=True)
        self.assertFalse(panel.shared.isEnabled())
        self.assertFalse(s.charts)
        self.assertTrue(s.empty_metrics.isVisible())
        panel.select_all.click()
        self.assertEqual(panel.tag_count.text(), "46 / 46")
        panel.restore.click()
        self.settle_board()
        self.assertEqual(s.chosen(src), [self.run])
        self.assertEqual(panel.tag_count.text(), "1 / 44")
        self.assertFalse(panel.shared.isVisible())
        panel.runs.setCurrentItem(panel.run_items["b"])
        QTest.keyClick(panel.runs, Qt.Key_Return)
        self.assertEqual(s.chosen(src), ["b"])
        self.assertEqual(s.selected_tags(src), common + ["rollout/extra"])
        self.assertEqual(panel.tag_count.text(), "41 / 41")
        with patch("training.filters.controls.edit_run") as edit:
            self.hit_run(self.run, checkbox=True)
            rect = panel.runs.visualItemRect(panel.run_items[self.run])
            QTest.mouseDClick(
                panel.runs.viewport(),
                Qt.LeftButton,
                Qt.NoModifier,
                QPoint(rect.left() + 10, rect.center().y()),
            )
            edit.assert_not_called()
            self.hit_run("b")
            QTest.mouseDClick(
                panel.runs.viewport(),
                Qt.LeftButton,
                Qt.NoModifier,
                panel.runs.visualItemRect(panel.run_items["b"]).center(),
            )
            edit.assert_called_once_with(s, "b")

    def test_live_tag_ownership_changes_reconcile_page_and_keep_scroll(self):
        self.populate_run_metrics({"b": ["rollout/extra"]})
        s, src = self.s, self.src
        self.hit_run(self.run)
        s.next_metrics.click()
        s.next_metrics.click()
        self.settle_board()
        self.s.pane.verticalScrollBar().setValue(70)
        self.s.filters.tags.verticalScrollBar().setValue(100)
        old = src.view_state()
        src.points = {
            ("b" if tag in self.metrics[30:] else run, tag): values
            for (run, tag), values in src.points.items()
        }
        self.assertNotEqual(old, src.view_state())
        self.w.render()
        self.settle_board()
        self.assertEqual(s.filters.tag_count.text(), "30 / 30")
        self.assertEqual([c.tag for c in s.charts], self.metrics[16:30])
        self.assertTrue(all(c.lines for c in s.charts))
        self.assertEqual(s.pane.verticalScrollBar().value(), 70)
        self.assertEqual(s.filters.tags.verticalScrollBar().value(), 100)
        src.points = {(self.run, "x/new"): [(1, 1, 2)]}
        self.w.render()
        self.settle_board()
        self.assertEqual(s.filters.tag_count.text(), "1 / 1")
        self.assertEqual([c.tag for c in s.charts], ["x/new"])
        self.assertIsNone(src.metric_pages)

    def test_run_metrics_respect_kind_and_keep_other_runs_reachable(self):
        from training.rich_data import tag_key

        self.populate_run_metrics()
        s, src = self.s, self.src
        self.hit_run(self.run)
        s.next_metrics.click()
        text_tag = tag_key(self.metrics[0], "text")
        src.rich = {
            ("b", text_tag): [(1, 2, {"kind": "text", "payload": {"text": "log"}})]
        }
        src.kind = "text"
        self.w.render()
        self.settle_board()
        self.assertEqual(s.filters.tag_count.text(), "0 / 0")
        self.assertTrue(s.empty_metrics.isVisible())
        self.assertIsNone(src.metric_pages)
        self.hit_run("b")
        self.assertEqual([c.tag for c in s.charts], [text_tag])
        self.assertFalse(s.empty_metrics.isVisible())
        self.hit_run(self.run, checkbox=True)
        self.assertFalse(s.filters.shared.isEnabled())
        src.kind = "scalar"
        self.w.render()
        self.settle_board()
        self.assertEqual(s.selected_tags(src), self.metrics)
        self.assertEqual(s.visible_tags(src), self.metrics[:16])
        self.s.filters.restore.click()
        self.settle_board()
        self.assertEqual(src.kind, "all")
        self.assertEqual(s.chosen(src), [self.run])
        self.assertEqual(s.visible_tags(src), [self.metrics[37]])

    def test_live_checkboxes_keep_all_three_scrollbars_and_search(self):
        self.populate_long_board()
        panel = self.s.filters
        panel.search.setText("loss")
        panel.groups["train"].setExpanded(False)
        self.settle_board()
        bars = [
            view.verticalScrollBar() for view in (panel.runs, panel.tags, self.s.pane)
        ]
        for bar in bars:
            self.assertGreater(bar.maximum(), 90)
            bar.setValue(bar.maximum() - 80)
        bars[-1].setValue(140)
        self.settle_board()
        positions = [bar.value() for bar in bars]
        first = self.s.charts[0]

        def check_position():
            self.settle_board()
            self.assertIs(self.s.filters, panel)
            self.assertIs(self.s.charts[0], first)
            self.assertEqual([bar.value() for bar in bars], positions)
            self.assertEqual(panel.search.text(), "loss")
            self.assertFalse(panel.groups["train"].isExpanded())

        metric = panel.tag_items["val/loss-18"]
        rect = panel.tags.visualItemRect(metric)
        self.assertTrue(panel.tags.viewport().rect().contains(rect.center()))
        QTest.mouseClick(
            panel.tags.viewport(),
            Qt.LeftButton,
            Qt.NoModifier,
            QPoint(rect.left() + 10, rect.center().y()),
        )
        self.assertIn("val/loss-18", self.s.visible_tags(self.src))
        check_position()
        panel.tags.setCurrentItem(metric)
        QTest.keyClick(panel.tags, Qt.Key_Space)
        self.assertNotIn("val/loss-18", self.s.visible_tags(self.src))
        check_position()
        panel.runs.setCurrentItem(panel.run_items["run-11"])
        QTest.keyClick(panel.runs, Qt.Key_Space)
        self.assertIn("run-11", self.s.chosen(self.src))
        self.assertEqual(len(first.lines), 3)
        check_position()
        raw = next(
            c for c in self.w.scroll.widget().findChildren(QCheckBox) if c.isVisible()
        )
        raw.click()
        self.assertFalse(self.src.config["raw"])
        check_position()
        self.s.set_opt("elapsed", True)
        self.assertTrue(first.elapsed)
        check_position()

    def test_metric_tree_navigates_subtrees_without_hijacking_checkboxes(self):
        self.w.timer.stop()
        self.w.clock.stop()
        self.src.points = {
            ("run", name): [(0, 1, 3), (1, 2, 1)]
            for name in (
                "collect/rollout/env_return",
                "collect/rollout/total_return",
                "collect/progress",
                "eval/rollout/env_return",
                "collect/rollout2/loss",
                "collect/rollout",
                "accuracy",
            )
        }
        self.w.resize(1280, 900)
        self.w.render()
        self.settle_board()
        panel = self.s.filters
        tree = panel.tags

        def hit(item, offset):
            tree.scrollToItem(item)
            self.settle_board()
            rect = tree.visualItemRect(item)
            QTest.mouseClick(
                tree.viewport(),
                Qt.LeftButton,
                Qt.NoModifier,
                QPoint(rect.left() + offset, rect.center().y()),
            )
            self.settle_board()

        def charts():
            return [c.tag for c in self.s.charts]

        group = panel.groups["collect/rollout"]
        initial = charts()
        hit(group, -7)
        self.assertFalse(group.isExpanded())
        self.assertEqual(charts(), initial)
        hit(group, 50)
        self.assertEqual(
            charts(), ["collect/rollout/env_return", "collect/rollout/total_return"]
        )
        hit(panel.tag_items["collect/rollout/env_return"], 50)
        self.assertEqual(charts(), ["collect/rollout/env_return"])
        hit(panel.tag_items["eval/rollout/env_return"], 10)
        self.assertEqual(
            charts(), ["collect/rollout/env_return", "eval/rollout/env_return"]
        )
        tree.setCurrentItem(panel.groups["collect"])
        QTest.keyClick(tree, Qt.Key_Return)
        self.settle_board()
        self.assertEqual(
            charts(), [t for t in self.src.tags if t.startswith("collect/")]
        )
        panel.search.setText("total_return")
        hit(panel.groups["collect"], 56)
        self.assertEqual(charts(), ["collect/rollout/total_return"])
        panel.search.clear()
        self.s.focus(charts()[0])
        self.settle_board()
        tree = self.s.filters.tags
        hit(self.s.filters.groups["collect/rollout"], 46)
        self.assertIsNone(self.src.focus)
        self.assertEqual(len(charts()), 2)

    def test_large_branch_pages_and_lazy_loading(self):
        self.w.timer.stop()
        self.w.clock.stop()
        self.src.points = {
            ("run", f"step/{name}/loss-{n:03}"): [(0, 1, 2)]
            for name in ("policy", "value")
            for n in range(101)
        }
        self.w.render()
        self.settle_board()
        panel = self.s.filters
        self.assertNotIn("step/value/loss-001", panel.tag_items)
        panel.open_node(panel.groups["step/value"])
        self.settle_board()
        self.assertEqual(len(self.s.charts), 16)
        self.assertTrue(self.s.pager.isVisible())
        seen = set()
        for i in range(7):
            seen.update(c.tag for c in self.s.charts)
            if i < 6:
                self.s.next_metrics.click()
                self.settle_board()
        self.assertEqual(
            seen, {t for t in self.src.tags if t.startswith("step/value/")}
        )
        self.assertFalse(self.s.next_metrics.isEnabled())
        self.s.previous_metrics.click()
        self.assertEqual(len(self.s.charts), 16)
        panel.open_node(panel.tag_items["step/value/loss-047"])
        self.assertFalse(self.s.pager.isVisible())
        self.assertEqual([c.tag for c in self.s.charts], ["step/value/loss-047"])

    def test_filters_during_an_empty_reader_update(self):
        studio = self.s
        self.src.points.clear()
        studio.toggle_filters()
        studio.toggle_tag("train/loss", False)
        self.assertTrue(self.w.dirty)
        self.w.render()
        self.settle_board()
        self.assertIsNone(studio.filters)
        self.assertFalse(studio.charts)
        self.src.points[("B", "val/loss")] = [(1, 2, 0.25)]
        self.w.render()
        self.settle_board()
        self.assertFalse(studio.filters.isVisible())
        self.assertEqual(studio.charts[0].tag, "val/loss")

    def test_sidebar_toggles_preserve_filters_and_custom_width(self):
        from preferences import reset_layout

        self.populate_long_board()
        w, studio = self.w, self.s
        split = w.workspace_split
        split.moveSplitter(284, 1)
        self.settle_board()
        width = split.sizes()[0]
        panel = studio.filters
        panel.search.setText("loss")
        panel.groups["train"].setExpanded(False)
        self.settle_board()
        panel.tags.verticalScrollBar().setValue(173)
        panel.runs.verticalScrollBar().setValue(137)
        first = studio.charts[0]
        start = studio.pane.width()
        QTest.mouseClick(studio.filter_button, Qt.LeftButton)
        self.settle_board()
        self.assertFalse(panel.isVisible())
        self.assertIs(first, studio.charts[0])
        self.assertGreater(studio.pane.width(), start + 180)
        QTest.mouseClick(w.sidebar_toggle, Qt.LeftButton)
        self.settle_board()
        self.assertLess(split.sizes()[0], 80)
        self.assertLess(split.handle(1).x(), 80)
        self.assertFalse(split.handle(1).isEnabled())
        self.assertEqual(w.navigation[1].text(), "")
        self.assertEqual(w.navigation[1].accessibleName(), "TensorBoard")
        self.assertTrue(w.settings_button.isVisible())
        self.assertTrue(w.theme_button.isVisible())
        self.assertTrue(w.preferences.value("split/compact", False, type=bool))
        self.assertTrue(w.preferences.value("split/filtersHidden", False, type=bool))
        self.assertFalse(studio.filters.isVisible())
        studio.focus("train/loss-00")
        self.settle_board()
        self.assertTrue(studio.table.isVisible())
        w.sidebar_toggle.click()
        self.settle_board()
        self.assertEqual(width, split.sizes()[0])
        self.assertTrue(split.handle(1).isEnabled())
        self.assertFalse(studio.filters.isVisible())
        studio.filter_button.click()
        self.settle_board()
        panel = studio.filters
        self.assertTrue(panel.isVisible())
        self.assertEqual(panel.search.text(), "loss")
        self.assertFalse(panel.groups["train"].isExpanded())
        self.assertEqual(panel.tags.verticalScrollBar().value(), 173)
        self.assertEqual(panel.runs.verticalScrollBar().value(), 137)
        self.assertEqual(len(studio.visible_tags(self.src)), 10)
        w.sidebar_toggle.click()
        studio.filter_button.click()
        reset_layout(w)
        self.settle_board()
        self.assertTrue(studio.filters.isVisible())
        self.assertFalse(w.sidebar_compact)
        self.assertGreater(split.sizes()[0], 200)

    def test_picker_state_survives_refresh_and_is_local_to_directory(self):
        self.populate_long_board()
        panel = self.s.filters
        panel.groups["val"].setExpanded(False)
        panel.search.setText("loss")
        panel.groups["train"].setExpanded(False)
        self.settle_board()
        panel.runs.verticalScrollBar().setValue(120)
        panel.tags.verticalScrollBar().setValue(180)
        self.s.pane.verticalScrollBar().setValue(160)
        self.src.points[("run-14", "val/loss-99")] = [(1, 2, 4)]
        self.w.render()
        self.settle_board()
        self.assertIn("val/loss-99", self.s.filters.tag_items)
        self.assertEqual(self.s.pane.verticalScrollBar().value(), 160)
        self.s.focus("train/loss-00")
        self.settle_board()
        self.s.focus("train/loss-00")
        self.settle_board()
        self.assertEqual(self.s.pane.verticalScrollBar().value(), 160)
        other = type(self.n.jobs[0])(Board("Other", 0, 0, logdir="/other"))
        self.n.jobs.append(other)
        self.make_ready(other)
        self.s.get(self.n, other).points = self.src.points
        self.w.render(False)
        self.s.select(self.n, other)
        self.settle_board()
        self.assertEqual(self.s.filters.search.text(), "")
        self.assertEqual(self.s.filters.tags.verticalScrollBar().value(), 0)
        self.s.select(self.n, self.n.jobs[0])
        self.settle_board()
        panel = self.s.filters
        self.assertEqual(panel.search.text(), "loss")
        self.assertFalse(panel.groups["train"].isExpanded())
        self.assertEqual(panel.tags.verticalScrollBar().value(), 180)
        self.assertEqual(panel.runs.verticalScrollBar().value(), 120)
        panel.search.clear()
        self.assertFalse(panel.groups["val"].isExpanded())
        self.assertTrue(panel.groups["train"].isExpanded())

    def test_unchecking_focused_metric_keeps_compare_and_last_selection(self):
        self.populate_long_board()
        self.s.focus("train/loss-00")
        self.settle_board()
        filters = self.s.filters
        filters.search.setText("loss")
        filters.tags.verticalScrollBar().setValue(95)
        filters.tag_items["train/loss-00"].setCheckState(0, Qt.Unchecked)
        self.settle_board()
        self.assertIs(self.s.filters, filters)
        self.assertEqual(filters.tags.verticalScrollBar().value(), 95)
        self.assertEqual(self.s.charts[0].tag, "train/loss-01")
        self.assertTrue(self.s.charts[0].isVisible())
        self.assertEqual(self.s.table.rowCount(), 2)
        self.s.set_opt("tags", ["train/loss-01"])
        filters.tag_items["train/loss-01"].setCheckState(0, Qt.Unchecked)
        self.assertEqual(filters.tag_items["train/loss-01"].checkState(0), Qt.Checked)
        filters.run_items["run-01"].setCheckState(0, Qt.Unchecked)
        filters.run_items["run-00"].setCheckState(0, Qt.Unchecked)
        self.assertEqual(filters.run_items["run-00"].checkState(0), Qt.Checked)
        self.assertEqual(self.s.table.rowCount(), 1)

    def test_run_limit_reverts_and_extra_metrics_paginate_without_resetting_filters(self):
        self.populate_long_board()
        panel = self.s.filters
        panel.search.setText("loss")
        for item in list(panel.run_items.values())[2:8]:
            item.setCheckState(0, Qt.Checked)
        for tag in self.src.tags[10:16]:
            panel.tag_items[tag].setCheckState(0, Qt.Checked)
        with patch("training.studio.QMessageBox.information") as warning:
            panel.run_items["run-08"].setCheckState(0, Qt.Checked)
            panel.tag_items["train/loss-16"].setCheckState(0, Qt.Checked)
            warning.assert_called_once()
        self.assertEqual(panel.run_items["run-08"].checkState(0), Qt.Unchecked)
        self.assertEqual(panel.tag_items["train/loss-16"].checkState(0), Qt.Checked)
        self.assertEqual(self.s.visible_tags(self.src), ["train/loss-16"])
        self.assertEqual(len(self.s.selected_tags(self.src)), 17)
        panel.tag_items["train/loss-16"].setCheckState(0, Qt.Unchecked)
        self.assertEqual(self.s.visible_tags(self.src), self.src.tags[:16])
        self.assertIs(self.s.filters, panel)
        self.assertEqual(panel.search.text(), "loss")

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
        worker = self.n.jobs[0].worker
        self.s.switch(True)
        self.assertFalse(self.s.viewing)
        self.s.switch(False)
        self.assertIs(self.s.current, self.src)
        self.assertIs(self.n.jobs[0].worker, worker)

    def test_new_job_and_preview_do_not_start_service(self):
        self.n.jobs[0].worker = None
        self.n.jobs[0].state = "已停止"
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
