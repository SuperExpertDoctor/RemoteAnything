"""Exercise desktop geometry and interaction without contacting real servers."""

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QWheelEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import (
    QApplication,
    QAbstractButton,
    QComboBox,
    QScrollArea,
    QSpinBox,
)

from app import Window, application
from files import Transfer, Pane
from i18n import change_language, select_language, tr
from preferences import Preferences
import test_studio as studio


class DataPresentationTests(unittest.TestCase):
    def test_web_engine_windows_default_never_changes_user_flags(self):
        from app import gui_arguments

        args = ["RemoteAnything", "--tray"]
        self.assertEqual(
            gui_arguments(args, "win32", ""),
            [
                "RemoteAnything",
                "--tray",
                "--webEngineArgs",
                "--disable-gpu-rasterization",
            ],
        )
        self.assertEqual(args, ["RemoteAnything", "--tray"])
        for system in ("linux", "darwin"):
            self.assertEqual(gui_arguments(args, system, ""), args)
        override = [*args, "--webEngineArgs", "--enable-gpu-rasterization"]
        self.assertEqual(gui_arguments(override, "win32", ""), override)
        self.assertEqual(gui_arguments(args, "win32", "--disable-gpu"), args)

    def test_clock_axis_includes_day_and_distinct_short_ticks(self):
        from datetime import datetime
        from lab.charts import clock_tick

        start = datetime(2025, 12, 30, 23, 59).timestamp()
        self.assertEqual(clock_tick(start, start, start + 600), "12-30 23:59")
        self.assertEqual(clock_tick(start + 86400, start, start + 86400), "12-31 23:59")
        self.assertEqual(clock_tick(start, start, start + 86400 * 60), "2025-12-30")
        noon = datetime(2026, 1, 7, 12, 0).timestamp()
        self.assertEqual(clock_tick(noon + 24, noon, noon + 120), "12:00:24")
        self.assertEqual(clock_tick(noon + 60, noon, noon + 3600), "12:01")

    def test_stat_template_is_valid_and_matches_example(self):
        import statistics
        from lab.pivot.page import write_example
        from lab.pivot.sources import read_csv

        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "示例数据.csv"
            write_example(p)
            data = read_csv(p)
            self.assertEqual(data.count, 6)
            self.assertEqual(len(data.runs), 2)
            self.assertEqual(data.values("model"), ["A", "B"])
            self.assertTrue({"benchmark", "env", "task", "lr"}.issubset(data.fields))
            rows = data.points[(data.runs[0].uid, "eval/score")]
            self.assertEqual([s for s, _ in rows], [100, 200, 300])
            values = [v for _, v in rows]
            self.assertAlmostEqual(statistics.mean(values), 0.75)
            self.assertAlmostEqual(statistics.variance(values), 0.0225)


class LayoutTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or application()

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.w = Window(Path(self.tmp.name), Path(self.tmp.name))
        self.w.setAttribute(Qt.WA_DontShowOnScreen)
        self.w.resize(1250, 735)
        self.w.show()
        self.w.timer.stop()
        self.app.processEvents()

    def test_selected_checkpoint_keeps_its_step_and_validation_label(self):
        from PySide6.QtGui import QFont, QFontMetrics
        from lab.evaluation.model import View, default_report
        from lab.evaluation.sources import parse_table
        from lab.evaluation.widgets import StepTable

        for compact in (False, True):
            for step, label in (
                (7, "最佳验证"),
                (95000, "Best validation"),
                (2**63 - 1, "长标签" * 20),
            ):
                data = parse_table(
                    f"Step,step_label,reward\n0,Base,0\n{step},{label},1"
                )[0]
                view = View(data, default_report(data))
                table = StepTable(view, view.visible_columns(0), 0, compact=compact)
                table.setAttribute(Qt.WA_DontShowOnScreen)
                table.resize(380, table.height())
                table.show()
                self.app.processEvents()
                table.pick(step)
                row = table.model().index(1, 0)
                self.assertEqual(row.data(), f"{step:,} · {label}")
                font = QFont(table.font())
                font.setPixelSize(12 if compact else 13)
                font.setWeight(QFont.DemiBold)
                needed = f"{step:,}" if len(label) > 30 else row.data()
                self.assertGreaterEqual(
                    table.columnWidth(0) - 20,
                    QFontMetrics(font).horizontalAdvance(needed),
                )
                table.close()
                table.deleteLater()
        self.app.processEvents()

    def tearDown(self):
        self.w.exit_app()
        self.w.deleteLater()
        self.app.processEvents()
        select_language("zh")
        self.tmp.cleanup()

    def preferences(self):
        dialog = Preferences(self.w)
        dialog.setAttribute(Qt.WA_DontShowOnScreen)
        dialog.resize(772, 615)
        dialog.show()
        return dialog

    def test_first_connection_does_not_show_empty_actions_or_drop_draft(self):
        from app import Node
        from fleet import Server

        w = self.w
        w.resize(860, 580)
        w.home()
        w.form.host.setText("draft.example")
        self.app.processEvents()
        self.assertTrue(w.gateway.empty.isVisible())
        self.assertFalse(w.gateway.listing.isVisible())
        w.manage()
        self.app.processEvents()
        self.assertTrue(w.manager.empty.isVisible())
        self.assertFalse(w.manager.table.isVisible())
        self.assertFalse(w.manager.connect.isVisible())
        w.manager.begin.click()
        self.app.processEvents()
        self.assertIs(w.screens.currentWidget(), w.gateway)
        self.assertEqual(w.form.host.text(), "draft.example")
        n = Node(Server("Atlas", "192.0.2.10", "train", 22))
        w.nodes.append(n)
        w.refresh_profiles()
        self.app.processEvents()
        self.assertFalse(w.gateway.empty.isVisible())
        self.assertTrue(w.gateway.listing.isVisible())
        w.manage()
        self.app.processEvents()
        self.assertFalse(w.manager.empty.isVisible())
        self.assertTrue(w.manager.table.isVisible())
        self.assertTrue(w.manager.connect.isVisible())
        self.assertFalse(w.manager.connect.isEnabled())
        w.manager.choose([n], True)
        self.assertTrue(w.manager.connect.isEnabled())
        w.nodes.clear()
        w.refresh_profiles()
        self.assertTrue(w.manager.empty.isVisible())

    def test_state_badge_tracks_theme_without_recreation(self):
        import dashboard
        from visual import badge, layout
        from PySide6.QtWidgets import QWidget

        view = QWidget(self.w)
        pill = badge(layout(view), "在线", 1)
        view.show()
        try:
            colors = []
            for scheme in ("云白", "深夜", "云白"):
                dashboard.theme(scheme)
                self.app.processEvents()
                colors.append(pill.grab().toImage().pixelColor(5, 10).lightness())
            self.assertGreater(colors[0], 190)
            self.assertLess(colors[1], 100)
            self.assertEqual(colors[0], colors[2])
        finally:
            dashboard.theme("云白")

    def test_long_names_refit_and_preserve_literal_ampersands(self):
        from app import Node
        from fleet import Server
        from PySide6.QtWidgets import QLabel

        name = "A & B " + "长名称 training " * 4 + "node-05"
        n = Node(Server(name, "192.0.2.10", "train", 22))
        self.w.nodes.append(n)
        self.w.refresh_profiles()
        self.w.home()
        self.w.resize(860, 580)
        QTest.qWait(75)
        key = next(
            x for x in self.w.gateway.findChildren(QLabel) if x.accessibleName() == name
        )
        self.assertIn("…", key.text())
        self.assertTrue(key.text().endswith("05"))
        self.assertLessEqual(
            key.fontMetrics().horizontalAdvance(key.text()), key.width()
        )
        self.w.resize(1860, 990)
        QTest.qWait(75)
        self.assertEqual(key.text(), name)

    def test_saved_names_fit_lab_sidebar_with_scrollbar(self):
        from time import monotonic
        from PySide6.QtWidgets import QScrollArea

        w = self.w
        w.resize(1100, 700)
        w.experiments()
        deadline = monotonic() + 5
        while not w.lab.ready and monotonic() < deadline:
            QTest.qWait(20)
        self.assertTrue(w.lab.ready)
        lab = w.lab
        select_language("en")
        name = "Yield & Learning rate vs model " * 4
        lab.book["tables"] = [{"name": name + str(i), "id": i} for i in range(10)]
        lab.sidebar()
        QTest.qWait(100)
        scroll = lab.side.parentWidget().findChild(QScrollArea)
        self.assertGreater(scroll.verticalScrollBar().maximum(), 0)
        self.assertEqual(scroll.horizontalScrollBar().maximum(), 0)
        button = next(
            b
            for b in scroll.findChildren(QAbstractButton)
            if b.accessibleName() == name + "0"
        )
        self.assertIn("…", button.text())
        self.assertLessEqual(button.sizeHint().width(), button.width())

    def test_tensorboard_refresh_reloads_current_fragment_without_leaving_tunnel(self):
        from types import SimpleNamespace
        from unittest.mock import Mock

        from PySide6.QtCore import QUrl
        from training.browser import Website

        url = QUrl("http://127.0.0.1:16006/#scalars")
        page = Mock()
        page.active.return_value = True
        page.address = "http://127.0.0.1:16006/"
        page.port = 16006
        page.tab = "testing"
        page.book = SimpleNamespace(anchors={"testing": "scalars"})
        page.view.url.return_value = url
        Website.open(page)
        page.view.reload.assert_called_once_with()
        page.view.load.assert_not_called()
        page.view.url.return_value = QUrl("http://127.0.0.1:16007/#scalars")
        Website.open(page)
        page.view.load.assert_called_once_with(url)
        page.view.reload.assert_called_once_with()
        page.active.return_value = False
        Website.open(page)
        self.assertEqual(page.timeout.start.call_count, 2)

    def test_pivot_first_use_template_can_be_saved_and_loaded(self):
        from PySide6.QtWidgets import QFileDialog
        from time import monotonic

        w = self.w
        w.experiments("statistics")
        deadline = monotonic() + 5
        while not w.lab.ready and monotonic() < deadline:
            QTest.qWait(20)
        self.assertTrue(w.lab.ready)
        w.lab.start_statistics([])
        QTest.qWait(120)
        page = w.lab.page
        self.assertFalse(page.export_btn.isVisible())
        self.assertFalse(page.choose_btn.isVisible())
        buttons = {
            b.text(): b for b in page.findChildren(QAbstractButton) if b.isVisible()
        }
        p = str(Path(self.tmp.name) / "example.csv")
        with patch.object(QFileDialog, "getSaveFileName", return_value=(p, "")):
            buttons[tr("保存示例 CSV")].click()
        self.assertTrue(Path(p).is_file())
        self.assertFalse(w.lab.entries())
        with patch.object(QFileDialog, "getOpenFileName", return_value=(p, "")):
            buttons[tr("导入长表")].click()
        deadline = monotonic() + 5
        while not page.result and monotonic() < deadline:
            QTest.qWait(20)
        self.assertTrue(page.result.cells)
        self.assertTrue(page.export_btn.isVisible())
        self.assertTrue(page.export_btn.isEnabled())
        self.assertEqual(page.dataset.count, 6)

    def test_log_settings_fit_narrow_windows(self):
        for lang in ("en", "zh"):
            change_language(self.w, lang)
            d = self.preferences()
            d.jump("日志管理")
            QTest.qWait(100)
            with self.subTest(lang=lang):
                self.assertTrue(d.log_view.isVisible())
                for obj in d.findChildren(QScrollArea):
                    if obj.isVisible():
                        self.assertEqual(obj.horizontalScrollBar().maximum(), 0)
            d.close()

    def test_scrolling_over_unfocused_settings_does_not_edit_them(self):
        d = self.preferences()
        d.jump("SSH 连接管理")
        self.app.processEvents()
        spin = d.findChild(QSpinBox, "ssh/seconds")
        for name, widget in (
            ("SSH 连接管理", spin),
            (
                "常规设置",
                next(c for c in d.findChildren(QComboBox) if c.findData("ask") >= 0),
            ),
        ):
            d.jump(name)
            d.list.setFocus()
            self.app.processEvents()
            self.assertFalse(widget.hasFocus())
            get = widget.value if widget is spin else widget.currentIndex
            pos = widget.rect().center()
            before = get()
            self.app.sendEvent(
                widget,
                QWheelEvent(
                    pos,
                    widget.mapToGlobal(pos),
                    QPoint(),
                    QPoint(0, -120),
                    Qt.NoButton,
                    Qt.NoModifier,
                    Qt.NoScrollPhase,
                    False,
                ),
            )
            with self.subTest(control=name):
                self.assertEqual(before, get())
        d.close()

    def test_transfer_labels_and_direction(self):
        change_language(self.w, "en")
        with patch.object(Pane, "load"), patch.object(Pane, "worker"):
            f = Transfer(object())
            f.setAttribute(Qt.WA_DontShowOnScreen)
            f.resize(760, 530)
            f.show()
            try:
                QTest.qWait(80)
                for b in (f.send, f.receive):
                    b.click()
                    self.assertTrue(b.isChecked())
                    needed = (
                        b.fontMetrics().horizontalAdvance(b.text())
                        + b.iconSize().width()
                        + 6
                    )
                    self.assertGreaterEqual(b.width(), needed)
                    b.click()
                    self.assertIsNone(f.upload)
                    self.assertFalse(f.start_btn.isEnabled())
            finally:
                f.stop()
                f.close()
                f.deleteLater()


