"""Linux integration with disposable processes only. No login or GPU needed."""

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from boards.related import SOURCE


@unittest.skipUnless(sys.platform.startswith("linux"), "requires Linux procfs")
class LogDirectory(unittest.TestCase):
    def setUp(self):
        namespace = {}
        exec(SOURCE, namespace)
        self.run_agent = namespace["dispatch"]
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.logs = self.base / "logs ' 中文"
        self.logs.mkdir()
        (self.base / "link").symlink_to(self.logs)
        self.event = self.logs / "run" / "events.out.tfevents.test"
        self.event.parent.mkdir()
        self.event.touch()

    def child(self, name, code, *args):
        path = self.base / name
        path.write_text(
            "import os, sys, time, signal, socket\n"
            + code
            + "\nprint('ok', flush=True)\ntime.sleep(90)\n"
        )
        proc = subprocess.Popen(
            [sys.executable, str(path), *args],
            cwd=self.base,
            stdout=subprocess.PIPE,
            text=True,
        )
        self.addCleanup(proc.stdout.close)
        self.addCleanup(proc.wait, 4)
        self.addCleanup(proc.kill)
        self.assertEqual(proc.stdout.readline().strip(), "ok")
        return proc

    def board(self):
        return self.child(
            "tensorboard",
            "s = socket.socket(); s.bind(('127.0.0.1', 0)); s.listen()",
            "--logdir=link",
            "--port",
            "0",
        )

    def request(self, action, items=(), force=False):
        return self.run_agent(
            dict(
                action=action,
                folder=str(self.logs),
                owner="test",
                items=list(items),
                force=force,
            )
        )

    def rows(self):
        return {r["pid"]: r for r in self.request("scan")["rows"]}

    def test_multiple_boards_and_nested_writer_no_false_positives(self):
        one, two = self.board(), self.board()
        writer = self.child("train.py", "f=open(sys.argv[1],'ab')", str(self.event))
        self.child("reader.py", "f=open(sys.argv[1],'rb')", str(self.event))
        self.child(
            "other.py",
            "os.chdir(sys.argv[-1])",
            "tensorboard",
            "--logdir",
            str(self.logs),
        )
        self.child("sibling.py", "f=open('events.out.tfevents.foo','w')")
        self.child(
            "unrelated.py", "f=open(sys.argv[1],'w')", str(self.logs / "other.txt")
        )
        rows = self.rows()
        self.assertEqual(set(rows), {one.pid, two.pid, writer.pid})
        self.assertEqual(rows[writer.pid]["files"], ["run/events.out.tfevents.test"])
        self.assertEqual(rows[writer.pid]["kind"], "writer")
        self.assertNotEqual(rows[one.pid]["port"], rows[two.pid]["port"])
        self.assertTrue(self.request("verify", [rows[two.pid]]))
        self.assertFalse(self.request("verify", [dict(rows[two.pid], port=1)]))
        self.assertFalse(self.request("verify", [rows[writer.pid]]))
        self.assertTrue(
            all(
                v["state"] == "已退出"
                for v in self.request("stop", [rows[one.pid], rows[writer.pid]])
            )
        )
        self.assertEqual(set(self.rows()), {two.pid})
        self.assertTrue(self.event.is_file())

    def test_recheck_process_directory_and_file_before_signalling(self):
        board = self.board()
        writer = self.child("train.py", "f=open(sys.argv[1],'ab')", str(self.event))
        rows = self.rows()
        target = rows[board.pid]
        for change in (
            dict(uid=-1),
            dict(boot="other"),
            dict(start=0),
            dict(name="stale"),
            dict(directory=[0, 0]),
            dict(port=1),
            dict(kind="writer"),
        ):
            self.assertIn(
                "跳过", self.request("stop", [dict(target, **change)], True)[0]["state"]
            )
        self.event.rename(self.base / "moved")
        self.assertIn("跳过", self.request("stop", [rows[writer.pid]])[0]["state"])
        self.assertIsNone(board.poll())
        self.assertIsNone(writer.poll())

    def test_ignored_term_requires_another_explicit_action(self):
        writer = self.child(
            "busy.py",
            "f=open(sys.argv[1],'ab'); signal.signal(signal.SIGTERM,signal.SIG_IGN)",
            str(self.event),
        )
        item = self.rows()[writer.pid]
        self.assertEqual(self.request("stop", [item])[0]["state"], "仍在运行")
        self.assertIsNone(writer.poll())
        self.assertEqual(self.request("stop", [item], True)[0]["state"], "已退出")


if __name__ == "__main__":
    unittest.main()
