"""Open a real Qt lab offline and drive the same table, chart and archive paths as a user."""

import os
import time
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QInputDialog

from app import Window, application, Node
from fleet import Board, Server
from training import cache
from lab import archive, views
from lab.charts import Plot
from lab.editor import MetricEditor
from test_event_reader import scalar


class DesktopExperimentTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or application()

    def wait(self, predicate, timeout=6):
        start = time.monotonic()
        while time.monotonic() - start < timeout:
            self.app.processEvents()
            if predicate():
                return
            time.sleep(0.012)
        self.fail("The lab did not reach its expected state")

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name).resolve()
        self.w = w = Window(root, root)
        self.lib = w.data_home / "tensorboard"
        self.keys = []
        for i, title in enumerate(("Alpha", "Beta", "Gamma")):
            p = root / title
            p.mkdir()
            node = Node(
                Server(
                    "Lab",
                    f"192.0.2.{i + 1}",
                    "train",
                    boards=[Board(title, 0, 0, logdir="/work/tf")],
                )
            )
            if not i:
                w.nodes.append(node)
            k = cache.key(node, node.jobs[0])
            self.keys.append(k)
            tag = "validation/score" if i == 1 else "eval/score"
            (p / "events.out.tfevents.111").write_bytes(
                b"".join(
                    scalar(n, n + i, "train/loss") + scalar(n, n - i, tag)
                    for n in range(25)
                )
            )
            archive.save(
                self.lib,
                key=k,
                name=title,
                path="/work/tf",
                origin="Lab" if i < 2 else "",
                address=archive.endpoint("train", node.server.host, 22)
                if i < 2
                else {},
                items=archive.choose(archive.discover(archive.Source(p))),
            )
        w.resize(1380, 840)
        w.show()
        w.experiments()
        self.lab = lab = w.lab
        self.wait(lambda: lab.ready and lab.page and lab.page.list.rowCount() == 3)
        self.app.processEvents()

    def tearDown(self):
        self.w.exit_app()
        self.w.deleteLater()
        self.app.processEvents()
        self.tmp.cleanup()

    def test_evaluation_real_log_linked_selection_edit_template_and_export(self):
        from PySide6.QtWidgets import QAbstractButton
        from lab.evaluation.editor import Editor
        from lab.evaluation.model import load_templates
        from lab.evaluation.page import Detail, DEMO
        from lab.evaluation.exports import save
        from lab.evaluation.widgets import StepTable

        lab = self.lab
        lab.start_evaluation(self.keys[0])
        page = lab.page
        state = page.state
        self.wait(lambda: state.view and not page.busy)
        self.assertEqual(state.view.steps, tuple(range(25)))
        self.assertEqual(state.view.data.name, "Alpha")
        self.assertEqual(state.step, 24)
        self.assertEqual(self.w.training.lab_keys, set())
        tables = [w for w in page.watchers if isinstance(w, StepTable)]
        self.assertEqual(len(tables), 2)
        table = tables[0]
        cell = table.model().index(21, 0)
        table.scrollTo(cell)
        self.app.processEvents()
        QTest.mouseClick(
            table.viewport(),
            Qt.LeftButton,
            Qt.NoModifier,
            table.visualRect(cell).center(),
        )
        self.assertEqual([t.data_model.step for t in tables], [21, 21])
        QTest.keyClick(table, Qt.Key_Up)
        self.assertEqual(state.step, 20)
        page.position.setText("9999")
        page.jump()
        self.assertEqual(state.step, 20)
        table.activate_index(table.model().index(17, 1))
        self.wait(lambda: page.findChild(Detail))
        self.assertTrue(page.in_dialog)
        page.findChild(Detail).close()
        self.assertFalse(page.in_dialog)
        page.editor.click()
        self.wait(lambda: page.findChild(Editor))
        dlg = page.findChild(Editor)
        dlg.resize(920, 690)
        self.app.processEvents()
        siblings = dlg.type.parentWidget().findChildren(QAbstractButton)
        self.assertTrue(siblings)
        for btn in siblings:
            self.assertFalse(btn.geometry().intersects(dlg.type.geometry()))
        dlg.name.setText("Quality")
        dlg.create()
        dlg.name.setText("Two metrics")
        for i in range(dlg.available.count()):
            dlg.available.item(i).setCheckState(Qt.Checked)
        self.assertEqual(len(dlg.group.columns), 2)
        dlg.order.setCurrentItem(dlg.order.topLevelItem(0))
        first = dlg.group.columns[0].tag
        dlg.move(1)
        self.assertEqual(dlg.group.columns[1].tag, first)
        dlg.change_view(True)
        dlg.submit()
        self.wait(lambda: not page.busy and len(state.draft.groups) == 3)
        self.assertEqual(state.draft.groups[0].title, "Quality")
        self.assertEqual(state.step, 17)
        self.assertTrue(state.draft.groups[-1].trend)
        with patch.object(QInputDialog, "getText", return_value=("paper", True)):
            page.save_as()
        self.assertIn("paper", load_templates(lab.root))
        target = Path(self.tmp.name) / "results.pdf"
        save(target, state.view, state.step)
        self.assertTrue(target.read_bytes().startswith(b"%PDF"))
        page.choose(DEMO)
        page.pick(3)
        self.assertEqual(state.view.outcomes(3), (18, 7, 75))
        page.switch_path(1)
        self.assertEqual(state.view.outcomes(3, 1), (18, 22, 60))
        from lab.evaluation.sources import parse_table

        page.imported(parse_table("Step,x\n3,1\n6,5\n7,8"))
        self.wait(lambda: state.view and not page.busy)
        page.set_range(5, 6)
        self.wait(lambda: state.view and not page.busy)
        self.assertEqual(state.view.steps, (6,))
        self.assertEqual(len(state.external[0].lines["x"]), 3)
        page.clear_import()
        self.assertFalse(state.external)
        lab.navigate("library")
        self.assertIsNone(state.view)
        self.assertTrue(page.dead)

    def test_evaluation_live_run_isolation_and_pinned_step(self):
        from types import SimpleNamespace

        w, lab = self.w, self.lab
        w.timer.stop()
        key, (node, job) = next(iter(lab.live.items()))
        node.state, node.conn = "在线", SimpleNamespace(transport=None)
        try:
            src = w.training.get(node, job)
            src.loaded = True
            src.next = time.monotonic() + 10000
            src.points = {
                ("A", "loss"): [(1, 100, 3), (2, 200, 2)],
                ("B", "loss"): [(1, 100, 9)],
            }
            src.timestamp = 200
            lab.start_evaluation(key)
            page = lab.page
            s = page.state
            self.wait(lambda: s.view and not page.busy)
            self.assertEqual(s.view.data.lines["loss"], {1: 3, 2: 2})
            page.pick(1)
            src.points["A", "loss"].append((3, 300, 1))
            src.timestamp = 300
            page.refresh()
            self.wait(lambda: not page.busy and 3 in s.view.steps)
            self.assertEqual(s.step, 1)
            page.choose_run("B")
            self.wait(lambda: not page.busy and s.view)
            self.assertEqual(s.view.data.lines["loss"], {1: 9})
            page.choose(self.keys[1])
            page.choose(self.keys[2])
            self.wait(lambda: not page.busy and s.view)
            self.assertEqual(s.view.data.name, "Gamma")
            self.assertEqual(s.view.data.lines["eval/score"][0], -2)
        finally:
            node.conn = None

    def test_live_without_scalars_then_late_log_and_separate_run(self):
        from types import SimpleNamespace
        from lab.run_dialogs import Config
        from lab.runstate import Run
        from PySide6.QtWidgets import QPlainTextEdit

        w, lab = self.w, self.lab
        w.timer.stop()
        key, (node, job) = next(iter(lab.live.items()))
        node.state, node.conn = "在线", SimpleNamespace(transport=None)
        try:
            src = w.training.get(node, job)
            src.loaded = True
            src.next = time.monotonic() + 10000
            s = Run(key, "seed1")
            s.configure(dict(log="/work/train.log"))
            stamp = int(time.time()) - 100
            s.log.append(dict(text="last line\n", cursor={}), stamp + 90)
            s.parameters({"seed": 1}, stamp, "config.json")
            s.condition("silent", stamp + 60, 360, 300)
            lab.sampling.runs[key, s.name] = s
            lab.run_choices[key] = s.name
            lab.navigate("monitor", [key])
            self.wait(lambda: lab.page.state is s and lab.page.sequence)
            self.assertFalse(lab.page.tags)
            self.assertIn("last line", lab.page.findChild(QPlainTextEdit).toPlainText())
            dialog = Config(lab.page, 0)
            dialog.reject()
            dialog.deleteLater()
            src.points = {
                ("seed1", "accuracy"): [(1, stamp, 0.1), (2, stamp + 10, 0.5)],
                ("seed2", "accuracy"): [(5, stamp, 0.8)],
            }
            src.timestamp = stamp + 90
            lab.page.refresh(True)
            self.assertEqual(lab.page.sequence[-1][1], stamp + 90)
            lab.page.move_wall(stamp + 90)
            self.assertIsNone(lab.page.pos)
            self.assertEqual(lab.page.tiles[0][0].text(), "—")
            lab.page.move(2)
            self.assertEqual(lab.page.wall, stamp + 10)
            self.assertEqual(lab.page.pause_log.text(), "继续跟随")
            lab.page.pause_log.click()
            self.assertIsNone(lab.page.wall)
            self.assertTrue(lab.page.follow)
            self.assertIn("last line", lab.page.log_edit.toPlainText())
            lab.navigate("incidents")
            self.wait(lambda: getattr(lab.page, "event", None))
            lab.page.ack()
            self.assertTrue(s.events[0]["reviewed"])
            self.assertTrue(s.unresolved)
            lab.page.change_run("seed2")
            self.wait(lambda: lab.page.run == "seed2")
            self.assertFalse(lab.page.state.events)
            self.assertFalse(lab.page.state.log.lines)
        finally:
            node.conn, node.state = None, "未连接"

    def test_global_library_has_no_charts_or_connections(self):
        lab = self.lab
        p = lab.page
        self.assertEqual(len(lab.live), 1)
        self.assertEqual(len(lab.stored), 3)
        self.assertEqual(len(p.keys), 3)
        self.assertFalse(p.findChildren(Plot))
        self.assertEqual(lab.loaded, {})
        self.assertEqual(self.w.training.lab_keys, set())
        self.assertEqual([w.text() for w in p.total_labels[:4]], ["3", "2", "3", "3"])
        p.query.setText("train@192.0.2.2")
        self.assertEqual(p.keys, [self.keys[1]])
        p.query.setText("")
        p.source_by("")
        self.assertEqual(p.keys, [self.keys[2]])
        p.source_by(None)
        p.reorder("name")
        self.assertEqual(p.keys, self.keys)
        for i in range(3):
            self.assertFalse(p.list.isColumnHidden(i + 1))
            QTest.mouseClick(
                p.list.viewport(),
                Qt.LeftButton,
                Qt.NoModifier,
                p.list.visualItemRect(p.list.item(i, 0)).center(),
            )
        self.assertCountEqual(lab.selected, self.keys)
        self.assertEqual(lab.loaded, {})
        self.assertFalse(lab.busy)
        p.clear_selected()
        self.assertFalse(lab.selected)

        def dismiss():
            d = self.app.activeModalWidget()
            if d:
                d.reject()

        QTimer.singleShot(120, dismiss)
        p.show_details(1)
        self.wait(lambda: not lab.busy)
        self.assertFalse(lab.loaded)
        self.w.resize(866, 582)
        self.wait(lambda: lab.page.list.width() < 860)
        lab.page.fit()
        self.assertTrue(all(not lab.page.list.isColumnHidden(j) for j in (1, 2, 3)))

    def test_open_three_sources_switch_views_and_edit_tag(self):
        lab = self.lab
        lab.selected = self.keys.copy()
        lab.page.analyze()
        self.wait(
            lambda: (
                lab.view.get("metrics")
                and not lab.busy
                and hasattr(lab.page, "results")
            )
        )
        self.assertEqual(lab.view["sources"], self.keys)
        self.assertEqual(len(lab.groups()), 3)
        self.assertEqual(len(lab.page.plots), 3)
        d = MetricEditor(lab.page, list(lab.groups().values()), lab.view)
        d.show()
        self.app.processEvents()
        title = next(m for m in d.metrics if m["tag"] == "eval/score")
        i = d.metrics.index(title)
        d.choose_tag(i, 2)
        combo = d.map.cellWidget(i, 2)
        val = combo.findData("validation/score")
        self.assertGreater(val, 0)
        combo.hidePopup()
        combo.activated.emit(val)
        self.assertEqual(title["tags"][self.keys[1]], "validation/score")
        d.choose_tag(i, 3)
        combo = d.map.cellWidget(i, 3)
        combo.hidePopup()
        combo.activated.emit(0)
        d.apply()
        self.assertEqual(d.result(), QDialog.Accepted)
        lab.view = d.view
        d.deleteLater()
        lab.page.change()
        results = lab.page.results[title["id"]]
        self.assertEqual([r["mean"] for r in results], [24, 23, None])
        with patch.object(QInputDialog, "getText", return_value=("Accuracy", True)):
            lab.save_view()
        lab.page.change(end=12)
        with patch.object(QInputDialog, "getText", return_value=("12 Steps", True)):
            lab.save_view(True)
        book = views.library(self.lib)
        self.assertEqual([v["name"] for v in book["views"]], ["12 Steps", "Accuracy"])
        lab.navigate("library")
        self.assertFalse(lab.loaded)
        lab.open_view(book["views"][1])
        self.wait(
            lambda: (
                len(lab.loaded) == 3 and not lab.busy and lab.page.exporter.isEnabled()
            )
        )
        self.assertIsNone(lab.view["end"])
        self.assertEqual(lab.page.results[title["id"]][1]["tag"], "validation/score")
        self.assertEqual(lab.page.results[title["id"]][2]["n"], 0)
        lab.open_view(book["views"][0])
        self.assertEqual(lab.view["end"], 12)
        self.assertEqual(lab.page.results[title["id"]][0]["mean"], 12)
        self.w.resize(845, 610)
        self.wait(lambda: lab.width() < 920 and lab.page.exporter.isEnabled())
        self.assertLessEqual(lab.page.plots[0].width(), lab.width())
        lab.navigate("monitor", self.keys[:1])
        self.wait(lambda: bool(lab.page.sequence))
        lab.page.move(7)
        self.assertEqual(lab.page.pos, 7)
        lab.page.latest()
        self.assertEqual(lab.page.sequence[-1][0], 24)
        lab.navigate("library")
        self.assertFalse(lab.loaded)
