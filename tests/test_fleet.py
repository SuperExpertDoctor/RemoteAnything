import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from curves import cubics, segment, slopes
from fleet import (
    Board,
    Server,
    Task,
    available_port,
    fetch,
    load_profiles,
    ports,
    save_profiles,
)


class Curves(unittest.TestCase):
    def test_shape_and_bounds(self):
        points = [(0, 0), (0.1, 97), (3, 100), (4, 100), (4.1, 0), (8, 30), (25, 15)]
        for i, (a, b, end) in enumerate(cubics(points)):
            self.assertEqual(end, points[i + 1])
            start = points[i]
            for j in range(101):
                t = j / 100
                actual = (
                    (1 - t) ** 3 * start[1]
                    + 3 * (1 - t) ** 2 * t * a[1]
                    + 3 * (1 - t) * t * t * b[1]
                    + t**3 * end[1]
                )
                self.assertGreaterEqual(actual, min(start[1], end[1]) - 1e-8)
                self.assertLessEqual(actual, max(start[1], end[1]) + 1e-8)
        self.assertEqual(slopes([(1, 5), (2, 2)]), [-3, -3])
        self.assertEqual(slopes([(0, 5), (3, 8), (13, 18)]), [1, 1, 1])

    def test_gaps(self):
        data = [(0, 5), (1, None), (2, 4), (3, 8), (12, 5)]
        self.assertEqual(segment(data, 1, 5), [[(0, 5)], [(2, 4), (3, 8)], [(12, 5)]])
        self.assertEqual(list(cubics([(0, 9)])), [])


class Fleet(unittest.TestCase):
    def setUp(self):
        self.s1 = Server(
            "一",
            "server-a",
            "alice",
            boards=[Board("训练", 16006, 6006), Board("验证", 16007, 6007)],
        )
        self.s2 = Server("二", "server-b", "bob", boards=[Board("新组", 16008, 6006)])
        self.servers = [self.s1, self.s2]

    def test_port_scopes(self):
        local, remote = ports(self.servers, self.s2)
        self.assertEqual(available_port(16006, local), 16009)
        self.assertEqual(available_port(6006, remote), 6007)
        local, remote = ports(self.servers, self.s1, self.s1.boards[0])
        self.assertNotIn(16006, local)
        self.assertNotIn(6006, remote)

    def test_migration_and_roundtrip(self):
        with TemporaryDirectory() as d:
            old = Path(d) / "settings.json"
            new = Path(d) / "servers.json"
            old.write_text(
                json.dumps(
                    {
                        "user": "alice",
                        "host": "server-a",
                        "logdir": "~/train",
                        "password": "temp",
                        "secret": "temp",
                    }
                )
            )
            migrated = load_profiles(new, old)
            self.assertEqual(migrated[0].boards[0].logdir, "~/train")
            save_profiles(new, migrated)
            self.assertNotIn("temp", new.read_text(encoding="utf8"))
            save_profiles(new, self.servers)
            self.assertEqual(load_profiles(new, old), self.servers)

    @patch("fleet.http.client.HTTPConnection")
    def test_scalar_response(self, client):
        resp = client.return_value.getresponse.return_value
        resp.status = 200
        resp.read.return_value = b"[[1,0,0.25]]"
        self.assertEqual(fetch(16006, "/data"), [[1, 0, 0.25]])
        client.return_value.close.assert_called_once()

    @patch("fleet.fetch")
    def test_metric_selection(self, get):
        signals = []

        def emit(k, v):
            signals.append((k, v))
            task.stop.set()
            task.update.set()

        task = Task(None, self.s1.config(self.s1.boards[0]), emit)
        get.side_effect = [
            {"run a": {"loss/val": {}, "accuracy": {}}},
            [[1, 10, 0.123]],
        ]
        task.metrics()
        self.assertEqual(signals[0][1][1], ("run a", "loss/val"))
        self.assertEqual(signals[0][1][2], [(10, 0.123)])
        self.assertIn("tag=loss%2Fval", get.call_args.args[1])


if __name__ == "__main__":
    unittest.main()
