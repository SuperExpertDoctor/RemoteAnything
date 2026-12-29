"""Real Qt workspace navigation, persistence, inspectors and compact sizing."""

import os
import tempfile
import time
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QPushButton
from test_event_reader import scalar

from app import Window, application
from lab import archive, views
from lab.workspace import PAGES


class PivotDesktop(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or application()

    def until(self, ok):
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            self.app.processEvents()
            if ok():
                return
            time.sleep(0.01)
        self.fail("Timed out waiting for the statistics workspace")

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()
        w = self.w = Window(self.base, self.base)
        self.lib = w.data_home / "tensorboard"
        self.keys = []
        for i, name in enumerate(("Alpha", "Beta")):
            folder = self.base / name
            folder.mkdir()
            (folder / "config.yaml").write_text(
                f"benchmark: suite\ntask: 3m\nmodel: {name}\nseed: 17\n"
            )
            (folder / "events.out.tfevents.1").write_bytes(
                b"".join(scalar(k, k + i, "score") for k in range(20))
            )
            key = ("a" if not i else "b") * 64
            self.keys.append(key)
            archive.save(
                self.lib,
                key=key,
                name=name,
                origin="Atlas",
                path="/x",
                items=archive.choose(archive.discover(archive.Source(folder))),
            )
        w.resize(1420, 860)
        w.show()
        w.experiments()
        self.lab = w.lab
        self.until(
            lambda: (
                self.lab.ready and self.lab.page and self.lab.page.list.rowCount() == 2
            )
        )

    def tearDown(self):
        self.w.exit_app()
        self.w.deleteLater()
        self.app.processEvents()

    def open(self):
        self.assertIn("statistics", PAGES)
        self.lab.start_statistics(self.keys)
        self.until(lambda: self.lab.page.result is not None)
        return self.lab.page

    def test_page_field_actions_save_navigate_and_restore(self):
        page = self.open()
        self.assertEqual(page.result.counts["one"], 2)
        self.assertEqual(page.result.cell(0, 0, 0).stats["avg"], 9.5)
        page.move_field("seed", "cols")
        self.until(lambda: page.result and len(page.plan.cols) == 2)
        page.history(False)
        self.until(lambda: page.result and page.plan.layers == ["seed"])
        page.save_table("Source comparison")
        saved = views.library(self.lib)["tables"][0]
        self.assertEqual(saved["name"], "Source comparison")
        self.lab.navigate("library")
        self.app.processEvents()
        self.lab.open_table(saved)
        self.until(lambda: self.lab.page.result is not None)
        self.assertEqual(self.lab.page.plan.name, "Source comparison")
        self.assertEqual(self.lab.page.result.cell(0, 1, 0).stats["avg"], 10.5)
        self.assertFalse(self.lab.loaded)
        self.w.resize(870, 640)
        self.until(lambda: self.lab.width() < 950 and self.lab.page.result is not None)
        self.assertEqual(self.lab.page.plan.name, "Source comparison")
        self.assertLessEqual(
            self.lab.page.minimumSizeHint().width(), self.lab.page.width() + 5
        )

    def test_curve_details_metric_copy_filter_and_conflict(self):
        page = self.open()
        from lab.pivot.dialogs import Detail, FieldDialog, MetricDialog

        grid = page.grid
        self.assertTrue(grid.isVisible())
        area = grid.cell_rect(0, 0)
        self.assertTrue(grid.viewport().rect().contains(area.center().toPoint()))
        QTest.mouseClick(grid.viewport(), Qt.LeftButton, pos=area.center().toPoint())
        self.until(lambda: isinstance(self.app.activeModalWidget(), Detail))
        d = self.app.activeModalWidget()
        self.until(lambda: d.samples.rowCount() == 20)
        d.reject()
        md = MetricDialog(page, 0)
        md.duplicate()
        self.assertEqual(len(md.metrics), 2)
        md.reject()
        md.deleteLater()
        field = FieldDialog(page, "model")
        self.assertEqual(field.values.count(), 2)
        field.reject()
        field.deleteLater()
        page.move_field("model", None)
        self.until(lambda: page.result and page.result.counts["conflict"] == 1)
        page.inspect((0, 0, 0))
        self.until(lambda: isinstance(self.app.activeModalWidget(), Detail))
        d = self.app.activeModalWidget()
        d.pin(1)
        self.until(lambda: page.result and page.result.cell(0, 0, 0).pinned)
        self.assertEqual(page.result.cell(0, 0, 0).owner.fields["model"], "Beta")

    def test_library_entry_and_source_refresh_survive_rapid_switch(self):
        self.assertIn("statistics", PAGES)
        self.lab.selected = self.keys
        self.lab.page.status()
        self.lab.page.statistics.click()
        self.until(lambda: self.lab.page.result is not None)
        for _ in range(5):
            self.until(lambda: self.lab.page.plan is not None)
            self.lab.page.move_field("model", None)
            self.lab.navigate("library")
            self.lab.start_statistics(self.keys)
        self.until(lambda: self.lab.page.result is not None and not self.w.ops.busy)
        self.assertEqual(len(self.lab.page.result.cells), 2)
        self.assertFalse(self.w.training.lab_keys)
        self.assertTrue(
            any(
                b.isVisible() and "导出" in b.text()
                for b in self.lab.findChildren(QPushButton)
            )
        )

    def test_printable_report_keeps_a_numeric_table(self):
        page = self.open()
        from lab.pivot.paper import pdf

        dest = self.base / "numeric.pdf"
        pdf(dest, page.plan, page.result)
        raw = dest.read_bytes()
        self.assertTrue(raw.startswith(b"%PDF-"))
        self.assertIn(b"%%EOF", raw)
        self.assertGreater(len(raw), 1500)

    def test_popup_presets_checked_fields_and_export_actions(self):
        from PySide6.QtWidgets import QMenu

        from lab.pivot.dimensions import FieldDialog

        page = self.open()
        point = page.pos()
        page.move(point)
        dialog = FieldDialog(page, "model")
        dialog.open()
        self.app.processEvents()
        it = dialog.values.item(1)
        self.assertEqual(it.checkState(), Qt.Checked)
        QTest.mouseClick(
            dialog.values.viewport(),
            Qt.LeftButton,
            pos=dialog.values.visualItemRect(it).center(),
        )
        self.assertEqual(it.checkState(), Qt.Unchecked)
        dialog.accept_fields()
        self.until(lambda: page.result and len(page.result.cols) == 1)
        page.history(False)
        self.until(lambda: page.result and len(page.result.cols) == 2)
        page.preset_menu()
        popup = self.app.activePopupWidget()
        self.assertIsInstance(popup, QMenu)
        next(a for a in popup.actions() if "±" in a.text()).trigger()
        popup.close()
        self.until(lambda: page.result and page.plan.style == "pm")
        self.assertEqual(page.plan.metrics[0].stats, ["avg", "sd"])
        self.assertAlmostEqual(page.result.cell(0, 0, 0).stats["sd"], 35**0.5)
        page.display_menu()
        popup = self.app.activePopupWidget()
        next(a for a in popup.actions() if "独立表头" in a.text()).trigger()
        popup.close()
        self.until(lambda: page.result and page.plan.style == "split")
        exported = []
        page.export = exported.append
        page.export_menu()
        popup = self.app.activePopupWidget()
        for a in popup.actions()[1:]:
            a.trigger()
        self.assertEqual(exported, ["xlsx", "wide", "long", "points", "pdf"])
        popup.close()

    def test_drag_drop_and_keyboard_controls_have_the_same_effect(self):
        from PySide6.QtCore import QMimeData, QPointF
        from PySide6.QtGui import QDropEvent

        from lab.pivot.fields import MIME

        page = self.open()
        owner = page.palette.items

        class Drop(QDropEvent):
            def source(self):
                return owner

        mime = QMimeData()
        mime.setData(MIME, b"seed")
        event = Drop(QPointF(1, 1), Qt.MoveAction, mime, Qt.LeftButton, Qt.NoModifier)
        page.drop["cols"].dropEvent(event)
        self.assertTrue(event.isAccepted())
        self.until(lambda: page.result is not None)
        self.assertEqual(page.plan.cols, ["seed", "model"])
        self.assertNotIn("seed", page.plan.pick)
        owner.setCurrentRow(1)
        owner.setFocus()
        QTest.keyClick(owner, Qt.Key_Space)
        from lab.pivot.dimensions import FieldDialog

        self.assertIsInstance(self.app.activeModalWidget(), FieldDialog)
        self.app.activeModalWidget().reject()

    def test_failed_navigation_does_not_silently_drop_live_sources(self):
        from unittest.mock import patch

        lab = self.lab
        lab.live["remote"] = (None, None)
        lab.selected = [self.keys[0], "remote"]
        with (
            patch.object(self.w, "ask", return_value=False) as ask,
            patch.object(lab, "archive_jobs") as route,
        ):
            lab.page.open_statistics()
            self.assertEqual(lab.section, "library")
            ask.assert_called_once()
            route.assert_not_called()
        with (
            patch.object(self.w, "ask", return_value=True),
            patch.object(lab, "archive_jobs") as route,
        ):
            lab.page.open_statistics()
            route.assert_called_once_with(["remote"])
        lab.live.clear()
