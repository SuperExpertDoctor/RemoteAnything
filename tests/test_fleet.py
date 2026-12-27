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

    def test_launch_output_keeps_root_cause_and_bounds_diagnostics(self):
        task = Task(None, self.s1.config(self.s1.boards[0]), lambda *_: None)
        with patch("fleet.read_available") as output:
            output.return_value = (b"x" * 900 + b"\n") * 400 + b"EnvironmentName"
            task.output(None)
            output.return_value = b"NotFound: missing env\n\nSee conda info --envs."
            task.output(None, final=True)
        messages = task.detail.splitlines()
        self.assertEqual(len(messages), 8)
        self.assertLessEqual(max(map(len, messages)), 350)
        self.assertEqual(messages[-2], "EnvironmentNameNotFound: missing env")
        self.assertEqual(messages[-1], "See conda info --envs.")

    def test_first_probe_timeout_reports_retry_then_recovers(self):
        from unittest.mock import MagicMock, Mock, call

        from fleet import Connection

        emit = Mock()
        link = Connection(self.s1, None, emit, None)
        transport = Mock()
        transport.open_session.side_effect = [TimeoutError(), MagicMock()]
        with (
            patch("fleet.connect", return_value=transport),
            patch("fleet.background"),
            patch.object(link.stop, "wait", side_effect=[False, False, True]),
            patch("fleet.time") as clock,
        ):
            clock.monotonic.side_effect = [0, 12, 12, 18, 21, 21, 21.125, 21.125, 22]
            link.run("")
        self.assertEqual(
            emit.call_args_list,
            [
                call("connected", None),
                call("latency", None),
                call("latency", 125.0),
                call("offline", None),
            ],
        )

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

    def test_stale_tmux_metadata_is_never_used_to_forward(self):
        from unittest.mock import Mock

        old = {"pid": 23, "birth": "75", "port": 6006}
        live = {"pid": 43, "birth": "99", "port": 6008}
        for result in ({}, {"/run": live}):
            with (
                self.subTest(result=result),
                patch("fleet.bind") as bind,
                patch("fleet.inspect_jobs", return_value=result) as probe,
                patch("fleet.background"),
            ):
                cfg = Server("demo", "test", "demo").config(
                    Board("run", 0, 0, logdir="/run", runtime="tmux")
                )
                t = bind.return_value
                t.server_address = ("127.0.0.1", 16006)
                t.denied.is_set.return_value = False
                t.ready.return_value = True

                transport = Mock()
                task = Task(transport, cfg, Mock(), "owner", old)

                def emit(kind, value, stop=task.stop):
                    if kind == "ready":
                        stop.set()

                task.emit.side_effect = emit
                with patch.object(task, "launch", side_effect=task.stop.set) as launch:
                    task.run()
                    probe.assert_called_once_with(transport, ["/run"], "owner")
                    self.assertIsNone(task.recovery)
                    if result:
                        launch.assert_not_called()
                        self.assertEqual(task.managed, live)
                        self.assertEqual(task.cfg.remote, 6008)
                    else:
                        launch.assert_called_once()
                        self.assertIsNone(task.managed)

    def test_ready_only_checks_tunnel_health(self):
        signals = []

        def emit(kind, value):
            signals.append((kind, value))
            task.stop.set()

        from unittest.mock import Mock

        task = Task(
            Mock(),
            Server("demo", "test", "demo").config(
                Board("test", 16006, 6006, mode="forward")
            ),
            emit,
        )
        with patch("fleet.Tunnel") as tunnel, patch("fleet.background") as spawn:
            t = tunnel.return_value
            t.server_address = ("127.0.0.1", 16006)
            t.denied.is_set.return_value = False
            t.ready.return_value = True
            task.run()
            self.assertEqual(signals, [("ready", task.cfg.url)])
            spawn.assert_called_once_with(t.serve_forever, 0.1)
            t.shutdown.assert_called_once()


if __name__ == "__main__":
    unittest.main()
