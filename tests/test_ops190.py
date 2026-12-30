"""Regression coverage for local monitoring, simulated monotonic process identities."""

import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from ops import domain as d
from ops import store


def frame(t, boot="boot", complete=True):
    return {
        "stamp": t,
        "boot": boot,
        "complete": complete,
        "rows": [
            {
                "pid": i,
                "start": i + 10,
                "user": "train",
                "uid": 42,
                "group": 3,
                "group_start": 13,
                "script": "train.py",
                "ticks": t * 5,
                "hz": 100,
                "cwd": "/srv/lin/code",
                "name": "python",
                "origin": "tmux",
                "evidence": "pane",
                "since": 10,
                "rss": 20480,
                "managed": True,
                "foreign": False,
            }
            for i in (3, 4)
        ],
        "gpu": [(3, 0, 300, 0.5), (3, 2, 512, 0.5), (4, 0, 256, 0)],
    }


def rows(t, prior=(), boot="boot", registry=None):
    return d.normalize(frame(t, boot), registry or [], {x["key"]: x for x in prior}, 5)


class Rules(unittest.TestCase):
    def test_members(self):
        a = d.add_member([], "/srv/lin", "")
        self.assertEqual(d.member("/srv/lin2", [a]), d.UNASSIGNED)
        self.assertEqual(d.member("/srv/lin/code", [a]), "lin")
        with self.assertRaises(ValueError):
            d.add_member([a], "/srv", "shared")
        with self.assertRaises(ValueError):
            d.add_member([a], "/srv/lin/code", "test")
        self.assertEqual(
            d.member("/srv/lin/code", [a, {"path": "/srv", "name": "x"}]), d.AMBIGUOUS
        )

    def test_no_cross_gap_rate(self):
        a = rows(100)
        self.assertEqual(rows(105, a)[0]["cpu_rate"], 5)
        self.assertIsNone(rows(220, a)[0]["cpu_rate"])
        self.assertIsNone(rows(105, a, "new")[0]["cpu_rate"])
        job = d.aggregate(a, "job")[0]
        self.assertEqual(d.values(job)["cards"], 2)
        self.assertEqual(job["gpu"]["0"], 556)

    def test_streak_and_optin(self):
        p = d.Evaluator()
        r = dict(d.rule(hold=10, action="stop"), enabled=True, grace=15)
        d.checked(r)
        registered = [dict(rows(100)[0], token="private", auto_allowed=True)]

        def run(t, rules=(r,)):
            return dict(
                p.evaluate(
                    {"job": d.aggregate(rows(t), "job")}, rules, registered, t, 5
                )
            )

        self.assertNotIn("open", run(100))
        self.assertNotIn("open", run(200))
        run(205)
        x = run(210)
        self.assertTrue(x.get("open"))
        self.assertTrue(x["pending"])
        self.assertNotIn("private", str(x["open"]))
        for i in (215, 220):
            self.assertNotIn("request", run(i))
        self.assertIn("request", run(225))
        self.assertNotIn("request", run(230))
        self.assertNotIn("request", run(235, []))
        p = d.Evaluator()
        registered[0]["auto_allowed"] = False
        run(100)
        self.assertFalse(run(110)["pending"])
        with self.assertRaises(ValueError):
            d.checked(dict(r, scope="member"))

    def test_or_rule_and_different_processes_keep_separate_proof(self):
        p = d.Evaluator()
        rule = dict(
            d.rule(hold=5),
            scope="pid",
            enabled=True,
            join="any",
            conditions=[["cards", ">", 5], ["rss", ">", 1]],
        )

        def run(t):
            return [
                ev
                for kind, ev in p.evaluate({"pid": rows(t)}, [rule], [], t, 5)
                if kind == "open"
            ]

        self.assertFalse(run(100))
        events = run(105)
        self.assertEqual({e["pid"] for e in events}, {3, 4})
        self.assertTrue(all(e["proof"][rule["id"]]["metric"] == "rss" for e in events))
        self.assertEqual(
            events[0]["proof"][rule["id"]]["trend"], [[100, 20.0], [105, 20.0]]
        )

    def test_no_auto_on_ambiguous_or_unknown(self):
        r = d.rule()
        r["conditions"] = [["util", "<", 5]]
        self.assertIsNone(
            d.matches(r, dict(d.aggregate(rows(100), "job")[0], util=None))
        )
        self.assertIsNone(d.safe_target(dict(rows(100)[0], member=d.AMBIGUOUS), []))


