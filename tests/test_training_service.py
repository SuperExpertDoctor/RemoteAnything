"""Drive worker completion deterministically through the real GUI result queue."""

import gzip
import json
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from notifications import Event
from training import cache
from training.reader import Reader, RemoteUnavailable
from training.service import Service, Source


class Node:
    def __init__(self):
        self.active = True
        self.server = SimpleNamespace(host="example", ssh=22, user="user")
        self.conn = SimpleNamespace(transport=Mock())
        self.generation = 1
        self.jobs = []

    def add(self, path):
        job = SimpleNamespace(
            board=SimpleNamespace(mode="launch", logdir=path, name=path)
        )
        self.jobs.append(job)
        return job


def run_inline(fn, *args):
    fn(*args)


def read(reader, transport):
    step = reader.state.get("position", 0) + 1
    reader.state = {"position": step}
    reader.stats = {"corrupt": 1}
    reader.files = 3
    reader.backend = "remote"
    return {".": {"loss": [(step, 100.0, 0.25)]}}


class ServiceTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.node = Node()
        self.job = self.node.add("~/logs")
        self.settings = {"train/disk": False}
        self.w = Mock(nodes=[self.node], page=1)
        self.w.preferences.fileName.return_value = str(self.root / "settings.ini")
        self.w.preferences.value.side_effect = lambda k, d, **kw: self.settings.get(
            k, d
        )
        self.w.screens.currentWidget.return_value = self.w.root
        self.w.isMinimized.return_value = False
        self.s = Service(self.w)
        self.s.refresh_charts = Mock()
        self.s.viewing = True
        self.src = self.s.current = self.s.get(self.node, self.job)
        self.addCleanup(self.s.clear)
        for context in (
            patch("training.service.background", run_inline),
            patch.object(Reader, "read", read),
        ):
            context.start()
            self.addCleanup(context.stop)

    def test_global_budget_preserves_selected_source_and_recent_samples(self):
        points = {(".", "loss"): [(i, 100.0, 1.0) for i in range(10)]}
        self.src.points = points
        others = [self.s.get(self.node, self.node.add(name)) for name in ("x", "y")]
        for src in others:
            src.points = points
        self.s._balance(budget=18)
        self.assertIs(self.src.points, points)
        for src in others:
            self.assertEqual(src.points[(".", "loss")], points[(".", "loss")][-4:])
        self.assertEqual(len(points[(".", "loss")]), 10)

    def test_small_background_source_leaves_full_budget_for_comparison(self):
        key = (".", "loss")
        self.src.points = {key: [(i, 100.0, 1.0) for i in range(18)]}
        other = self.s.get(self.node, self.node.add("background"))
        other.points = {key: [(0, 100.0, 1.0)]}
        self.s._balance(budget=18)
        self.assertEqual(len(self.src.points[key]), 17)
        self.assertEqual(len(other.points[key]), 1)

    def test_released_session_rejects_queued_sample_and_drops_offline_restore(self):
        self.s.tick()
        self.node.active = False
        self.s.release(self.node)
        self.s.status_update()
        self.assertTrue(self.src.cancel.is_set())
        self.assertFalse(self.src.points or self.s.pool)
        self.s.current = self.s.get(self.node, self.job)
        self.s.viewing = False
        self.s._sync_jobs()
        self.assertFalse(self.s.pool)

    def test_generation_changes_after_read_before_commit(self):
        self.s.tick()
        self.assertTrue(self.src.busy)
        self.assertIsNone(self.src.reader)
        self.node.generation += 1
        self.settings["train/disk"] = True
        self.s.status_update()
        self.assertFalse(self.src.busy)
        self.assertFalse(self.src.path.exists())
        self.settings["train/disk"] = False
        self.s.tick()
        self.s.status_update()
        self.assertEqual(self.src.points[(".", "loss")], [(1, 100.0, 0.25)])
        self.assertEqual(self.src.files, 3)
        self.assertEqual(self.src.backend, "remote")
        self.assertIn("1", self.src.status)

    def test_only_one_completion_when_generation_changes_during_read(self):
        def switch(reader, transport):
            self.node.generation += 1
            return read(reader, transport)

        with patch.object(Reader, "read", switch):
            self.s.tick()
        self.assertEqual(self.s.results.qsize(), 1)
        self.s.status_update()
        self.assertFalse(self.src.busy)
        self.assertFalse(self.src.points)

    def test_offline_restore_does_not_poll_ssh_or_alert_then_resumes(self):
        self.settings["train/disk"] = True
        self.node.active = False
        previous = {(".", "loss"): [(1, 100.0, 0.25)]}
        cache.save(
            self.src.path, previous, {"position": 1}, 5, 102400, threading.Event()
        )
        self.src.config["rules"] = [
            {"run": ".", "tag": "loss", "target": True, "value": 0.1}
        ]
        with patch("training.service.notify") as notify:
            self.s.tick()
            self.s.tick()
            self.assertEqual(self.src.timestamp, 5)
            self.assertEqual(self.src.points, previous)
            self.assertFalse(self.src.busy)
            self.assertFalse(self.src.bootstrapped)
            self.node.active = True
            self.node.generation += 1
            self.s.tick()
            self.s.status_update()
            notify.assert_not_called()
        points, state, _ = cache.load(self.src.path)
        self.assertEqual(len(points[(".", "loss")]), 2)
        self.assertEqual(state, {"position": 2})

    def test_only_displayed_compared_and_monitored_sources_are_polled(self):
        unused = self.s.get(self.node, self.node.add("other"))
        comparing = self.s.get(self.node, self.node.add("compared"))
        watched = self.s.get(self.node, self.node.add("alert"))
        self.s.comparing.add(comparing)
        watched.config["rules"] = [{"tag": "loss", "run": "."}]
        self.s.tick()
        self.assertFalse(unused.busy)
        self.assertTrue(self.src.busy and comparing.busy and watched.busy)
        self.s.status_update()
        self.s.viewing = False
        for src in self.s.pool.values():
            src.next = 0
        self.s.tick()
        self.assertFalse(self.src.busy or comparing.busy or unused.busy)
        self.assertTrue(watched.busy)

    def test_remove_node_before_commit_clears_every_reference(self):
        self.s.selected = {None: self.job, self.node: self.job}
        self.s.comparing.add(self.src)
        self.s.limits(self.node, Event.DISK, ["/"])
        self.s.tick()
        self.w.nodes.clear()
        self.s.tick()
        self.assertTrue(self.src.cancel.is_set())
        self.assertFalse(self.src.points)
        self.assertFalse(
            self.s.pool or self.s.selected or self.s.comparing or self.s.resource
        )
        self.assertIsNone(self.s.current)

    def test_unavailable_prompt_and_slow_mode(self):
        with patch.object(Reader, "read", side_effect=RemoteUnavailable("unavailable")):
            self.s.tick()
            self.s.tick()
        self.assertTrue(self.src.blocked)
        self.src.fallback = True
        self.settings["train/slow"] = True
        self.node.generation += 1
        self.s.tick()
        before = time.monotonic()
        self.s.status_update()
        self.assertFalse(self.src.blocked or self.src.fallback)
        self.assertGreaterEqual(self.src.next, before + 60)

    def test_tail_split_marker_no_duplicate_or_historical_alert(self):
        def execute(transport, code):
            data = subprocess.check_output(
                [sys.executable, "-I", "-c", code], timeout=5
            )
            return json.loads(data.split(b" ", 1)[1])

        path = self.root / "training's record.log"
        path.write_bytes(b"CUDA out of memory\n")
        state = None
        with patch("monitor.run_json", execute):
            for chunk, expected in [
                (b"", (False, False)),
                (b"CUDA out of ", (False, False)),
                (b"memory END", (True, True)),
                (b"", (False, False)),
            ]:
                with path.open("ab") as output:
                    output.write(chunk)
                got, state = Source.tail(None, (str(path), "END"), state)
                self.assertEqual(got, expected)

    def test_bad_cache_and_cancelled_write(self):
        self.src.path.parent.mkdir()
        for body in [
            b"invalid",
            gzip.compress(b'{"series":[],"cursor":{"files":{"x":{}}},"time":1}'),
        ]:
            self.src.path.write_bytes(body)
            self.assertEqual(cache.load(self.src.path), ({}, {}, 0))
        cancel = threading.Event()
        cancel.set()
        self.assertFalse(cache.save(self.src.path, {}, {}, 0, 1024, cancel))
        cache.trim(self.src.path.parent, 0)
        self.assertFalse(self.src.path.exists())


if __name__ == "__main__":
    unittest.main()
