"""Single-curve pivot tables, exercised with real archives and independent references."""

import csv
import dataclasses
import io
import json
import statistics
import tempfile
import threading
import unittest
import zipfile
from pathlib import Path

from test_event_reader import scalar

from lab import archive


class PivotTests(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.root = Path(t.name).resolve()
        self.csv = self.root / "trials.csv"
        self.csv.write_text(
            "source,run_id,benchmark,task,model,seed,lr,tag,step,value\n"
            + "".join(
                f"{host},{run},SMAC,{task},{model},{seed},0.001,{tag},{step},{v}\n"
                for host, run, task, model, seed, tag, values in (
                    (
                        "Atlas",
                        "01",
                        "3m",
                        "A",
                        17,
                        "score",
                        [0.88417, 0.91048, 0.88857, 0.90589, 0.89085],
                    ),
                    ("Orion", "01", "3m", "A", 42, "score", [1, 2, 3]),
                    ("Atlas", "02", "3m", "B", 17, "score", [0]),
                    ("Atlas", "03", "8m", "A", 17, "loss", [2, 4, 6]),
                )
                for step, v in enumerate(values, 1)
            ),
            encoding="utf-8-sig",
        )

    def module(self):
        import importlib.util

        self.assertIsNotNone(
            importlib.util.find_spec("lab.pivot"), "No pivot engine installed"
        )
        from lab import pivot

        return pivot

    def test_statistics_do_not_pool_seeds_and_do_preserve_zero(self):
        p = self.module()
        data = p.read_csv(self.csv)
        plan = p.new_plan(data)
        plan.rows = ["benchmark", "task"]
        plan.cols = ["model", "lr"]
        plan.layers = ["seed"]
        plan.pick = {"seed": ["17"]}
        plan.filters = []
        plan.metrics = [
            p.Metric(
                "score",
                scale=100,
                stats=[
                    "avg",
                    "var",
                    "med",
                    "sd",
                    "pop",
                    "first",
                    "last",
                    "diff",
                    "min",
                    "max",
                    "n",
                ],
            )
        ]
        result = p.compute(data, plan)
        self.assertEqual(result.counts, {"one": 2, "missing": 2})
        first = result.cell(0, 0, 0)
        self.assertEqual(first.owner.run, "01")
        self.assertEqual(first.owner.fields["source"], "Atlas")
        self.assertEqual(first.stats["n"], 5)
        self.assertAlmostEqual(first.stats["avg"], 89.5992)
        self.assertAlmostEqual(first.stats["var"], 1.3228962)
        self.assertAlmostEqual(first.stats["pop"], 1.05831696)
        self.assertAlmostEqual(first.stats["sd"], 1.3228962**0.5)
        self.assertAlmostEqual(first.stats["med"], 89.085)
        self.assertAlmostEqual(first.stats["diff"], 89.085 - 88.417)
        self.assertAlmostEqual(first.stats["min"], 88.417)
        self.assertAlmostEqual(first.stats["max"], 91.048)
        self.assertIn("avg", first.best)
        second = result.cell(0, 1, 0)
        self.assertEqual(second.stats["avg"], 0)
        self.assertIsNone(second.stats["var"])
        self.assertEqual(second.stats["pop"], 0)
        self.assertEqual(result.cell(1, 0, 0).status, "missing")
        plan.move("seed", None)
        first = p.compute(data, plan).cell(0, 0, 0)
        self.assertEqual(first.status, "conflict")
        self.assertFalse(first.stats)
        self.assertEqual(len(first.options), 2)
        plan.pins[first.key] = first.options[1].uid
        first = p.compute(data, plan).cell(0, 0, 0)
        self.assertTrue(first.pinned)
        self.assertEqual(first.stats["avg"], 200)
        plan.move("seed", "cols")
        self.assertFalse(plan.pins)
        self.assertEqual(len(p.compute(data, plan).cols), 3)

    def test_independent_windows_filters_and_reusable_plans(self):
        p = self.module()
        data = p.read_csv(self.csv)
        plan = p.new_plan(data)
        plan.rows = ["task"]
        plan.cols = ["model"]
        plan.layers = ["seed"]
        plan.filters = []
        plan.pick = {"seed": ["17"], "model": ["A"]}
        plan.metrics = [
            p.Metric("score", window="step", start=1, end=2, label="Early"),
            p.Metric("score", window="last", last=2),
            p.Metric("loss"),
            p.Metric("score", window="step", start=7, end=8),
        ]
        plan.name = "My table"
        rotated = p.Plan.parse(plan.dump())
        self.assertEqual(rotated, plan)
        result = p.compute(data, rotated)
        self.assertEqual(len(result.cols), 1)
        self.assertAlmostEqual(
            result.cell(0, 0, 0).stats["avg"], (0.88417 + 0.91048) / 2
        )
        self.assertAlmostEqual(
            result.cell(0, 0, 1).stats["avg"], (0.90589 + 0.89085) / 2
        )
        self.assertEqual(result.cell(1, 0, 2).stats["avg"], 4)
        self.assertEqual(result.cell(0, 0, 3).status, "range")
        self.assertNotEqual(result.cell(0, 0, 0).key, result.cell(0, 0, 1).key)
        for changes in (
            {"rows": ["model"]},
            {"layers": ["missing"]},
            {"metrics": []},
            {"pick": {"seed": ["17", "42"]}},
            {"sources": ["../bad"]},
        ):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                p.Plan.parse(dict(plan.dump(), **changes))
        with self.assertRaises(ValueError):
            p.compute(data, dataclasses.replace(plan, rows=["nonexistent"]))

    def save(self):
        key = "b" * 64
        src = self.root / "source"
        src.mkdir(exist_ok=True)
        (src / "config.json").write_text(
            json.dumps(
                {"model": "M", "seed": 17, "password": "omit", "custom": {"steps": 7}}
            )
        )
        (src / "events.out.tfevents.1").write_bytes(
            b"".join(scalar(i, 5000 if i == 413 else i, "tag/a") for i in range(1005))
        )
        archive.save(
            self.root,
            key=key,
            name="Test",
            path="/x",
            origin="Atlas",
            items=archive.choose(archive.discover(archive.Source(src))),
        )
        return key

    def test_reads_full_archive_and_rejects_mixed_generations(self):
        p = self.module()
        key = self.save()
        data = p.read_archives(self.root, [key])
        self.assertEqual(data.runs[0].fields["custom.steps"], "7")
        self.assertNotIn("password", data.fields)
        plan = p.new_plan(data)
        plan.metrics = [p.Metric("tag/a", stats=["med", "n", "avg", "var"])]
        result = p.compute(data, plan)
        cell = result.cell(0, 0, 0)
        values = [5000 if i == 413 else i for i in range(1005)]
        self.assertEqual(cell.stats["n"], len(values))
        self.assertAlmostEqual(cell.stats["var"], statistics.variance(values))
        self.assertAlmostEqual(cell.stats["med"], statistics.median(values))
        self.assertAlmostEqual(cell.stats["avg"], statistics.mean(values))
        plan.metrics[0].window = "step"
        plan.metrics[0].start = 410
        plan.metrics[0].end = 413
        limited = p.compute(data, plan).cell(0, 0, 0)
        self.assertEqual(limited.stats["n"], 4)
        self.assertEqual(limited.stats["last"], 5000)
        plan.metrics[0].window = "last"
        plan.metrics[0].last = 2
        last = p.compute(data, plan).cell(0, 0, 0)
        self.assertEqual(last.stats["avg"], 1003.5)
        self.assertEqual(last.stats["med"], 1003.5)
        stop = threading.Event()
        stop.set()
        with self.assertRaises(archive.Cancelled):
            p.compute(data, plan, stop)
        self.save()
        with self.assertRaises(ValueError):
            p.compute(data, plan)

    def test_csv_metadata_and_nonfinite_handling(self):
        p = self.module()
        self.csv.write_text(
            "run_id,tag,step,value,optimizer\nr,t,2,inf,A\nr,t,1,0,A\nr,t,5,NA,A\nr,t,7,0.25,A\n"
        )
        data = p.read_csv(self.csv)
        self.assertEqual(data.skipped, 2)
        self.assertEqual(p.compute(data, p.new_plan(data)).cell(0, 0, 0).stats["n"], 2)
        for extra in ("r,t,1,2,A", "r,t,3,1,B", "r,t,no,3,A"):
            with self.subTest(extra=extra), self.assertRaises(ValueError):
                p.read_csv(self.csv, self.csv.read_bytes() + extra.encode())

    def test_user_dimensions_and_safe_numeric_exports(self):
        p = self.module()
        from lab.pivot import reports

        data = p.read_csv(self.csv)
        plan = p.new_plan(data)
        plan.overrides = {
            r.uid: {"group": "=treated" if r.fields["model"] == "A" else "control"}
            for r in data.runs
        }
        plan.rows = ["task"]
        plan.cols = ["group"]
        plan.layers = ["seed"]
        plan.pick = {"seed": ["17"]}
        plan.filters = []
        plan.metrics = [p.Metric("score", stats=["avg", "var", "n"])]
        plan.name = "=Excel"
        result = p.compute(data, plan)
        for axis in ("column", "row"):
            plan.axis = axis
            rows = list(reports.matrix(result, plan))
            self.assertEqual(len(rows), 3 if axis == "column" else 7)
            self.assertEqual(len({len(r) for r in rows}), 1)
            self.assertTrue(any(isinstance(x, float) for r in rows for x in r))
            self.assertNotIn(0, rows[-1])
        self.assertEqual(reports.safe("=danger"), "'=danger")
        self.assertEqual(reports.safe(-1.5), -1.5)
        for kind in ("wide", "long", "points", "xlsx"):
            path = self.root / ("output." + kind)
            reports.save(path, kind, data, plan, result)
            self.assertGreater(path.stat().st_size, 80)
            if kind == "xlsx":
                with zipfile.ZipFile(path) as z:
                    self.assertIsNone(z.testzip())
                    raw = z.read("xl/worksheets/sheet1.xml")
                    self.assertNotIn(b"<f>", raw)
                    self.assertIn(b"<mergeCells", raw)
                    self.assertIn(b"<v>0.895992", raw)
            else:
                rows = list(csv.reader(io.StringIO(path.read_text("utf-8-sig"))))
                self.assertEqual(len(set(map(len, rows))), 1)
                if kind == "points":
                    self.assertEqual(len(rows), 7)
                if kind == "long":
                    self.assertIn("run_id", rows[0])
                    self.assertEqual(len(rows), 5)

    def test_layout_presets_obey_running_filters_and_work_without_model(self):
        from lab.pivot.model import presets

        p = self.module()
        data = p.read_csv(self.csv)
        q = p.new_plan(data)
        q.metrics[0].window = "last"
        q.metrics[0].last = 4
        q.pick["model"] = ["A"]
        before = q.dump()
        plans = presets(data, q)
        self.assertIn("seed", plans)
        expanded = plans["seed"]
        self.assertEqual(expanded.cols, ["model", "seed"])
        self.assertEqual(expanded.pick, {"model": ["A"], "lr": ["0.001"]})
        self.assertEqual(p.compute(data, expanded).counts["one"], 2)
        self.assertEqual(expanded.metrics[0].last, 4)
        self.assertEqual(before, q.dump())
        self.assertEqual(len(plans["metrics"].metrics), 2)
        self.assertEqual(plans["metrics"].metrics[1].goal, "min")
        self.assertNotEqual(plans["metrics"].metrics[1].tag, q.metrics[0].tag)
        spread = plans["spread"]
        self.assertEqual(spread.metrics[0].stats, ["avg", "sd"])
        self.assertEqual(spread.style, "pm")
        self.assertEqual(p.Plan.parse(spread.dump()), spread)
        data = p.read_csv(
            self.csv, self.csv.read_bytes().replace(b"model", b"algorithm")
        )
        self.assertIn("algorithm", p.new_plan(data).cols)

    def test_bounded_trace_keeps_outliers_and_uses_paged_reads(self):
        from unittest.mock import patch

        from lab.pivot.engine import trace
        from lab.pivot.sources import Reader

        api = self.module()
        data = api.read_archives(self.root, [self.save()])
        plan = api.new_plan(data)
        cell = api.compute(data, plan).cell(0, 0, 0)
        samples, plot, count = trace(data, cell, plan.metrics[0])
        self.assertEqual((len(samples), count), (160, 1005))
        self.assertIn((413, 5000), plot)
        self.assertEqual(plot[0], (0, 0))
        self.assertEqual(plot[-1], (1004, 1004))
        self.assertEqual(plot, sorted(set(plot)))
        self.assertLessEqual(len(plot), 704)
        with patch.object(Reader, "rows", side_effect=AssertionError("full traversal")):
            samples, plot, count = trace(
                data, cell, plan.metrics[0], page=6, plot=False, total_known=count
            )
            self.assertEqual((len(samples), len(plot), count), (45, 0, 1005))
            self.assertEqual(samples[0], (960, 960, True))

    def test_invalid_long_tables_and_reserved_annotation_fields(self):
        api = self.module()
        data = api.read_csv(self.csv)
        plan = api.new_plan(data)
        for reserved in ("value", "tag", "step", "password", "archive_id"):
            plan.overrides = {data.runs[0].uid: {reserved: "1"}}
            with self.assertRaises(ValueError):
                api.Plan.parse(plan.dump())
        sample = b"run_id,tag,step,value\na,loss,1,0\na,loss,2,NaN\na,loss,3,-inf\na,loss,4,6"
        data = api.read_csv(self.csv, sample)
        self.assertEqual(data.skipped, 2)
        self.assertEqual(
            api.compute(data, api.new_plan(data)).cell(0, 0, 0).stats["avg"], 3
        )
        with self.assertRaises(ValueError):
            api.read_csv(self.csv, sample + b"\na,loss,1,99")
