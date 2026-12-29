"""Synthetic TensorBoard event files, desktop cards and original-value fidelity."""

import base64
import json
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtWidgets import QApplication, QFrame
from PySide6.QtTest import QTest
from app import application
from test_event_reader import binary, tensor, summary, varint
from test_rich_events import plugin
from training import events, rich_data
from training.media import MediaPool
from training.text_data import parse, compare, plain
from training.text_view import TextView
from visual import layout


def read(raw):
    return parse({"text": raw, "partial": False})


class TextTests(unittest.TestCase):
    def test_objects_differences_and_colliding_paths(self):
        rows = compare(
            [
                read('{"a.b":0,"a":{"b":5},"flag":false}'),
                read('{"a":{"b":"5"},"flag":false,"a.b":0,"other":null}'),
            ]
        )
        self.assertEqual(
            [i[0] for i in rows], [("a.b",), ("a", "b"), ("flag",), ("other",)]
        )
        self.assertEqual([r[2][1] for r in rows], [False, True, False, True])
        self.assertEqual(rows[1][1], ["5", '"5"'])
        self.assertEqual(rows[3][1], ["-", "null"])

    def test_array_markdown_yaml_and_tensor(self):
        data = read('[{"name":"a","n":3},{"name":"b","rate":0.1}]')
        self.assertEqual(data.headers, ("name", "n", "rate"))
        self.assertEqual(list(map(plain, data.rows[1])), ["b", "-", "0.1"])
        self.assertEqual(read("[[1,2],[3,4]]").rows, [[1, 2], [3, 4]])
        self.assertEqual(read("[1,2]").rows, [[1], [2]])
        self.assertEqual(read("|A|B|\n|---|:---:|\n|1|a\\|b|").rows, [["1", "a|b"]])
        self.assertEqual(read("model: llama\nlr: 0.2").fields[("lr",)], "0.2")
        self.assertFalse(read("model: !unsafe\nlr: 2").fields)

    def test_refuse_to_invent_data(self):
        for text in (
            "hello\nworld",
            "{broken",
            "{}",
            "[]",
            '{"key":5,"key":4}',
            "[[1],[1,2]]",
            '{"oops":NaN}',
            '{"oops":1e309}',
            '{"a":"\\uD800"}',
            "[" * 4000 + "]" * 4000,
        ):
            doc = read(text)
            self.assertEqual(doc.raw, text)
            self.assertFalse(doc.headers or doc.fields)
        self.assertFalse(parse({"text": '{"ok":true}', "partial": True}).fields)

    def test_preserve_shaped_text_and_crc_checked_on_demand_read(self):
        shape = binary(2, binary(2, b"\x08" + varint(2)) * 2)
        matrix = tensor(
            "matrix",
            7,
            shape
            + b"".join(binary(8, s.encode()) for s in ["a", "b\nc", "d", "单元格📈"]),
        ) + plugin("text")
        text = json.dumps({"val": "x" * 9000}).encode()
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "events.out.tfevents.test"
            path.write_bytes(
                summary(8, matrix, tensor("long", 7, binary(8, text)) + plugin("text"))
            )
            req = dict(path=tmp, rich=True)
            reply = events.query(req)
            rows = {r["tag"]: r["value"] for r in reply["rich"]}
            self.assertEqual(
                parse(rows["matrix"]).rows, [["a", "b\nc"], ["d", "单元格📈"]]
            )
            loc = rows["long"]
            self.assertTrue(loc["partial"])
            self.assertEqual(len(rich_data.merge({}, reply["rich"])), 2)
            self.assertEqual(
                base64.b64decode(events.query(dict(req, media=loc))["data"]), text
            )
            self.assertIn(
                "error", events.query(dict(req, media=dict(loc, crc="wrong")))
            )
            path.unlink()
            self.assertIn("error", events.query(dict(req, media=loc)))

    def test_card_detail_raw_toggle_and_csv(self):
        app = QApplication.instance() or application()
        parent = QFrame()
        box = layout(parent, True)
        src = SimpleNamespace(preview_mode={})
        panel = TextView(SimpleNamespace(media=MediaPool(parent)), src, "config", box)
        box.addWidget(panel)
        left = '{"lr":0.001,"train":{"batch":64,"entry":"=1+1"}}'
        right = left.replace("64", "128")
        rows = [
            (name, "", src, name, (step, 1, {"payload": {"text": s}}))
            for name, step, s in (("base", 5, left), ("new", 4, right))
        ]
        panel.set_records(rows)
        self.assertEqual(panel.tree.columnCount(), 3)
        self.assertEqual(panel.tree.topLevelItemCount(), 2)
        panel.diff.setChecked(True)
        self.assertEqual(len(panel.data), 2)
        self.assertEqual(panel.data[-1], ["train / batch", "64", "128"])
        panel.diff.setChecked(False)
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "table.csv"
            with patch(
                "training.text_view.QFileDialog.getSaveFileName",
                return_value=(str(path), "csv"),
            ):
                panel.save()
            self.assertIn("'=1+1", path.read_text(encoding="utf-8-sig"))
        panel.mode.setCurrentIndex(2)
        self.assertEqual(panel.raw.toPlainText(), left)
        panel.pick.setCurrentIndex(1)
        self.assertEqual(panel.raw.toPlainText(), right)
        panel.mode.setCurrentIndex(1)
        parent.show()
        panel.set_records(
            [("other", "", src, "other", (7, 1, {"payload": {"text": "普通文本"}}))]
        )
        # A first show can take longer than a single timer tick on cold Qt.
        for _ in range(150):
            if not panel.parse_timer.isActive():
                break
            QTest.qWait(10)
        self.assertFalse(panel.parse_timer.isActive())
        self.assertEqual(panel.raw.toPlainText(), "普通文本")
        self.assertFalse(panel.tip.isHidden())
        panel.set_records([])
        self.assertFalse(panel.raw.toPlainText())
        parent.deleteLater()
        app.processEvents()
