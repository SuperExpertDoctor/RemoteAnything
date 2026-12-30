"""Single-run reports must not splice observations across steps, splits or runs."""

import csv
import io
import sqlite3
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from lab.evaluation.model import (
    Column,
    Group,
    Breakdown,
    Report,
    View,
    default_report,
    parse_report,
    save_templates,
    load_templates,
    tags,
    Summary,
)
from lab.evaluation.sources import parse_table, from_points, read_index
from lab.evaluation.exports import csv_text

TABLE = """Step\ttask/total\ttask/success\ttask/reach\tdecision/placed\ttrain/loss\teval/loss\tbehavior/repeat
0\t96\t2\t2\t4\t0.1\t0.32\t95.8%
3\t96\t14\t15\t72\t0.08\t\t25%
5\t96\t15\t26\t35\t0.06\t0.23\t61.5%
7\t96\t13\t33\t27\t0.04\t0.13\t70.8%"""


def sample():
    return parse_table(TABLE, "WebShop", "valid")[0]


def sample_report():
    cols = [
        Column("task/success", "成功", "task/total", "pair"),
        Column("task/reach"),
        Column("train/loss"),
        Column("eval/loss"),
    ]
    buy = [
        Column("task/success", "到达后买对", "task/reach", "both"),
        Column("task/success", "购买后满分", "decision/placed", "percent"),
    ]
    routes = [
        Breakdown("task/total", "task/reach", "task/success", "优质到达"),
        Breakdown("task/total", "decision/placed", "task/success", "下单"),
    ]
    return Report(
        [Group("任务表现", cols), Group("购买决策", buy)], Summary([], routes)
    )


