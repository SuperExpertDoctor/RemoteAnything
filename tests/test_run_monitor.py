"""Checks use temporary files and synthetic measurements. Never use a real login."""

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from lab import archive, index
from lab.runstate import MAX_LOG, Run, TextTail
from lab.sampling import archived, restore, store
from mobile.shared import artifacts


def identity(pid=11, start=500):
    return dict(
        pid=pid, start=start, uid=1000, boot="server-a", name="train", cwd="/work"
    )


def sample(memory=43, stamp=10, missing=False):
    rows = [
        dict(
            identity(pid),
            ticks=stamp * 25,
            rss=1024,
            state="alive",
            gpu={str(pid - 7): [memory * 1024, 48 * 1024]},
        )
        for pid in (11, 12)
    ]
    if missing:
        rows[1] = {"pid": 12, "state": "unknown"}
    return dict(rows=rows, hz=100, monotonic=stamp)


class MonitorRules(unittest.TestCase):
    def setUp(self):
        self.s = Run("live:" + "a" * 64, "run")
        self.s.configure(
            dict(items=[identity(), identity(12), identity()], duration=10, stall=20)
        )

    def test_confirmation_per_device_aggregate_and_gap(self):
        r = self.s
        r.resource(sample(45), 10)
        self.assertEqual(r.history[-1]["vram"], 90)
        self.assertIsNone(r.history[-1]["cpu"])
        r.resource(sample(45, 15), 15)
        self.assertEqual(r.history[-1]["cpu"], 50)
        r.resource(sample(45, 20, True), 20)
        self.assertIsNone(r.history[-1]["vram"])
        for n in (25, 30):
            r.resource(sample(45, n), n)
        self.assertFalse(r.events)
        r.resource(sample(45, 35), 35)
        self.assertEqual(len(r.events), 2)
        e = r.events[0]
        self.assertEqual(e["pids"], [12])
        self.assertEqual(e["scope"], "5")
        self.assertEqual(e["value"], 93.75)
        e["reviewed"] = 37
        r.resource(sample(46, 40), 40)
        self.assertTrue(e["peak"] > e["value"])
        self.assertFalse(e["recovered"])
        r.resource(sample(40, 45), 45)
        self.assertEqual(e["recovered"], 45)
        self.assertEqual(len(r.events), 2)

    def test_unknown_is_not_exit_and_identity_required(self):
        r = self.s
        self.assertEqual(len(r.cfg["items"]), 2)
        for n in (10, 15):
            r.resource(sample(0, n, True), n)
        self.assertFalse(r.events)
        for n in (20, 25):
            data = sample(0, n, True)
            data["rows"][1]["state"] = "replaced"
            r.resource(data, n)
        self.assertEqual([e["kind"] for e in r.events], ["exit"])

    def test_boot_and_reused_pid_do_not_attach(self):
        for changed in (dict(boot="new"), dict(start=300)):
            with (
                patch.object(os, "sysconf", return_value=100, create=True),
                patch.object(artifacts, "_run_boot", return_value="server-a"),
                patch.object(
                    artifacts, "_run_pid", return_value={**identity(), **changed}
                ),
                patch.object(artifacts, "_cuda_rows", return_value={}),
            ):
                self.assertEqual(
                    artifacts._samples([identity()])["rows"][0]["state"], "replaced"
                )

    def test_parameter_snapshot_and_no_replayed_alert(self):
        r = self.s
        r.parameters({"seed": 42, "token": "private", "password": "pw"}, 10, "hparams")
        r.parameters({"seed": 43}, 15, "hparams")
        self.assertEqual(r.params, {"seed": 43})
        self.assertEqual(r.events[0]["changes"], {"seed": [42, 43]})
        self.assertFalse(r.alerts)
        a = {"loss": [(1, 10, float("nan"))]}
        r.metrics(a, 10, a)
        self.assertFalse(r.alerts)
        r.metrics(a, 15, {"loss": [(2, 11, float("inf")), (3, 13, 1)]})
        self.assertEqual(r.alerts[0]["kind"], "invalid")
        r.parameters({"seed": 45}, 20, "config")
        self.assertEqual(r.alerts[0]["params"]["values"], {"seed": 43})
        r.pause()
        r.resource(sample(0, 500), 500)
        r.metrics(a, 500)
        self.assertNotIn("silent:", r.unresolved)
        r.resource(sample(0, 525), 525)
        r.metrics(a, 525)
        self.assertIn("silent:", r.unresolved)
        r.metrics({"loss": [(2, 530, 0)]}, 530)
        self.assertFalse(r.unresolved)
        r.evaluating = True
        r.metrics(a, 570)
        self.assertFalse(r.unresolved)

    def test_text_opt_in_archive_round_trip_without_scalar(self):
        r = self.s
        r.log.append(dict(text="train line\n", cursor={"pos": 11}), 10)
        r.parameters({"seed": 44}, 10, "demo")
        r.resource(sample(), 10)
        with tempfile.TemporaryDirectory() as d:
            root = Path(d).resolve()
            store(root, r.key, r.name, r.export(), 2)
            old = restore(root, r.key, r.name)
            self.assertFalse(old.log.lines)
            self.assertNotIn("train line", json.dumps(old.export(True)))
            info = dict(
                key="a" * 64, name="Alpha", origin="Server", path="/remote", items=[]
            )
            key, meta = archive.save(
                root, **info, observations={r.name: r.export(True)}
            )
            self.assertEqual(meta["runs"], 1)
            group = index.read(archive.version(root, key), key, observations=True)
            run = archived(group, r.name)
            self.assertTrue(run.offline)
            self.assertEqual(run.log.lines[-1][2], "train line\n")
            self.assertEqual(run.params["seed"], 44)
            self.assertEqual(run.history[-1]["rss"], 2)
            self.assertNotIn(
                "observations", index.read(archive.version(root, key), key).metadata
            )
            archive.delete_version(root, key)

    def test_tail_capacity_and_join(self):
        t = TextTail()
        for i, part in enumerate(["log\n  half", " line\n", "\tentry\n"]):
            t.append(dict(text=part, cursor={}), i)
        self.assertEqual(t.lines[1][2], "  half line\n")
        t.append(dict(text="x" * 5000 + "\n", cursor={}), 4)
        for i in range(14):
            t.append(dict(text=("z" * 600 + "\n") * 500, cursor={}), 5 + i)
        self.assertLessEqual(len(t.lines), 2000)
        self.assertLessEqual(t.size, MAX_LOG)
        self.assertTrue(t.clipped)


