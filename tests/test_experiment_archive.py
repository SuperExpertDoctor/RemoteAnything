import csv
import os
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from lab import analysis as a, archive as store, index
from test_event_reader import scalar


class ArchiveTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name).resolve()
        self.lib = base / "archive"
        self.src = base / "日志/agent"
        self.src.mkdir(parents=True)
        self.file = self.src / "events.out.tfevents.100"
        self.file.write_bytes(b"".join(scalar(i, i / 2) for i in range(16)))
        (self.src / "config.yaml").write_text(
            "seed: 17\nmodel:\n  depth: 4\n  api_key: OMIT\n", encoding="utf8"
        )
        (self.src / "model.pt").write_bytes(b"opaque pickle")
        self.key = "a" * 64
        self.folder = store.version(self.lib, self.key)

    def capture(self, **opts):
        files = store.discover(store.Source(self.src.parent))
        return store.save(
            self.lib,
            key=self.key,
            name="agent",
            origin="my-server",
            path="/log",
            items=store.choose(files, weights=opts.get("weights", "index")),
            **opts,
        )

    def test_local_roundtrip_and_real_incremental(self):
        _, meta = self.capture()
        self.assertEqual(meta["event_count"], 1)
        self.assertFalse((self.folder / "weights").exists())
        self.assertEqual(store.catalog(self.lib)[1], 0)
        data = index.read(self.folder, self.key)
        self.assertEqual(data.params, {"agent": {"seed": 17, "model.depth": 4}})
        self.assertNotIn("OMIT", (self.folder / "parameters.json").read_text())
        self.assertEqual(data.points["agent", "train/loss"][-1], (15, 915, 7.5))
        old = self.file.read_bytes()
        suffix = scalar(16, 8)
        self.file.write_bytes(old + suffix)
        _, new = self.capture(weights="all")
        self.assertEqual(
            new["transferred"],
            len(suffix)
            + (self.src / "model.pt").stat().st_size
            + (self.src / "config.yaml").stat().st_size,
        )
        self.assertEqual(
            (self.folder / "weights/agent/model.pt").read_bytes(), b"opaque pickle"
        )
        self.assertEqual(
            (self.folder / "events/agent" / self.file.name).read_bytes(), old + suffix
        )
        snapshot, _ = self.capture(snapshot=True)
        self.file.write_bytes(scalar(5))
        self.capture()
        self.assertEqual(
            index.read(store.version(self.lib, snapshot), snapshot).points[
                "agent", "train/loss"
            ][-1][0],
            16,
        )
        store.delete_version(self.lib, self.key)
        self.assertTrue(self.file.exists())
        self.assertIn(snapshot, store.catalog(self.lib)[0])

    def test_rollback_cancel_corrupt_quota(self):
        self.capture()
        data = (self.folder / "manifest.json").read_bytes()
        with self.assertRaises(ValueError):
            self.capture(quota=3)
        cancel = threading.Event()
        with self.assertRaises(store.Cancelled):
            self.capture(cancel=cancel, progress=lambda *args: cancel.set())
        with (
            patch("lab.index.build", side_effect=OSError("no space")),
            self.assertRaises(OSError),
        ):
            self.capture()
        self.assertEqual((self.folder / "manifest.json").read_bytes(), data)
        self.assertFalse(list(self.folder.parent.glob(".stage*")))
        (self.folder / "mine.txt").write_text("keep")
        with self.assertRaises(ValueError):
            store.delete_version(self.lib, self.key)
        with self.assertRaises(ValueError):
            self.capture()
        self.assertTrue((self.folder / "mine.txt").exists())

    def test_index_preserves_requested_points(self):
        self.file.write_bytes(b"".join(scalar(i, i) for i in range(500)))
        self.capture()
        g = index.read(self.folder, self.key, budget=20, steps=(47, 72))
        series = g.points["agent", "train/loss"]
        self.assertLess(len(series), 50)
        self.assertEqual(a.measure(series, 47, 5), 45)
        self.assertEqual(a.measure(series, 72, 5), 70)
        self.assertEqual(a.measure(series, 499, 5), 497)

    def test_sftp_scan_and_download(self):
        test = self

        class SFTP:
            normalize = lambda s, path: path

            def local(self, path):
                test.assertTrue(path.startswith("/tf"))
                return test.src.parent / path[4:]

            def lstat(self, path):
                return self.local(path).lstat()

            def listdir_iter(self, path, **kw):
                from types import SimpleNamespace

                for p in self.local(path).iterdir():
                    a = p.lstat()
                    yield SimpleNamespace(
                        filename=p.name,
                        st_mode=a.st_mode,
                        st_size=a.st_size,
                        st_mtime=a.st_mtime,
                    )

            def open(self, path, mode, **kwargs):
                test.assertEqual(mode, "rb")
                return self.local(path).open("rb")

        sftp = SFTP()
        files = store.discover(store.Source("/tf", sftp))
        store.save(
            self.lib,
            key=self.key,
            name="agent",
            origin="SSH",
            path="/tf",
            items=files,
            client=sftp,
        )
        self.assertEqual(index.read(self.folder, self.key).tags, ["train/loss"])

    def test_invalid_names(self):
        for name in (
            "/a",
            "a/../b",
            "b\\c",
            "a:c",
            "drive/C:",
            "COM1",
            "AUX.txt",
            "a//b",
            "a ",
        ):
            with self.assertRaises(ValueError):
                store.relative(name)
        with self.assertRaises(ValueError):
            store.version(self.lib, self.key + "@..")
        if os.name != "nt":
            (self.src / "outside").symlink_to(self.lib)
            self.assertEqual(len(store.discover(store.Source(self.src.parent))), 3)

    def test_formula_protection(self):
        p = self.src / "analysis.csv"
        a.export(p, ["name", "value"], [["=CMD()", 3], ["test", -0.5]])
        with p.open(encoding="utf-8-sig") as f:
            rows = list(csv.reader(f))
        self.assertEqual(rows[1], ["'=CMD()", "3"])
        self.assertEqual(rows[2], ["test", "-0.5"])
        a.export(p, ["parameter"], [["a_b%"]], True)
        self.assertIn(r"a\_b\%", p.read_text())


class AnalysisTests(unittest.TestCase):
    def test_missing_values_no_lookahead_per_seed_summary(self):
        g = a.Group(
            "a",
            "A",
            {
                ("s1", "y"): [(10, 2, 2), (15, 4, 4), (20, 5, 10)],
                ("s2", "y"): [(12, 2, 8), (16, 3, 10)],
                ("s1", "x"): [(2, 2, 2)],
            },
            {"s1": {"lr": 0.1}, "s2": {}},
        )
        self.assertEqual(a.shared_step([g], "y"), 16)
        r = a.summarize([g], "y", 15, tail=5)[0]
        self.assertEqual(r["mean"], 5.5)
        self.assertAlmostEqual(r["sd"], 3.535534, places=5)
        self.assertEqual(a.summarize([g], "y", 20)[0]["n"], 1)
        self.assertIsNone(a.summarize([g], "y", 21)[0]["mean"])
        self.assertEqual(
            a.summarize([g], "y", 15, axis="metric", field="x", xstep=2)[0]["mean"], 4
        )
        self.assertEqual(
            a.summarize([g], "y", 15, axis="parameter", field="lr")[0]["n"], 1
        )
        self.assertEqual(a.aligned([(1, 2)], [(5, 60, 1)])[0][1], None)
