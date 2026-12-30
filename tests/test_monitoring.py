import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from fleet import Board, Server, load_profiles, save_profiles
from monitor import CPU, group_processes
from telemetry import Host, Radar


class Monitoring(unittest.TestCase):
    def test_watch_and_paths_saved(self):
        with TemporaryDirectory() as d:
            path = Path(d) / "servers.json"
            item = Server(
                "node",
                "gpu.lab",
                "user",
                boards=[Board("exp", 0, 0, logdir="~/runs/exp01")],
                watches=[["name", "train.py"], ["cwd", "~/model"]],
            )
            save_profiles(path, [item])
            self.assertEqual(load_profiles(path), [item])

    def test_reuse_sampler_and_reopen_after_eof(self):
        from unittest.mock import Mock

        from monitor import PROCESS_SCRIPT, Sampler
        from telemetry import sample_code

        code = sample_code(PROCESS_SCRIPT)
        compile(code, "remote sample", "exec")
        transport = Mock()
        first, second = Mock(), Mock()
        first.recv.side_effect = [
            b"welcome\nRA_RES",
            b"ULT [42]\n",
            b"RA_RESULT []\n",
            b"",
        ]
        second.recv.return_value = b"RA_RESULT [43]\n"
        transport.open_session.side_effect = [first, second]
        sampler = Sampler(transport, code)
        self.assertEqual(sampler.read([]), [42])
        self.assertEqual(sampler.read([("name", "train.py")]), [])
        first.exec_command.assert_called_once()
        first.sendall.assert_called_with(b'[["name","train.py"]]\n')
        with self.assertRaises(ValueError):
            sampler.read([])
        first.close.assert_called_once()
        self.assertEqual(sampler.read([]), [43])
        sampler.close()
        second.close.assert_called_once()

    def test_sampler_close_race_keeps_read_error_and_allows_retry(self):
        from unittest.mock import Mock

        from monitor import Sampler

        transport = Mock()
        first, second = Mock(), Mock()
        transport.open_session.side_effect = [first, second]
        first.recv.side_effect = TimeoutError("sample deadline")
        first.close.side_effect = EOFError()
        second.recv.return_value = b"RA_RESULT [42]\n"
        second.close.side_effect = ConnectionResetError()
        sampler = Sampler(transport, "")
        with self.assertRaisesRegex(TimeoutError, "sample deadline"):
            sampler.read([])
        self.assertIsNone(sampler.channel)
        self.assertEqual(sampler.read([]), [42])
        sampler.close()
        sampler.close()
        first.close.assert_called_once()
        second.close.assert_called_once()

    def test_cancel_during_sample_never_publishes_late_readings(self):
        from unittest.mock import Mock, patch

        from fleet import Connection

        for reason in (None, EOFError):
            emit, sampler = Mock(), Mock()
            conn = Connection(Server("test", "test.invalid", "qa"), None, emit, None)

            def cancel(_):
                conn.cancel()
                if reason:
                    raise reason()
                return []

            sampler.read.side_effect = cancel
            with patch("fleet.gpu_query", return_value=[]):
                conn.sample_loop(sampler)
            self.assertEqual([c.args[0] for c in emit.call_args_list], ["gpu"])

    def test_network_history_cap_and_missing_data(self):
        h = Host()
        for t in range(5000):
            h.update([[t, 20 * t, 40 * t], [], [], [], [], True], [], t)
        self.assertLessEqual(len(h.network), 3611)
        self.assertEqual(h.network[-1], (4999, 20, 40))
        h.update([None, [], [], [], [], True], [], 5000)
        h.update([[5001, 10, 20], [], [], [], [], True], [], 5001)
        self.assertEqual(h.network[-1], (5001, None, None))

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
        cpu = CPU()
        rows = [[i % 4, i, "python", 800, 200, i] for i in range(128)]
        proc = group_processes(rows)
        self.assertEqual(len(proc), 128)
        self.assertFalse(hasattr(proc[0], "samples"))
        for i in range(15000):
            cpu.add(i, [100 * i, 15 * i, 4, 2, 16])
        self.assertLessEqual(len(cpu.samples), 3611)
