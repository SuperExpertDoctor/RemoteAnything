"""Exercise the actual SSH payload and both incremental paths without a server."""

import json
import math
import os
import shlex
import struct
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from training import events
from training.reader import SOURCE, Reader, RemoteUnavailable


def varint(n):
    n &= (1 << 64) - 1
    parts = []
    while n > 127:
        parts.append((n & 127) | 128)
        n >>= 7
    return bytes([*parts, n])


def binary(field, data):
    return varint(field * 8 + 2) + varint(len(data)) + data


def record(payload):
    length = struct.pack("<Q", len(payload))
    return (
        length
        + struct.pack("<I", events.masked_crc(length))
        + payload
        + struct.pack("<I", events.masked_crc(payload))
    )


def summary(step, *entries):
    header = b"\x09" + struct.pack("<d", 900 + step) + b"\x10" + varint(step)
    return record(header + binary(5, b"".join(binary(1, entry) for entry in entries)))


def scalar(step, number=None, tag="train/loss"):
    value = struct.pack("<f", step if number is None else number)
    return summary(step, binary(1, tag.encode()) + b"\x15" + value)


def tensor(tag, dtype, data):
    return binary(1, tag.encode()) + binary(8, b"\x08" + varint(dtype) + data)


class Channel:
    """Only execute the bundled stdlib helper with a fixed argument vector."""

    def __init__(self):
        self.closed = False
        self.buffer = b""
        self.subsystem = ""

    def set_combine_stderr(self, enabled):
        pass

    def settimeout(self, timeout):
        pass

    def exec_command(self, command):
        args = shlex.split(command)
        if args != ["python3", "-I", "-u", "-c", SOURCE]:
            raise AssertionError("Unexpected SSH command")

    def sendall(self, data):
        self.request = data

    def shutdown_write(self):
        result = subprocess.run(
            [sys.executable, "-I", "-u", "-c", SOURCE],
            input=self.request,
            capture_output=True,
            check=True,
            timeout=10,
        )
        self.buffer = b"server banner\nWelcome\n" + result.stdout

    def recv(self, size):
        n = min(61, size)
        data, self.buffer = self.buffer[:n], self.buffer[n:]
        return data

    def invoke_subsystem(self, name):
        self.subsystem = name

    def close(self):
        self.closed = True


class SFTP:
    def __init__(self, root):
        self.root = root
        self.opens = []

    def __enter__(self):
        return self

    def __exit__(self, *args):
        pass

    def normalize(self, path):
        return self.root.as_posix()

    def stat(self, path):
        return os.stat(path)

    def listdir_iter(self, path, read_aheads):
        for item in Path(path).iterdir():
            attr = item.lstat()
            yield SimpleNamespace(
                filename=item.name,
                st_mode=attr.st_mode,
                st_size=attr.st_size,
                st_mtime=int(attr.st_mtime),
            )

    def open(self, path, mode, bufsize):
        if mode != "rb":
            raise AssertionError("Unexpected write")
        self.opens.append(path)
        return open(path, mode, buffering=bufsize)


class EventTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name) / "试验 ' $HOME"
        self.root.mkdir()
        self.file = self.root / "events.out.tfevents.001"
        self.state = {}

    def read(self, path=None, **kwargs):
        request = {"path": (path or self.root).as_posix(), "state": self.state}
        result = events.scan(request, **kwargs)
        self.state = json.loads(json.dumps(result["state"]))
        return result

    def append(self, data):
        with self.file.open("ab") as stream:
            stream.write(data)

    def test_tensor_variants_ignore_images_vectors_and_unknown_fields(self):
        vector_shape = binary(2, binary(2, b"\x08\x02"))
        self.file.write_bytes(
            summary(
                -3,
                tensor("fp16", 19, binary(4, struct.pack("<e", 1.5))),
                tensor("fp32", 1, b"\x2d" + struct.pack("<f", 0.5)),
                tensor("bf16", 14, binary(13, varint(0x3F80))),
                tensor("fp64", 2, binary(6, struct.pack("<d", 0.25))),
                tensor("int64", 9, binary(10, varint(-5))),
                tensor("uint32", 22, varint(16 * 8) + varint(123)),
                tensor("bool", 10, binary(4, b"\1")),
                tensor("vector", 1, vector_shape + binary(4, struct.pack("<f", 1))),
                tensor("text", 7, binary(8, b"abc")),
                binary(1, b"image") + binary(4, b"png"),
                binary(50, b"other"),
            )
        )
        tags = self.read(self.file)["points"]["."]
        self.assertEqual(
            {k: v[0][2] for k, v in tags.items()},
            {
                "fp16": 1.5,
                "fp32": 0.5,
                "bf16": 1,
                "fp64": 0.25,
                "int64": -5,
                "uint32": 123,
                "bool": 1,
            },
        )
        self.assertEqual(tags["fp64"][0][:2], (-3, 897.0))

    def test_partial_header_payload_and_trailer_wait_for_append(self):
        next_record = scalar(2)
        self.file.write_bytes(scalar(1) + next_record[:7])
        first = self.read()
        self.assertEqual(first["stats"]["partial"], 1)
        self.assertFalse(first["backlog"])
        for piece in [b"", next_record[7:14], next_record[14:-3]]:
            self.append(piece)
            page = self.read()
            self.assertFalse(page["backlog"])
            self.assertEqual(page["points"], {})
            self.assertEqual(page["stats"]["partial"], 1)
        self.append(next_record[-3:])
        self.assertEqual(self.read()["points"]["."]["train/loss"], [(2, 902.0, 2.0)])
        self.assertEqual(self.read()["stats"]["bytes"], 0)

    def test_checksum_failures_and_malformed_protobuf_recover(self):
        bad_header = bytearray(scalar(1))
        bad_header[8] ^= 1
        bad_payload = bytearray(scalar(2))
        bad_payload[-1] ^= 1
        self.file.write_bytes(
            bad_header + bad_payload + record(b"\x2a\xff") + scalar(9)
        )
        page = self.read()
        self.assertEqual(page["stats"]["corrupt"], 3)
        self.assertEqual(page["points"]["."]["train/loss"], [(9, 909.0, 9.0)])

    def test_record_and_page_budgets_resume_at_record_boundary(self):
        self.file.write_bytes(
            record(b"g" * (events.MAX_RECORD + 1)) + scalar(1) + scalar(2)
        )
        page = self.read(byte_limit=30)
        self.assertEqual(page["stats"]["skipped"], 1)
        self.assertTrue(page["backlog"])
        self.assertEqual(page["points"]["."]["train/loss"][0][0], 1)
        page = self.read(byte_limit=30)
        self.assertFalse(page["backlog"])
        self.assertEqual(page["points"]["."]["train/loss"][0][0], 2)

    def test_rollback_and_session_start_cut_existing_and_current_batch(self):
        self.file.write_bytes(scalar(2) + scalar(8) + scalar(9, tag="val/auc"))
        self.read()
        self.append(scalar(6) + scalar(5) + scalar(7))
        page = self.read()
        self.assertEqual(page["purges"], {".": {"train/loss": 5}})
        self.assertEqual([p[0] for p in page["points"]["."]["train/loss"]], [5, 7])
        restart = record(b"\x10\x03" + binary(7, b"\x08\x01"))
        self.append(scalar(8) + restart + scalar(3))
        page = self.read()
        self.assertEqual(page["purges"], {".": {"*": 3}})
        self.assertEqual(page["points"]["."]["train/loss"], [(3, 903.0, 3.0)])

    def test_interleaved_pages_preserve_numeric_rotation_and_late_files(self):
        for suffix in [9, 10]:
            (self.root / f"events.out.tfevents.{suffix}").write_bytes(scalar(suffix))
        other = self.root / "other"
        other.mkdir()
        (other / self.file.name).write_bytes(scalar(20))
        with patch.object(events, "MAX_RECORDS", 1):
            pages = [self.read() for _ in range(3)]
        self.assertEqual([list(p["points"]) for p in pages], [["."], ["other"], ["."]])
        self.assertEqual([p["backlog"] for p in pages], [True, True, False])
        self.assertFalse(pages[-1]["purges"])
        self.file.write_bytes(scalar(1))
        page = self.read()
        self.assertEqual(page["resets"], ["."])
        self.assertEqual([p[0] for p in page["points"]["."]["train/loss"]], [1, 9, 10])

    def test_limits_report_omissions_and_nonregular_files_are_never_opened(self):
        self.file.write_bytes(scalar(1) + scalar(2, tag="second"))
        with patch.object(events, "MAX_TAGS", 1):
            page = self.read()
        self.assertEqual(page["stats"]["limited"], 1)
        self.assertEqual(list(page["points"]["."]), ["train/loss"])

        class Mixed(events.Local):
            @staticmethod
            def entries(path):
                yield from events.Local.entries(path)
                yield "events.out.tfevents.pipe", SimpleNamespace(st_mode=0o010600)
                yield "events.out.tfevents.link", SimpleNamespace(st_mode=0o120777)
                yield "../bad.tfevents", SimpleNamespace(st_mode=0o100600)

        self.assertEqual(self.read(fs=Mixed)["files"], 1)
        (self.root / "events.out.tfevents.002").write_bytes(scalar(2))
        with patch.object(events, "MAX_FILES", 1):
            capped = self.read()
        self.assertEqual((capped["files"], capped["stats"]["limited"]), (1, 1))

    def test_rotation_replacement_truncation_and_deletion_are_run_local(self):
        nested = self.root / "run" / "fold"
        nested.mkdir(parents=True)
        secondary = nested / self.file.name
        secondary.write_bytes(scalar(3))
        self.file.write_bytes(scalar(1))
        self.assertEqual(self.read()["runs"], [".", "run/fold"])
        rotated = self.root / "events.out.tfevents.002"
        rotated.write_bytes(scalar(2))
        self.assertEqual(
            self.read()["points"], {".": {"train/loss": [(2, 902.0, 2.0)]}}
        )
        rotated.write_bytes(scalar(4) + scalar(5))
        changed = self.read()
        self.assertEqual(changed["resets"], ["."])
        self.assertEqual(
            [p[0] for p in changed["points"]["."]["train/loss"]], [1, 4, 5]
        )
        rotated.write_bytes(scalar(6))
        self.assertEqual(self.read()["resets"], ["."])
        secondary.unlink()
        self.assertEqual(self.read()["resets"], ["run/fold"])
        self.assertEqual(self.read()["resets"], [])

    def test_discovery_and_permission_failures_do_not_purge_hidden_runs(self):
        nested = self.root / "fold"
        nested.mkdir()
        (nested / self.file.name).write_bytes(scalar(2))
        self.file.write_bytes(scalar(1))
        (self.root / "README.txt").write_bytes(scalar(4))
        requested = {"path": self.root.as_posix(), "recursive": False}
        self.assertEqual(events.scan(requested)["runs"], ["."])
        self.assertEqual(self.read()["runs"], [".", "fold"])

        class Denied(events.Local):
            @staticmethod
            def entries(path):
                if Path(path) == nested:
                    raise PermissionError()
                return events.Local.entries(path)

        page = self.read(fs=Denied)
        self.assertEqual(page["stats"]["inaccessible"], 1)
        self.assertEqual(page["resets"], [])
        self.assertFalse(self.read()["points"])

    def test_ssh_boundary_unusual_tags_nonfinite_and_resume(self):
        tag = "新指标/准确率 $() '"
        self.file.write_bytes(
            scalar(1, math.nan, tag)
            + scalar(2, math.inf, tag)
            + scalar(3, -math.inf, tag)
        )
        channel = Channel()
        transport = Mock()
        transport.open_session.return_value = channel
        reader = Reader(self.root, mode="remote")
        values = reader.read(transport)["."][tag]
        self.assertTrue(math.isnan(values[0][2]))
        self.assertEqual([p[2] for p in values[1:]], [math.inf, -math.inf])
        self.assertTrue(channel.closed)
        self.assertEqual(reader.stats["nonfinite"], 3)
        self.assertEqual(reader.backend, "remote")
        self.append(scalar(4, 0.5, tag))
        next_reader = Reader(self.root)
        next_reader.state = json.loads(json.dumps(reader.state))
        self.assertEqual(next_reader.read(transport)["."][tag], [(4, 904.0, 0.5)])

    def test_sftp_fallback_requires_explicit_selection(self):
        self.file.write_bytes(scalar(1))
        transport = Mock()
        channel = Mock(spec=Channel)
        transport.open_session.return_value = channel
        channel.recv.return_value = b""
        reader = Reader("~/")
        local = SFTP(self.root)
        with patch("training.reader.paramiko.SFTPClient", return_value=local) as client:
            with self.assertRaises(RemoteUnavailable):
                reader.read(transport)
            client.assert_not_called()
            channel.invoke_subsystem.assert_not_called()
            self.assertFalse(reader.state)
            reader.mode = "sftp"
            self.assertEqual(reader.read(transport)["."]["train/loss"][0][0], 1)
            self.assertEqual(reader.read(transport), {})
            self.assertEqual(len(local.opens), 1)
            self.append(scalar(2))
            self.assertEqual(reader.read(transport)["."]["train/loss"][0][0], 2)
        self.assertEqual(reader.backend, "sftp")

    def test_ssh_errors_preserve_cursor_and_close_unblocks_channel(self):
        self.file.write_bytes(scalar(1))
        transport = Mock()
        transport.open_session.return_value = Channel()
        reader = Reader(self.root)
        reader.read(transport)
        original = reader.state
        self.file.unlink()
        self.root.rmdir()
        with self.assertRaises(ValueError):
            reader.read(transport)
        self.assertIs(reader.state, original)
        started, closed = threading.Event(), threading.Event()
        channel = Mock(spec=Channel)

        def recv(_):
            started.set()
            closed.wait(3)
            return b""

        channel.recv.side_effect = recv
        channel.close.side_effect = closed.set
        transport.open_session.return_value = channel
        errors = []

        def read():
            try:
                reader.read(transport)
            except InterruptedError:
                errors.append("closed")

        worker = threading.Thread(target=read)
        worker.start()
        self.assertTrue(started.wait(3))
        reader.close()
        worker.join(3)
        self.assertFalse(worker.is_alive())
        self.assertEqual(errors, ["closed"])
        transport.close.assert_not_called()

    def test_stalled_exec_times_out_instead_of_requesting_sftp(self):
        channel = Mock(spec=Channel)
        closed = threading.Event()
        channel.close.side_effect = closed.set

        def stall(command):
            self.assertTrue(closed.wait(2))
            raise EOFError()

        channel.exec_command.side_effect = stall
        transport = Mock()
        transport.open_session.return_value = channel
        with (
            patch("training.reader.QUERY_TIMEOUT", 0.03),
            self.assertRaises(TimeoutError),
        ):
            Reader(self.root).read(transport)
        transport.close.assert_not_called()

    def test_real_tensorboard_and_tensorboardx_files_when_available(self):
        try:
            from tensorboard.compat.proto import event_pb2, summary_pb2, tensor_pb2
            from tensorboard.summary.writer.event_file_writer import EventFileWriter
            from tensorboardX import SummaryWriter
        except ImportError:
            self.skipTest("Optional independent event writers are not installed")

        # TensorBoardX's flush may precede its asynchronous queue drain.
        with SummaryWriter(str(self.root / "tbx")) as writer:
            writer.add_scalar("loss", 0.25, 5, walltime=101)
        writer = EventFileWriter(str(self.root / "tb"))
        try:
            tensor = tensor_pb2.TensorProto(dtype=1, float_val=[0.375])
            values = [summary_pb2.Summary.Value(tag="metrics/acc", tensor=tensor)]
            event = event_pb2.Event(
                step=4, wall_time=100, summary=summary_pb2.Summary(value=values)
            )
            writer.add_event(event)
            writer.flush()
            page = self.read()
            self.assertEqual(page["stats"]["corrupt"], 0)
            self.assertEqual(page["points"]["tb"]["metrics/acc"], [(4, 100.0, 0.375)])
            self.assertEqual(page["points"]["tbx"]["loss"], [(5, 101.0, 0.25)])
            event.step = 6
            event.wall_time = 102
            writer.add_event(event)
            writer.flush()
            self.assertEqual(
                self.read()["points"], {"tb": {"metrics/acc": [(6, 102.0, 0.375)]}}
            )
        finally:
            writer.close()


if __name__ == "__main__":
    unittest.main()