class History(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.p = Path(self.dir.name) / "file.db"
        self.params = {"from": 90, "to": 300, "now": 300}

    def insert(self, t, rows, ok=True):
        store.ingest(self.p, rows, t, ok, d.DEFAULTS)

    def test_interrupted_audit_schema_cannot_leave_partial_setup(self):
        import sqlite3

        with store.database(self.p.with_suffix(".ready")) as db:
            self.assertFalse(db.in_transaction)
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 1)
        db = sqlite3.connect(self.p)
        self.addCleanup(db.close)
        db.execute("CREATE TABLE events(id TEXT)")
        with self.assertRaises(sqlite3.OperationalError):
            with store.database(self.p):
                self.fail("The existing table is missing its status column")
        tables = db.execute("SELECT name FROM sqlite_master WHERE type='table'")
        self.assertEqual([row[0] for row in tables], ["events"])
        self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 0)

    def test_history_export(self):
        r = rows(100)
        self.insert(100, r)
        self.insert(105, rows(105, r))
        a = store.read(self.p, self.params)[0]
        self.assertEqual(len(a), 2)
        self.assertEqual(a[0]["cpu_mean"], 5)
        self.assertFalse(store.read(self.p, dict(self.params, started=True))[0])
        self.insert(110, [], False)
        self.assertEqual(store.read(self.p, self.params)[0][0]["state"], "unknown")
        self.insert(115, [])
        self.assertEqual(store.read(self.p, self.params)[0][0]["state"], "missing")
        self.insert(120, [])
        self.assertEqual(store.read(self.p, self.params)[0][0]["ended"], 115)
        for ext in (".json", ".csv", ".xlsx"):
            path = self.p.with_suffix(ext)
            self.assertEqual(store.export(self.p, self.params, path, True), 2)
            self.assertGreater(path.stat().st_size, 200)
            if ext == ".json":
                data = json.loads(path.read_text(encoding="utf-8"))
                self.assertEqual(len(data["rows"][0]["samples_detail"]), 2)
                self.assertEqual(len(data["gaps"]), 1)
        self.assertEqual(store.clean(self.p, "history", 300, False), 4)
        self.assertEqual(store.clean(self.p, "history", 300, True), 4)
        self.assertFalse(store.read(self.p, self.params)[0])

    def test_compaction(self):
        self.insert(100, rows(100))
        self.insert(105, rows(105, rows(100)))
        store.ingest(self.p, [], 86480, False, d.DEFAULTS)
        store.ingest(self.p, [], 87900, False, d.DEFAULTS)
        found = store.read(self.p, dict(self.params, **{"from": 0}))[0]
        self.assertEqual(found[0]["samples"], 2)
        self.assertEqual(found[0]["rss_peak"], 20480)

    def test_simultaneous_peaks_rollup_and_export(self):
        params = dict(self.params, kind="job")
        for k, t in enumerate((100, 105, 110, 115, 130)):
            batch = rows(t, rows(t - 5))
            batch[0]["rss"], batch[1]["rss"] = (
                (1600, 800) if k % 2 == 0 else (400, 1400)
            )
            batch[0]["cpu_rate"] = 70 if k == 1 else 50
            batch[0]["gpu"] = {str(k): 512}
            batch[1]["gpu"] = {"2": 768}
            self.insert(t, batch)
        for folded in (False, True):
            if folded:
                store.ingest(self.p, [], 87000, False, d.DEFAULTS)
            obs = store.read(self.p, params)[0]
            self.assertEqual(len(obs), 1)
            rec = obs[0]
            self.assertEqual(rec["samples"], 5)
            self.assertEqual(rec["cpu_peak"], 75)
            self.assertEqual(rec["rss_peak"], 2400)
            self.assertEqual(rec["rss_mean"], 2160)
            self.assertEqual(rec["cpu_mean"], 59)
            self.assertEqual(rec["card_count"], 2)
            self.assertEqual(json.loads(rec["cards"])["2"], 1280)
            data = store.points(self.p, rec["id"], 90, 300, kind="job")
            self.assertEqual(len(data), 2 if folded else 5)
            out = self.p.with_suffix(".json")
            self.assertEqual(store.export(self.p, params, out, True), 1)
            self.assertEqual(
                len(json.loads(out.read_text("utf8"))["rows"][0]["samples_detail"]),
                len(data),
            )

    def test_singleton_to_multi_and_ownership_segments(self):
        for t in (100, 105, 110):
            batch = rows(t, rows(t - 5))
            self.insert(t, batch if t == 105 else batch[:1])
        past = store.read(self.p, dict(self.params, kind="job"))[0]
        self.assertEqual(len(past), 1)
        self.assertEqual(past[0]["rss_peak"], 40960)
        self.assertEqual(past[0]["samples"], 3)
        self.insert(115, rows(115, registry=[d.add_member([], "/srv/lin", "林")]))
        self.insert(120, rows(120, registry=[d.add_member([], "/srv/lin", "林")]))
        self.assertEqual(len(store.read(self.p, dict(self.params, member="林"))[0]), 2)
        old = store.read(self.p, dict(self.params, kind="job", member=d.UNASSIGNED))[0][
            0
        ]
        self.assertEqual(old["state"], "remapped")
        self.assertEqual(old["samples"], 3)
        self.assertIsNone(old["ended"])

    def test_trial_only_counts_contiguous_hits(self):
        r = dict(d.rule(hold=10), enabled=True)
        for t in (100, 105, 110):
            self.insert(t, rows(t, rows(t - 5)))
        self.assertEqual(store.simulate(self.p, r, now=115), 1)
        self.assertEqual(store.events(self.p), [])
        self.assertEqual(store.events(self.p, True), [])

    def test_incident_search_is_global_and_notification_survives_paging(self):
        with store.database(self.p) as db:
            for i in range(207):
                e = {
                    "id": str(i),
                    "title": f"CPU {i}",
                    "task": f"train_{i}.py",
                    "pid": i,
                }
                db.execute(
                    "INSERT INTO events(id,t,status,data,tokens) VALUES(?,?,?,?,?)",
                    (
                        e["id"],
                        i,
                        "待复核" if i == 1 else "已恢复",
                        store.encode(e),
                        store.keywords(e),
                    ),
                )
        result, page, counts = store.investigate(self.p, ident="0")
        self.assertEqual(page, 200)
        self.assertEqual(counts, (207, 1, 206))
        self.assertIn("0", [r["id"] for r in result])
        self.assertEqual(store.investigate(self.p)[0][0]["id"], "1")
        self.assertEqual(
            store.investigate(self.p, scope=1, query="TRAIN_1.py")[0][0]["id"], "1"
        )
        self.assertEqual(store.investigate(self.p, scope=2, query="train_1.py")[0], [])

    def test_recovery_and_claim_are_serial_and_one_shot(self):
        entries = []
        for index, status in enumerate(
            ["等待退出", "核验中", "已暂缓", "已结束", "待复核"]
        ):
            rid = str(index)
            e = {"id": rid, "status": status}
            entries.append((rid, "observed", "", {"event": e}))
        store.record_many(self.p, entries, d.DEFAULTS)
        self.assertEqual(store.reconcile(self.p), 3)
        self.assertEqual(store.reconcile(self.p), 0)
        self.assertFalse(store.claim(self.p, "0", True, 17))
        self.assertFalse(store.claim(self.p, "3", False, 17))
        self.assertTrue(store.claim(self.p, "4", False, 17))
        self.assertFalse(store.claim(self.p, "4", False, 17))
        self.assertEqual(store.investigate(self.p)[2], (5, 4, 1))

    def test_event_only_store_obeys_quota(self):
        entries = []
        for i in range(350):
            e = {
                "id": str(i),
                "status": "已恢复" if i else "等待退出",
                "proof": "a" * 32768,
            }
            entries.append((str(i), "incident", "", {"event": e}))
        store.record_many(self.p, entries, dict(d.DEFAULTS, quota=8))
        self.assertLessEqual(self.p.stat().st_size, 8 * 2**20)
        with store.database(self.p, True) as db:
            self.assertEqual(
                db.execute(
                    "SELECT count(*) FROM events WHERE id IN ('0','349')"
                ).fetchone()[0],
                2,
            )
        self.assertTrue(store.claim(self.p, "0", True, 18))
        self.assertFalse(store.claim(self.p, "0", True, 18))

    def test_batch_rollback(self):
        with self.assertRaises(ValueError):
            store.record_many(
                self.p,
                [
                    ("a", "trigger", "", {"event": {"id": "a", "status": "待复核"}}),
                    (
                        "b",
                        "bad",
                        "",
                        {"event": {"id": "b", "status": "待复核", "v": float("inf")}},
                    ),
                ],
                d.DEFAULTS,
            )
        self.assertEqual(store.investigate(self.p)[2], (0, 0, 0))