@unittest.skipUnless(
    os.name == "posix" and Path("/proc/self/stat").exists(), "Linux read-only helper"
)
class RemoteFiles(unittest.TestCase):
    def test_tail_rotation_replacement_split_multibyte_binary_and_symlink(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "训练.log"
            char = "好".encode()
            p.write_bytes(b"first\n" + char[:2])
            a = artifacts.run_text(p)
            self.assertEqual(a["text"], "first\n")
            with p.open("ab") as f:
                f.write(char[2:] + b"\n")
            b = artifacts.run_text(p, a["cursor"])
            self.assertEqual(b["text"], "好\n")
            self.assertEqual(artifacts.run_text(p, b["cursor"])["text"], "")
            p.write_text("replaced, same inode")
            c = artifacts.run_text(p, b["cursor"])
            self.assertTrue(c["rotated"])
            p.rename(p.with_suffix(".1"))
            p.write_text("second")
            self.assertTrue(artifacts.run_text(p, c["cursor"])["rotated"])
            q = Path(d) / "link"
            q.symlink_to(p)
            self.assertRaises((OSError, ValueError), artifacts.run_text, q)
            p.write_bytes(b"a\0b")
            self.assertRaises(ValueError, artifacts.run_text, p)
            p.write_text('{"seed":42,"token":"demo"}')
            self.assertEqual(artifacts.run_text(p, config=False)["text"], p.read_text())
            p = p.rename(p.with_suffix(".json"))
            self.assertEqual(artifacts.run_text(p, config=True)["fields"], {"seed": 42})
            self.assertTrue(artifacts.browse_run(d)["rows"])


@unittest.skipUnless(
    os.name == "posix" and Path("/proc/self/stat").exists(), "Linux SSH helper"
)
class SamplingTransport(unittest.TestCase):
    def test_local_ssh_writer_cursors_and_missing_process(self):
        # In-memory SSH channels: no network listener, credentials or server account.
        import shlex
        import socket
        import subprocess
        import sys
        import threading

        import paramiko

        from lab.sampling import helper, request

        threads = []
        failures = []

        def stream(channel, args):
            try:
                with subprocess.Popen(
                    args,
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                ) as worker:
                    channel.sendall(worker.stdout.readline())
                    data = bytearray()
                    while b"\n" not in data:
                        part = channel.recv(1024)
                        if not part:
                            break
                        data.extend(part)
                    stdout, _ = worker.communicate(bytes(data), timeout=12)
                    channel.sendall(stdout)
                    channel.send_exit_status(worker.returncode)
            except (
                OSError,
                EOFError,
                subprocess.SubprocessError,
                paramiko.SSHException,
            ) as error:
                failures.append(error)
            finally:
                channel.close()

        class Endpoint(paramiko.ServerInterface):
            def check_auth_none(self, username):
                return paramiko.AUTH_SUCCESSFUL

            def check_channel_request(self, kind, chanid):
                return (
                    paramiko.OPEN_SUCCEEDED
                    if kind == "session"
                    else paramiko.OPEN_FAILED_ADMINISTRATIVELY_PROHIBITED
                )

            def check_channel_exec_request(self, channel, command):
                args = shlex.split(command.decode())
                if (
                    args[:5] != ["python3", "-I", "-B", "-u", "-c"]
                    or len(args) != 6
                    or not args[-1].startswith(helper())
                ):
                    return False
                thread = threading.Thread(
                    target=stream, args=(channel, args), daemon=True
                )
                threads.append(thread)
                thread.start()
                return True

        left, right = socket.socketpair()
        with (
            tempfile.TemporaryDirectory() as d,
            paramiko.Transport(left) as server,
            paramiko.Transport(right) as client,
        ):
            server.add_server_key(paramiko.RSAKey.generate(bits=2048))
            server.start_server(event=threading.Event(), server=Endpoint())
            client.start_client(timeout=6)
            client.auth_none("fixture")
            run_dir = Path(d) / "seed_42"
            run_dir.mkdir()
            target = run_dir / "events.out.tfevents.fixture"
            config = run_dir / "params.json"
            log = run_dir / "train-test.log"
            config.write_text('{"seed": 42,"batch": 64,"token":"ignore"}')
            log.write_text("first\n", encoding="utf-8")
            with subprocess.Popen(
                [
                    sys.executable,
                    "-u",
                    "-c",
                    "import sys;f=open(sys.argv[1],'ab');print('ready');sys.stdin.read()",
                    str(target),
                ],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
            ) as writer:
                try:
                    self.assertEqual(writer.stdout.readline(), b"ready\n")
                    listed = request(client, dict(action="browse", path=str(run_dir)))
                    self.assertIn(log.name, [r[0] for r in listed["rows"]])
                    result = request(
                        client, dict(action="processes", path=d, run="seed_42")
                    )
                    rows = [p for p in result["rows"] if p["writer"]]
                    self.assertEqual([p["pid"] for p in rows], [writer.pid])
                    data = dict(
                        action="observe", log=str(log), items=rows, config=str(config)
                    )
                    r = request(client, data)
                    self.assertEqual(r["sample"]["rows"][0]["state"], "alive")
                    self.assertEqual(r["config"]["fields"], {"seed": 42, "batch": 64})
                    self.assertEqual(r["log"]["text"], "first\n")
                    data["cursor"] = r["log"]["cursor"]
                    with log.open("a", encoding="utf-8") as f:
                        f.write("  运行中\n")
                finally:
                    writer.stdin.close()
                    writer.wait(timeout=6)
            r = request(client, data)
            self.assertEqual(r["sample"]["rows"][0]["state"], "gone")
            self.assertEqual(r["log"]["text"], "  运行中\n")
        for t in threads:
            t.join(2)
        self.assertFalse(failures)


class Lifecycle(unittest.TestCase):
    def test_same_path_new_batch_summary_does_not_mix_evidence(self):
        s = Run("a", "seed")
        for j in range(12):
            s.configure(dict(items=[identity(), identity(12)], duration=0))
            s.resource(sample(46, 5 + j), 5 + j)
            s.log.append(dict(cursor={}, text="sensitive"), 5 + j)
            s = s.successor()
        self.assertFalse(s.history or s.events or s.log.lines)
        self.assertEqual(len(s.prior), 8)
        self.assertEqual(len(s.prior[0]["events"]), 2)
        self.assertNotIn("sensitive", json.dumps(s.export(True)))
        self.assertEqual(Run.load("a", s.export()).prior, s.prior)
        with self.assertRaises(ValueError):
            Run.load("a", dict(s.export(), history=[{"stamp": "invalid"}]))

    def test_unassociated_historical_metrics_do_not_raise_idle(self):
        s = Run("a", "seed")
        s.configure(dict(stall=20))
        for n in (100, 120, 140):
            s.metrics({"loss": [(4, 80, 0.2)]}, n)
        self.assertFalse(s.events)
        s.configure(dict(items=[identity(), identity(12)], duration=0))
        s.resource(sample(46, 145), 145)
        self.assertTrue(s.unresolved)
        s.configure({**s.cfg, "vram": 0})
        self.assertFalse(s.unresolved)
        self.assertTrue(s.events[0]["superseded"])
        self.assertFalse(s.events[0]["recovered"])
        self.assertFalse(Run.load("a", s.export()).unresolved)
