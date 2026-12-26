"""Boundaries, formats and off-screen interactions. No SSH accounts or external files."""

import io
import json
import os
import queue
import shlex
import struct
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import QPointF, QSettings
from PySide6.QtGui import QColor, QImage
from PySide6.QtWidgets import QApplication, QWidget

from fleet import Board, Server
from i18n import language, select_language
from research import open_tools
from research.client import (
    SOURCE,
    environment_yaml,
    history,
    package_diff,
    query,
    resume,
    versions,
)
from research.images import Comparison, decode, projection
from research.reader import (
    Problem,
    array_info,
    checkpoints,
    conda,
    inspect_stream,
    weights,
)
from research.schedule import candidate, execute, job_spec


def npy(dtype, content):
    header = repr({"descr": dtype, "shape": (2, 2), "fortran_order": False}).encode()
    return b"\x93NUMPY\x01\x00" + struct.pack("<H", len(header)) + header + content


class LocalChannel:
    """Exercise the very same script and argv that SSH would receive."""

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return None

    def set_combine_stderr(self, enabled):
        pass

    def settimeout(self, value):
        pass

    def exec_command(self, command):
        argv = shlex.split(command)
        if argv[:4] != ["python3", "-I", "-c", SOURCE] or len(argv) != 5:
            raise AssertionError("unexpected remote command")
        self.data = subprocess.run(
            [sys.executable, *argv[1:]], capture_output=True, timeout=10, check=True
        ).stdout

    def recv_ready(self):
        return bool(self.data)

    def recv(self, amount):
        data, self.data = self.data[:amount], self.data[amount:]
        return data

    def exit_status_ready(self):
        return True


class Transport:
    def open_session(self, timeout):
        return LocalChannel()


