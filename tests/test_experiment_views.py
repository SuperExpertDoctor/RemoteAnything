"""Multi-source, multi-view comparisons, archive inventory and migration."""

import copy
import csv
import json
import tempfile
import threading
import unittest
from pathlib import Path

from lab import analysis, archive, storage, views
from lab.analysis import Group
from test_event_reader import scalar


def make_groups():
    a = Group(
        "a",
        "Atlas",
        {
            ("seed-1", "eval/accuracy"): [(0, 0, 1), (10, 12, 4), (20, 20, 7)],
            ("seed-2", "eval/accuracy"): [(0, 0, 2), (10, 10, 6)],
            ("seed-1", "train/loss"): [(0, 0, 3), (10, 11, 1)],
        },
        {"seed-1": {"lr": 0.01}, "seed-2": {"lr": 0.02}},
    )
    b = Group(
        "b",
        "Orion",
        {
            ("seed-3", "test/acc"): [(0, 1, 0), (9, 10, 1), (11, 12, 2)],
            ("seed-3", "train/loss"): [(0, 0, 1), (10, 11, 0)],
        },
        {"seed-3": {"lr": 0.001}},
    )
    return [a, b]


class Comparisons(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.groups = make_groups()
        self.view = v = views.new_view(self.groups, "训练表现")
        self.acc = views.metric("eval/accuracy", self.groups)
        self.acc["tags"]["b"] = "test/acc"
        self.loss = views.metric("train/loss", self.groups)
        v["metrics"] = [self.acc, self.loss]
        v["id"] = "training"

    def test_aliases_actual_observation_budget_and_baseline(self):
        v = self.view
        self.assertEqual(views.finish_step(v, self.groups), 10)
        a, b = views.evaluate(v, self.groups, self.acc)
        self.assertEqual(a["mean"], 5)
        self.assertAlmostEqual(a["sd"], 2**0.5)
        self.assertEqual((a["n"], b["n"], b["mean"], b["delta"]), (2, 1, 1, -4))
        self.assertEqual(b["line"][-1][1], 1)
        v["end"] = 12
        a, b = views.evaluate(v, self.groups, self.acc)
        self.assertEqual((a["mean"], a["n"]), (4, 1))
        self.assertIsNone(b["mean"])
        self.assertIsNone(b["delta"])
        self.assertEqual(views.as_text(b), "—")
        v["end"] = 10
        v["tail"] = 5
        self.assertEqual(views.evaluate(v, self.groups, self.acc)[0]["mean"], 3.25)

    def test_skip_is_independent_per_experiment_per_metric(self):
        self.acc["tags"]["b"] = ""
        views.set_experiments(self.view, self.groups)
        a, b = views.evaluate(self.view, self.groups, self.acc)
        self.assertEqual(b["n"], 0)
        self.assertEqual(a["mean"], 5)
        self.assertEqual(
            views.evaluate(self.view, self.groups, self.loss)[1]["mean"], 0
        )
        views.set_experiments(self.view, self.groups[1:])
        self.assertNotIn("a", self.acc["tags"])
        self.assertEqual(self.view["reference"], "b")

    def test_param_metric_axes_match_by_seed_and_respect_run_exclusions(self):
        v = self.view
        v.update(axis="metric", x=self.loss["id"], xstep=0)
        a, b = views.evaluate(v, self.groups, self.acc)
        self.assertEqual((a["mean"], a["x"], a["n"]), (4, 3, 1))
        self.assertEqual((b["mean"], b["x"], b["n"]), (1, 1, 1))
        v.update(axis="parameter", x="lr", runs={"a": ["seed-2"]}, split=True)
        groups = views.materialize(v, {g.key: g for g in self.groups})
        a, b = views.evaluate(v, groups, self.acc)
        self.assertEqual(a["group"].key, "a#seed-2")
        self.assertEqual((a["mean"], a["x"]), (6, 0.02))
        self.assertEqual(b["delta"], -5)

    def test_two_views_roundtrip_and_auditable_export(self):
        v2 = copy.deepcopy(self.view)
        v2.update(
            name="Loss",
            id="second",
            metrics=[copy.deepcopy(self.loss)],
            end=5,
            reference="b",
        )
        views.persist(
            self.root, {"views": [self.view, v2], "records": {}, "draft": self.view}
        )
        data = views.library(self.root)
        v, v2 = data["views"]
        data["draft"]["metrics"].clear()
        self.assertEqual(v["metrics"][0]["tags"]["b"], "test/acc")
        self.assertEqual(len(v2["metrics"]), 1)
        self.assertEqual(views.finish_step(v2, self.groups), 5)
        self.groups[1].name = "=cmd"
        path = self.root / "raw.csv"
        analysis.export(path, ["experiment"], views.export_rows(v, self.groups))
        with path.open(encoding="utf-8-sig") as f:
            rows = list(csv.reader(f))[1:]
        self.assertEqual(len(rows), 6)
        self.assertEqual(rows[2][2], "'=cmd")
        self.assertEqual(rows[2][5], "test/acc")
        self.assertEqual(rows[2][8:10], ["10", "9"])
        self.assertEqual(rows[4][11], "—")

    def test_invalid_library_fails_without_erasing_user_data(self):
        path = self.root / "library.json"
        v = copy.deepcopy(self.view)
        v["metrics"][0]["tags"] = []
        for content in [
            {"views": [v], "records": {}},
            {"views": [], "records": {"a": {"ssh": "invalid"}}},
            {"draft": 43, "views": [], "records": {}},
        ]:
            archive.write_json(path, content)
            with self.assertRaises(ValueError):
                views.library(self.root)
            self.assertEqual(archive.read_json(path), content)

    def test_global_catalog_saves_routing_but_no_credentials(self):
        p = self.root / "experiment"
        p.mkdir()
        (p / "checkpoint.pt").write_bytes(b"model")
        (p / "events.out.tfevents.101").write_bytes(
            scalar(4, 2, "train/loss") + scalar(10, 3, "train/score")
        )
        destination = self.root / "tensorboard"
        for i, host in enumerate(["192.0.2.1", "2001:db8::1"]):
            archive.save(
                destination,
                key=("%064x" % (i + 1)),
                name="Model",
                origin="Atlas",
                path="/data/train",
                address=dict(
                    user="alice",
                    host=host,
                    port=2200,
                    password="NOT_FOR_EXPORT",
                    key="PRIVATE",
                ),
                items=archive.choose(archive.discover(archive.Source(p))),
            )
        data, skipped = archive.catalog(destination)
        self.assertEqual(skipped, 0)
        self.assertEqual(
            {r["ssh"] for r in data.values()},
            {"alice@192.0.2.1:2200", "alice@[2001:db8::1]:2200"},
        )
        for k, r in data.items():
            self.assertEqual(
                (r["scalar_count"], r["event_count"], r["runs"]), (2, 1, 1)
            )
            self.assertEqual((r["weight_count"], r["local_weights"]), (1, 0))
            meta = json.dumps(archive.manifest(archive.version(destination, k)))
            self.assertNotIn("NOT_FOR_EXPORT", meta)
            self.assertNotIn("PRIVATE", meta)

    def test_transfer_cancel_and_root_migration(self):
        from PySide6.QtCore import QSettings

        old = self.root / "old"
        new = self.root / "新路径"
        path = old / "archive/profiles/preferences.ini"
        path.parent.mkdir(parents=True)
        prefs = QSettings(str(path), QSettings.IniFormat)
        prefs.setValue("ops/logdir", str(self.root / "journals"))
        prefs.setValue(
            "ops/config",
            json.dumps({"folder": str(self.root / "recordings"), "seconds": 12}),
        )
        prefs.sync()
        del prefs
        name = "server-alice-" + "a" * 16
        for source in (
            old / "tensorboard/sample/events/file",
            old / "archive/records/record.json",
            self.root / "recordings" / (name + ".sqlite3"),
            self.root / "journals" / (name + ".log"),
            self.root / "journals/unrelated.log",
            old / "do-not-copy.txt",
        ):
            source.parent.mkdir(parents=True, exist_ok=True)
            source.write_bytes(b"test data")
        storage.plan(old, old, new)
        cancelled = threading.Event()
        with self.assertRaises(archive.Cancelled):
            storage.migrate(old, cancelled, lambda *_: cancelled.set())
        self.assertFalse(new.exists())
        self.assertEqual(storage.current(old), old)
        self.assertEqual(storage.migrate(old), new)
        self.assertEqual(storage.current(old), new)
        for source in (
            new / "tensorboard/sample/events/file",
            new / "archive/records/record.json",
            new / "samples" / (name + ".sqlite3"),
            new / "logs" / (name + ".log"),
            old / "tensorboard/sample/events/file",
        ):
            self.assertEqual(source.read_bytes(), b"test data")
        self.assertFalse((new / "logs/unrelated.log").exists())
        self.assertFalse((new / "do-not-copy.txt").exists())
        prefs = QSettings(
            str(new / "archive/profiles/preferences.ini"), QSettings.IniFormat
        )
        self.assertEqual(Path(prefs.value("ops/logdir")), new / "logs")
        cfg = json.loads(prefs.value("ops/config"))
        self.assertEqual(Path(cfg["folder"]), new / "samples")
        self.assertEqual(cfg["seconds"], 12)
        for target in (new, old, old / "archive", self.root):
            with self.assertRaises(ValueError):
                storage.validate(new, target)