class BoardLayout(unittest.TestCase):
    def test_running_actions_fit(self):
        fixture = studio.StudioTests("test_instances_compare_and_recovery")
        fixture.setUpClass()
        fixture.setUp()
        self.addCleanup(fixture.tearDown)
        fixture.n.jobs[0].worker.reused = True
        fixture.s.switch(True)
        fixture.settle_board()
        row = fixture.s.manager.rows[fixture.n.jobs[0]][0]
        stop = next(
            b for b in row.findChildren(QAbstractButton) if b.text() == tr("停止转发")
        )
        self.assertGreaterEqual(
            stop.width(),
            stop.fontMetrics().horizontalAdvance(stop.text())
            + stop.iconSize().width()
            + 6,
        )


class MonitorLayout(unittest.TestCase):
    def test_plot_downsampling_preserves_excursions_and_missing_measurements(self):
        from lab.monitor import raw_points

        seq = [(i, i + 800, 4.0) for i in range(2400)]
        seq[101] = (101, 901, 42.0)
        seq[1001] = (1001, 1801, -1.0)
        seq[1601] = (1601, 2401, None)
        data = raw_points(seq, 0)
        self.assertLessEqual(len(data), 650)
        self.assertIn((101, 42.0, None, 1), data)
        self.assertIn((1001, -1.0, None, 1), data)
        self.assertIn((1601, None, None, 1), data)
        self.assertEqual([data[0][0], data[-1][0]], [0, 2399])

    def test_empty_resource_rows_do_not_create_zero_data_charts(self):
        from test_experiment_desktop import DesktopExperimentTests

        case = DesktopExperimentTests(
            "test_global_library_has_no_charts_or_connections"
        )
        case.setUpClass()
        case.setUp()
        self.addCleanup(case.tearDown)
        case.lab.navigate("monitor", case.keys[:1])
        case.wait(lambda: bool(case.lab.page.sequence))
        page = case.lab.page
        state = page.state
        state.history.append(dict(stamp=100, rss=None, vram=None, cpu=None))
        state.revision += 1
        page.refresh()
        self.assertFalse(page.series)
        self.assertIn(tr("没有有效的进程资源读数"), page.wait_resource.text())
        state.history.append(dict(stamp=110, rss=0.0, vram=None, cpu=7.0))
        state.revision += 1
        page.refresh()
        self.assertEqual(set(page.series), {"rss", "cpu"})
        values = page.series["rss"][1].curves[0][2]
        self.assertIsNone(values[0][1])
        self.assertEqual(values[-1][1], 0.0)

    def test_archive_without_logs_or_processes_prioritizes_charts(self):
        from test_experiment_desktop import DesktopExperimentTests

        case = DesktopExperimentTests(
            "test_global_library_has_no_charts_or_connections"
        )
        case.setUpClass()
        case.setUp()
        self.addCleanup(case.tearDown)
        lab = case.lab
        lab.navigate("monitor", case.keys[:1])
        case.wait(lambda: bool(lab.page.sequence))
        QTest.qWait(70)
        p = lab.page
        self.assertIsNone(p.log_edit)
        self.assertFalse(p.series)
        self.assertLess(p.log_hint.parentWidget().height(), 150)
        self.assertGreater(p.tiles[0][1].height(), 238)
        p.toggle()
        p.hide()
        self.assertFalse(p.timer.isActive())
        self.assertEqual(p.play.text(), tr("回放"))
        lab.navigate("incidents")
        case.wait(lambda: hasattr(lab.page, "coverage"))
        self.assertFalse(lab.page.state.events)
        self.assertEqual(len(lab.page.preview), 2)
        self.assertTrue(lab.page.preview[0][1].curves[0][2])
        instant = lab.page.preview[0][1].curves[0][2][5][0]
        lab.page.preview[0][1].picked.emit(instant)
        self.assertEqual(lab.section, "monitor")
        self.assertEqual(lab.page.wall, instant)