class ReaderTests(unittest.TestCase):
    def test_schedule_selects_fresh_eligible_gpu(self):
        node = SimpleNamespace(
            issue="",
            last=99,
            server=SimpleNamespace(interval=3),
            devices={
                "0": SimpleNamespace(row=["0", "card", 8, 6200, 8192]),
                "1": SimpleNamespace(row=["1", "card", 2, 1024, 12000]),
                "2": SimpleNamespace(row=["2", "card", "N/A", 0, 15000]),
            },
        )
        task = job_spec(
            {"workdir": "~/work", "script": "train.py", "config": "", "env": "base"},
            "",
            "",
            4096,
            10,
            100,
            '--name "two words"',
        )
        self.assertEqual(task["args"], ["--name", "two words"])
        self.assertEqual(candidate(node, task, 90, 100), "1")
        self.assertIsNone(candidate(node, task, 100, 100))
        self.assertIsNone(candidate(node, task, 90, 150))
        self.assertIsNone(candidate(node, task, 90, 99))
        self.assertIsNone(candidate(node, {**task, "gpu": "0"}, 90, 100))
        node.issue = "offline"
        self.assertIsNone(candidate(node, task, 90, 100))

    def test_schedule_handshake_single_launch(self):
        class Fake(LocalChannel):
            def exec_command(self, command):
                self.data = b"RA_READY\n"
                self.sent = []

            def sendall(self, data):
                self.sent.append(data)
                self.data = b'RA_STARTED {"pid":123,"log":"/tmp/train.log"}\nRA_RESEARCH {"data":0}\n'

        channel = Fake()
        transport = SimpleNamespace(open_session=lambda timeout: channel)
        events = queue.SimpleQueue()
        gate = threading.Event()
        gate.set()
        execute(transport, {"op": "launch"}, events, threading.Event(), gate)
        self.assertEqual(channel.sent, [b"GO\n"])
        self.assertEqual(
            [events.get_nowait()[0] for _ in range(3)], ["ready", "started", "exit"]
        )

    def test_npy_sample_no_objects(self):
        sample = npy(">f4", struct.pack(">4f", 1, -2, 3, float("nan")))
        row = array_info(io.BytesIO(sample))
        self.assertEqual(row["shape"], (2, 2))
        self.assertEqual(row["sample_min"], -2)
        self.assertEqual(row["sample_max"], 3)
        self.assertEqual(row["sample_count"], 3)
        source = io.BytesIO(npy("|O", b"never read"))
        self.assertNotIn("first", array_info(source))
        self.assertEqual(source.read(), b"never read")
        with self.assertRaises(Problem):
            array_info(io.BytesIO(b"\x93NUMPY\x01\x00\xff\xff"))
        with self.assertRaises(Problem):
            inspect_stream(io.BytesIO(b""), ".pth")

    def test_npz_does_not_extract(self):
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as data:
            data.writestr("../x.npy", npy("|i1", b"\x01\x02\x03\x04"))
            data.writestr("ignored.py", b"raise Exception()")
        buffer.seek(0)
        result = inspect_stream(buffer, ".npz")
        self.assertEqual(result["entries"], 2)
        self.assertEqual(result["arrays"][0]["first"], [1, 2, 3, 4])

    def test_binary_cloud_columns_and_faces(self):
        ply = b"ply\nformat binary_little_endian 1.0\nelement vertex 1\nproperty float y\nproperty float z\nproperty float x\nelement face 1\nproperty list uchar int vertex_indices\nend_header\n"
        pcd = b"FIELDS y z x\nTYPE F F F\nSIZE 4 4 4\nPOINTS 1\nDATA binary\n"
        for ext, header in ((".ply", ply), (".pcd", pcd)):
            stream = io.BytesIO(header + struct.pack("<fff", 2, 3, 1) + b"ignored face")
            self.assertEqual(inspect_stream(stream, ext)["points"], [[1, 2, 3]])

    def test_safetensors_header_only(self):
        data = json.dumps(
            {
                "__metadata__": {"key": "private"},
                "weight": {"dtype": "F16", "shape": [4, 3]},
            }
        ).encode()
        source = io.BytesIO(struct.pack("<Q", len(data)) + data + b"payload")
        self.assertEqual(
            inspect_stream(source, ".safetensors"),
            [{"name": "weight", "dtype": "F16", "shape": [4, 3]}],
        )
        self.assertEqual(source.read(), b"payload")
        with self.assertRaises(Problem):
            inspect_stream(io.BytesIO(b"\xff" * 8), ".safetensors")

    def test_point_cloud_and_text_limits(self):
        for ext, raw in [
            (".obj", b"mtllib ignore.mtl\nv 4 2 1\nvn 1 1 1\nv nan 2 1\n"),
            (".pcd", b"FIELDS z y x\nDATA ascii\n1 2 4\n"),
            (".ply", b"ply\nformat ascii 1.0\nend_header\n4 2 1\n"),
        ]:
            data = inspect_stream(io.BytesIO(raw), ext)
            self.assertEqual(data["points"], [[4, 2, 1]])
        for ext in (".yaml", ".csv", ".json"):
            result = inspect_stream(io.BytesIO(b"x" * 80000), ext)
            self.assertTrue(result["truncated"])
            self.assertEqual(len(result["text"]), 65536)

    def test_ssh_command_quoted_and_cancel(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "space ' $() 中文.json"
            path.write_text('{"alpha":"ok"}', encoding="utf8")
            event = threading.Event()
            data = query(Transport(), {"op": "preview", "path": str(path)}, event)
            self.assertEqual(json.loads(data["data"]["text"]), {"alpha": "ok"})
            event.set()
            with self.assertRaises(InterruptedError):
                query(Transport(), {"op": "ranks"}, event)

    def test_environment_basics(self):
        left = [
            ["python", "3.12", False],
            ["torch", "2.7", True],
            ["cuda-version", "12.9", False],
        ]
        right = [
            ["python", "3.11", False],
            ["torch", "2.7", True],
            ["tensorflow", "2.0", True],
        ]
        self.assertEqual(
            [r[0] for r in package_diff(left, right)],
            ["cuda-version", "python", "tensorflow"],
        )
        self.assertIn("PyTorch  2.7", versions(left))
        self.assertIn("CUDA  12.9", versions(left))
        text = environment_yaml("/tmp/my-env", left)
        self.assertIn('"python=3.12"', text)
        self.assertIn('      - "torch==2.7"', text)
        self.assertNotIn("/tmp", text)

    @patch("research.reader.conda_tool", return_value="conda")
    def test_no_urls_or_code_in_environment_exports(self, tool):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "lib/python3.12/site-packages/test.dist-info"
            path.mkdir(parents=True)
            (path / "METADATA").write_text(
                "Name: test\nVersion: 1.2\nPrivate: hidden\n", encoding="ascii"
            )
            self.assertEqual(
                conda({"op": "requirements", "prefix": folder}), "test==1.2\n"
            )
            value = json.dumps(
                [{"name": "python", "version": "3.12", "channel": "https://secret"}]
            )
            with patch("research.reader.run", return_value=value):
                self.assertEqual(
                    conda({"op": "packages", "prefix": folder}),
                    [["python", "3.12", False]],
                )

    def test_resume_quotes_and_never_runs(self):
        values = {
            "script": "train ' me.py",
            "config": "a; rm x",
            "workdir": "~/data one",
            "env": "my env",
        }
        result = resume(values, "/models/$(test).pth")
        self.assertEqual(
            shlex.split(result.splitlines()[-1]),
            [
                "python",
                values["script"],
                "--config",
                values["config"],
                "--resume",
                "/models/$(test).pth",
            ],
        )
        self.assertIn('"$HOME"/', result)
        with self.assertRaises(ValueError):
            resume(values, "/x\nbad")

    def test_checkpoint_sorting_and_protection(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            for i, name in enumerate(
                [
                    "newest.pt",
                    "best_model.pth",
                    "LAST.safetensors",
                    "manual.ckpt",
                    "old.pth.tar",
                    "note.txt",
                ]
            ):
                target = root / name
                target.write_bytes(b"x")
                stamp = time.time() - 600 - i
                os.utime(target, (stamp, stamp))
            data = weights(root, ["manual.ckpt"])
            self.assertEqual(
                [r["reason"] for r in data], ["newest", "best", "best", "best", ""]
            )
            (root / "active.pt").write_bytes(b"data")
            self.assertEqual(weights(root)[0]["reason"], "recent")
            with self.assertRaises(Problem):
                checkpoints(
                    {"op": "cleanup", "folder": str(root), "selected": [{}] * 101}
                )

    @unittest.skipUnless(sys.platform.startswith("linux"), "Linux file lease API")
    def test_cleanup_respects_busy_replaced_and_linked(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            for i, name in enumerate(
                ["newest", "manual", "busy", "changed", "linked", "unlinked", "old"]
            ):
                path = root / (name + ".pt")
                path.write_bytes(b"x")
                stamp = time.time() - 600 - i
                os.utime(path, (stamp, stamp))
            (root / "best.pt").symlink_to(root / "linked.pt")
            listed = weights(root)
            (root / "changed.pt").write_bytes(b"new")
            (root / "unlinked.pt").unlink()
            with (root / "busy.pt").open("rb"):
                result = query(
                    Transport(),
                    {
                        "op": "cleanup",
                        "folder": folder,
                        "selected": listed,
                        "best": ["manual.pt"],
                    },
                    threading.Event(),
                )
            self.assertTrue(set(result["deleted"]) <= {"old.pt"})
            self.assertIn("busy.pt", result["skipped"])
            self.assertTrue((root / "linked.pt").is_file())


class UiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.old_language = language()
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.window = QWidget()
        self.window.record_dir = self.root / "records"
        self.window.preferences = QSettings(
            str(self.root / "preferences.ini"), QSettings.IniFormat
        )
        self.node = SimpleNamespace(
            conn=SimpleNamespace(transport=Transport()),
            active=True,
            server=Server("GPU", "gpu.test", "me"),
            generation=1,
            jobs=[
                SimpleNamespace(
                    board=Board("train", 0, 0, env="env", logdir="/runs/log")
                )
            ],
            processes={},
        )

    def tearDown(self):
        self.window.close()
        self.window.deleteLater()
        self.app.processEvents()
        select_language(self.old_language)

    def wait(self, dialog):
        deadline = time.monotonic() + 8
        self.app.processEvents()
        while dialog.running and time.monotonic() < deadline:
            self.app.processEvents()
            time.sleep(0.005)
        self.assertFalse(dialog.running)

    def workspace(self):
        from app import Node, Window
        from i18n import init_fonts

        init_fonts()
        w = Window(self.root, self.root)
        w.timer.stop()
        w.clock.stop()
        w.preferences.setValue("train/disk", False)
        w.resize(1260, 850)
        w.show()

        def cleanup():
            for node in w.nodes:
                node.conn = None
            w.exit_app()
            w.deleteLater()
            self.app.processEvents()

        self.addCleanup(cleanup)
        for name in ("alpha", "beta"):
            node = Node(Server(name, name + ".test", "train"))
            node.conn = SimpleNamespace(transport=Transport())
            node.state = "在线"
            w.nodes.append(node)
        w.activate(w.nodes[0], 0)
        self.app.processEvents()
        w.navigation[10].click()
        self.wait(w.nodes[0].tools[10])
        return w

    def test_research_is_per_server_and_switching_pages_keeps_queue(self):
        w = self.workspace()
        first, second = w.nodes
        panel = first.tools[10]
        self.assertIs(w.workspaces.currentWidget(), panel)
        self.assertFalse(panel.isWindow())
        self.assertEqual(panel.tabs.count(), 6)
        self.assertEqual(panel.boards.count(), 1)
        panel.fields["script"].setText("train.py")
        panel.fields["workdir"].setText("/runs")
        panel.notes.setPlainText("do not lose this draft")
        panel.tabs.buttons[2][0].click()
        q = panel.scheduler
        q.add()
        with patch.object(q, "confirm", return_value=True):
            q.arm()
        self.assertTrue(q.armed)
        w.navigation[1].click()
        w.activate(second, 10)
        other = second.tools[10]
        self.wait(other)
        self.assertFalse(other.scheduler.pending)
        self.assertFalse(other.notes.toPlainText())
        from app import Job

        job = Job(Board("training", 0, 0, logdir="/run/log"))
        first.jobs.append(job)
        w.activate(first, 10)
        self.assertIs(w.workspaces.currentWidget(), panel)
        self.assertEqual(panel.tabs.currentIndex(), 2)
        self.assertEqual(panel.boards.count(), 2)
        self.assertEqual(panel.notes.toPlainText(), "do not lose this draft")
        self.assertTrue(q.armed and q.timer.isActive())
        self.assertEqual(len(q.pending), 1)
        w.release_tools(first)
        self.assertTrue(panel.stopped)
        self.assertFalse(q.armed or q.timer.isActive())
        self.assertIsNone(first.research_scheduler)
        self.assertNotIn(10, first.tools)

    def test_research_preview_and_responsive_navigation(self):
        from i18n import change_language

        w = self.workspace()
        node = w.nodes[0]
        panel = node.tools[10]
        path = self.root / "values.npy"
        path.write_bytes(npy("|u1", b"\\x01\\x02\\x03\\x04"))
        panel.input_b.setText("/old-image.png")
        w.open_research(node, str(path))
        self.wait(panel)
        self.assertIs(panel.tabs.currentWidget(), panel.preview_page)
        self.assertEqual(panel.input_b.text(), "")
        self.assertIn("sample_count", panel.text.toPlainText())
        for width, code in ((860, "en"), (1260, "zh")):
            w.resize(width, 650 if width < 900 else 850)
            change_language(w, code)
            for index, (control, _) in enumerate(panel.tabs.buttons):
                control.click()
                self.wait(panel)
                self.app.processEvents()
                self.assertTrue(control.isChecked())
                self.assertEqual(panel.tabs.currentIndex(), index)
                page = panel.tabs.currentWidget()
                self.assertEqual(page.horizontalScrollBar().maximum(), 0, (code, index))
            self.assertEqual(panel.input_a.text(), str(path))

    def test_accuracy_only_uses_linked_task(self):
        source = SimpleNamespace(
            node=self.node,
            job=self.node.jobs[0],
            points={
                ("run", "validation/accuracy"): [
                    (1, 1, 0.9),
                    (2, 2, float("nan")),
                    (3, 3, 0.8),
                ],
                ("run", "train/loss"): [(1, 1, 0.05)],
            },
        )
        self.window.training = SimpleNamespace(pool={"x": source})
        dialog = open_tools(self.window, self.node)
        self.wait(dialog)
        self.assertEqual(dialog.accuracy_source.count(), 2)
        dialog.pick_accuracy(1)
        self.assertEqual(dialog.fields["accuracy"].text(), "0.9")
        dialog.close()

    def test_open_save_restore(self):
        dialog = open_tools(self.window, self.node)
        self.wait(dialog)
        self.assertEqual(dialog.fields["workdir"].text(), "/runs")
        dialog.fields["weights"].setText("/models")
        dialog.fields["accuracy"].setText("93.1%")
        dialog.notes.setPlainText("memo")
        dialog.save()
        self.wait(dialog)
        self.assertEqual(len(history(dialog.root)), 1)
        dialog.notes.clear()
        dialog.restore()
        self.assertEqual(dialog.notes.toPlainText(), "memo")
        self.assertEqual(dialog.folder.text(), "/models")
        self.assertEqual(dialog.fields["accuracy"].text(), "93.1%")
        dialog.close()

    def test_scan_best_confirmation_and_cancel(self):
        select_language("en")
        dialog = open_tools(self.window, self.node)
        self.wait(dialog)
        folder = self.root / "models"
        folder.mkdir()
        for index, name in enumerate(["latest.pth", "older.pth", "old.pt"]):
            target = folder / name
            target.write_bytes(b"weight")
            stamp = time.time() - 500 - index
            os.utime(target, (stamp, stamp))
        dialog.folder.setText(str(folder))
        dialog.scan()
        self.wait(dialog)
        self.assertEqual(dialog.tree.topLevelItemCount(), 3, dialog.status.text())
        dialog.tree.topLevelItem(1).setSelected(True)
        dialog.mark()
        self.assertIn("Best", dialog.tree.topLevelItem(1).text(3))
        dialog.tree.selectAll()
        with patch("research.dialog.ask", return_value=False) as ask:
            dialog.cleanup()
            # Windows runners can give tempfile a short 8.3 path. The reader
            # canonicalizes the source directory before the consent prompt.
            self.assertIn(str(folder.resolve()), ask.call_args.args[2])
            self.assertIn("old.pt", ask.call_args.args[2])
            self.assertIn("6 B", ask.call_args.args[2])
            self.assertNotIn("latest.pth", ask.call_args.args[2])
        self.assertFalse(dialog.running)
        self.assertEqual(len(list(folder.iterdir())), 3)
        dialog.close()

    def test_preview_and_guard_after_disconnect(self):
        path = self.root / "input.npy"
        path.write_bytes(npy("|u1", b"\x01\x02\x03\x04"))
        dialog = open_tools(self.window, self.node, path=str(path))
        self.wait(dialog)
        self.assertIn("sample_count", dialog.text.toPlainText(), dialog.status.text())
        dialog.run(lambda stop: "old", lambda data: self.fail("stale response applied"))
        self.node.generation += 1
        self.wait(dialog)
        self.assertIn("SSH", dialog.status.text())
        dialog.close()

    def test_queue_needs_consent_and_disarms_on_disconnect(self):
        dialog = open_tools(self.window, self.node)
        self.wait(dialog)
        dialog.fields["script"].setText("train.py")
        scheduler = dialog.scheduler
        scheduler.add()
        scheduler.add()
        self.assertFalse(scheduler.armed)
        with patch.object(scheduler, "confirm", return_value=False):
            scheduler.arm()
        self.assertFalse(scheduler.armed)
        with patch.object(scheduler, "confirm", return_value=True):
            scheduler.arm()
        self.node.issue = ""
        self.node.devices = {"0": SimpleNamespace(row=["0", "GPU", 1, 0, 16000])}
        self.node.last = time.time()
        scheduler.after = self.node.last - 1
        with patch("research.schedule.background") as worker:
            scheduler.tick()
            scheduler.tick()
            self.assertEqual(worker.call_count, 1)
            self.assertEqual(len(scheduler.pending), 1)
            scheduler.messages.put(("ready", None))
            self.node.generation += 1
            scheduler.tick()
            self.assertFalse(scheduler.armed)
            self.assertTrue(scheduler.stop.is_set())
            self.assertIsNone(self.node.research_scheduler)
            self.assertEqual(worker.call_count, 1)
        dialog.close()

    def test_queue_stops_on_failed_exit(self):
        dialog = open_tools(self.window, self.node)
        self.wait(dialog)
        dialog.fields["script"].setText("train.py")
        scheduler = dialog.scheduler
        for _ in range(2):
            scheduler.add()
        with patch.object(scheduler, "confirm", return_value=True):
            scheduler.arm()
        self.node.issue = ""
        self.node.devices = {"0": SimpleNamespace(row=["0", "GPU", 1, 0, 16000])}
        self.node.last = time.time()
        scheduler.after = self.node.last - 1
        with patch("research.schedule.background") as worker:
            scheduler.tick()
            scheduler.messages.put(("exit", 2))
            scheduler.tick()
            scheduler.tick()
            self.assertFalse(scheduler.armed)
            self.assertEqual(worker.call_count, 1)
            self.assertEqual(len(scheduler.pending), 1)
        dialog.close()

    def test_comparison_swipe_and_projection(self):
        red, blue = (QImage(40, 40, QImage.Format_RGB32) for _ in range(2))
        red.fill(QColor("red"))
        blue.fill(QColor("blue"))
        path = self.root / "first.png"
        self.assertTrue(red.save(str(path)))
        self.assertEqual(decode(path.read_bytes(), ".png").size(), red.size())
        view = Comparison()
        view.resize(400, 200)
        view.load([red, blue])
        view.change_zoom(2, QPointF(10, 20))
        self.assertEqual(view.pan, QPointF(-10, -20))
        view.reset()
        view.swipe = True
        image = view.grab().toImage()
        self.assertEqual(image.pixelColor(160, 100).name(), "#ff0000")
        self.assertEqual(image.pixelColor(240, 100).name(), "#0000ff")
        self.assertEqual(projection([[0.0, 0.0, 0.0], [1.0, 2.0, 3.0]]).width(), 1000)
        view.close()


if __name__ == "__main__":
    unittest.main()