class ReportTests(unittest.TestCase):
    def test_linked(self):
        d = sample()
        v = View(d, sample_report())
        self.assertEqual(v.steps, (0, 3, 5, 7))
        cols = v.report.groups[1].columns
        self.assertEqual(v.display(cols[0], 7), "13 / 33 · 39.4%")
        self.assertEqual(v.display(cols[1], 7), "48.15%")
        self.assertEqual(v.display(v.report.groups[0].columns[-1], 3), "—")
        self.assertEqual(v.outcomes(7), (13, 20, 63))
        self.assertEqual(v.outcomes(7, 1), (13, 14, 69))
        self.assertAlmostEqual(v.number(cols[0], 5), 100 * 15 / 26)
        self.assertEqual(v.display(Column("behavior/repeat"), 7), "70.8%")
        self.assertEqual(v.visible_columns(0)[1].tag, "task/reach")
        self.assertEqual(v.series(cols[0])[-1][0], 7)
        self.assertEqual(len(default_report(d).groups), 5)

    def test_zero_missing_and_incorrect_subset(self):
        d = parse_table("Step,a,b\n0,0,0\n1,,8\n2,3,9")[0]
        ratio = Column("a", "正确率", "b", "percent")
        v = View(d, Report([Group("质量", [ratio])], Summary([ratio])))
        self.assertEqual([v.display(ratio, i) for i in range(3)], ["—", "—", "33.33%"])
        for wrong in ["Step,a,b\n1,4,2", "Step,a,b\n1,-4,2", "Step,a,b\n1,4,0"]:
            with self.assertRaises(ValueError):
                View(parse_table(wrong)[0], v.report)
        with self.assertRaises(ValueError):
            View(
                sample(),
                Report(
                    [Group("A", [Column("task/total")])],
                    Summary(
                        [],
                        [Breakdown("task/reach", "task/total", "task/success", "bad")],
                    ),
                ),
            )

    def test_checkpoint_labels_are_not_selection_or_template_fields(self):
        d = parse_table("Step,step_label,metric\n0,Base,2\n4,Validation,4")[0]
        v = View(d, default_report(d))
        self.assertEqual(d.checkpoint(0), "0 · Base")
        self.assertEqual(set(d.lines), {"metric"})
        rows = list(csv.reader(io.StringIO(csv_text(v, 0))))
        self.assertEqual(rows[2][5:7], ["", "Validation"])
        self.assertTrue(rows[1][5])
        with self.assertRaises(ValueError):
            parse_table("step,step_label,tag,value\n1,A,x,1\n1,B,y,2")

    def test_table_validation(self):
        for invalid in [
            "Step,A,A\n0,1,2",
            "Step,x\n0,1\n0,2",
            "X,y\n1,2",
            "Step,x\n-1,0",
            "Step,x\n0,8%\n1,3",
            "Step,x\n0,1e500",
            "Step,x\n0,=HYPERLINK(3)",
            "step,x\n1,",
            "Step,x\n1,23,45",
        ]:
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                parse_table(invalid)
        rows = parse_table(
            "step,run_id,eval_set,tag,value\n0,one,val,x,1\n0,two,val,x,4\n0,one,test,x,5\n0,one,val,y,2"
        )
        self.assertEqual(len(rows), 3)
        self.assertEqual(rows[0].lines, {"x": {0: 1}, "y": {0: 2}})
        self.assertEqual(rows[1].run, "two")
        self.assertEqual(rows[2].scope, "test")
        self.assertEqual(
            parse_table(
                '{"step":1,"metrics":{"eval":{"x":1}}}\n{"step":2,"metrics":{"eval":{"x":2}}}'
            )[0].lines,
            {"eval/x": {1: 1, 2: 2}},
        )
        self.assertEqual(
            parse_table('[{"Step": 1, "score":0.1}]')[0].lines["score"][1], 0.1
        )
        self.assertEqual(parse_table("Step,rate\n0,1e-7")[0].lines["rate"][0], 1e-7)

    def test_index_never_substitutes_or_downsamples(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            db = sqlite3.connect(root / "index.sqlite3")
            db.execute(
                "CREATE TABLE points(run TEXT,tag TEXT,step INTEGER,wall REAL,value REAL, PRIMARY KEY(run,tag,step)) WITHOUT ROWID"
            )
            db.executemany(
                "INSERT INTO points VALUES('run1','tag',?,1000,?)",
                ((i, i * 0.1) for i in range(24001)),
            )
            db.execute("INSERT INTO points VALUES('other','tag',8321,1001,20)")
            db.commit()
            db.close()
            d = read_index(root, "run1", "M", "local", None)
            self.assertEqual(len(d.lines["tag"]), 24001)
            self.assertAlmostEqual(d.lines["tag"][8321], 832.1)
            with self.assertRaises(ValueError):
                read_index(root, "not-there", "M", "local", None)
        d = from_points(
            {("a", "v"): [(8, 1, 7), (9, 2, float("nan"))], ("b", "v"): [(8, 1, 4)]},
            "a",
            "M",
            "cached",
        )
        self.assertEqual(d.lines["v"], {8: 7})
        self.assertEqual(tags(d), ["v"])

    def test_templates_reject_bad_data_and_do_not_retain_values(self):
        plan = sample_report()
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            save_templates(root, {"我的模板": plan})
            loaded = load_templates(root)
            self.assertEqual(loaded["我的模板"], plan)
            self.assertNotIn(
                "70.8", next(root.glob("*.json")).read_text(encoding="utf8")
            )
            with self.assertRaises(ValueError):
                View(parse_table("Step,x\n1,1")[0], plan)
            with self.assertRaises(ValueError):
                parse_report({"groups": []})
            with self.assertRaises(ValueError):
                parse_report(
                    {
                        "groups": [
                            {"title": "x", "columns": [{"tag": "x", "format": "bogus"}]}
                        ]
                    }
                )
        self.assertEqual(View(sample(), plan).display(Column("task/success"), 7), "13")

    def test_flat_export_rows(self):
        d = sample()
        rows = list(csv.reader(io.StringIO(csv_text(View(d, sample_report()), 7))))
        self.assertEqual(len(rows), 5)
        self.assertEqual(len({len(row) for row in rows}), 1)
        self.assertIn("33", rows[4])
        self.assertTrue(any(x.startswith("39.39393") for x in rows[4]))
        self.assertIn("", rows[2])
        d.name = "=danger"
        self.assertIn("'=danger", csv_text(View(d, default_report(d)), 3))

    def test_sparse_trace_and_print_inputs(self):
        d = sample()
        c = Column("eval/loss")
        v = View(d, sample_report())
        trace = v.trace(c)
        self.assertTrue(any(y is None for x, y in trace))
        self.assertEqual(v.display(c, 3), "—")
        self.assertEqual(v.display(c, 5), "0.23")

    def test_excel_export_is_safe_and_atomic(self):
        import threading
        import zipfile
        from lab.evaluation.exports import save
        from lab.archive import Cancelled

        d = sample()
        d.name = "=1+1"
        view = View(d, sample_report())
        with TemporaryDirectory() as tmp:
            f = Path(tmp) / "report.xlsx"
            save(f, view, 7)
            with zipfile.ZipFile(f) as z:
                flat = z.read("xl/worksheets/sheet1.xml")
                self.assertIn(b"=1+1", flat)
                self.assertNotIn(b"<f>", flat)
                self.assertIn(b"decision/placed", z.read("xl/worksheets/sheet2.xml"))
            stop = threading.Event()
            stop.set()
            f.write_bytes(b"keep")
            with self.assertRaises(Cancelled):
                save(f, view, 7, 0, stop)
            self.assertEqual(b"keep", f.read_bytes())
