import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from fleet import Board, Server, load_profiles, save_profiles
from monitor import CPU, update_processes
from telemetry import Host, Radar


class Monitoring(unittest.TestCase):
    def test_watch_and_paths_saved(self):
        with TemporaryDirectory() as d:
            path = Path(d) / "servers.json"
            item = Server(
                "node",
                "gpu.lab",
                "user",
                group="vision",
                boards=[Board("exp", 0, 0, logdir="~/runs/exp01")],
                watches=[["name", "train.py"], ["cwd", "~/model"]],
            )
            save_profiles(path, [item])
            self.assertEqual(load_profiles(path), [item])

    def test_rate_reset_and_disk(self):
        h = Host()

        def feed(t, rx, tx):
            h.update([[t, rx, tx], [["/", 2**30, 2**31]], [], [], [], True], [], t)

        feed(1, 1024, 1024)
        self.assertEqual(h.speed, (None, None))
        feed(3, 2048, 5120)
        self.assertEqual(h.speed, (512, 2048))
        self.assertIn("1.0 / 2.0", h.summary()[2])
        feed(4, 20, 20)
        self.assertEqual(h.speed, (None, None))

    def test_activity_exit_and_incomplete_sample(self):
        host = Host()
        rules = [["name", "train.py"]]

        def feed(t, match=True, exists=True, ok=True):
            matches = [[0, 11, 15, "python", "S", t * 0.5, 1200]] if match else []
            return host.update(
                [None, [], rules, [[11, 15]] if exists else [], matches, ok], rules, t
            )

        feed(1)
        feed(2)
        self.assertIn("近期活跃", host.detail(0))
        self.assertFalse(feed(3, False, False, False))
        self.assertFalse(feed(4, False, False))
        self.assertEqual(len(feed(5, False, False)), 1)
        self.assertFalse(feed(6, False, False))
        feed(7)
        self.assertFalse(feed(8, False))
        self.assertFalse(feed(9, False, False))
        self.assertFalse(feed(10, False, False))

    def test_radar_debounce_and_filter(self):
        with TemporaryDirectory() as d:
            radar = Radar(Path(d) / "radar.json")
            radar.configure(dict(radar.filters, model="a100", free=32, notify=True))
            server = type("Node", (), {})()
            device = SimpleNamespace(row=["0", "A100", "0", "256", "40960"])
            server.devices = {"0": device}
            self.assertFalse(radar.sample(server))
            self.assertTrue(radar.sample(server))
            self.assertFalse(radar.sample(server))
            device.row[2] = "85"
            self.assertFalse(radar.sample(server))
            device.row[2] = "1"
            self.assertFalse(radar.sample(server))
            self.assertTrue(radar.sample(server))
            device.row[3] = "N/A"
            self.assertFalse(radar.matches(device.row, True))
            self.assertEqual(Radar(radar.path).filters, radar.filters)

    def test_bounded_process_memory(self):
        proc = {}
        cpu = CPU()
        rows = [[i % 4, i, "python", 800, 200, i] for i in range(128)]
        for t in range(1050):
            proc = update_processes(proc, t, rows)
        self.assertLessEqual(sum(len(v.samples) for v in proc.values()), 100000)
        for i in range(15000):
            cpu.add(i, [100 * i, 15 * i, 4, 2, 16])
        self.assertLessEqual(len(cpu.samples), 3611)
