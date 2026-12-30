"""Exercise actual isolated subprocesses on Linux and sudo framing on every OS."""

import json
import os
from pathlib import Path
import re
import shutil
import sys
import tempfile
import unittest

from ssh_request import run_request, RemoteError


class Wire:
    def __init__(self, prompt=True):
        self.prompt = prompt
        self.sent = []
        self.closed = False

    def open_session(self, **kw):
        return self

    def settimeout(self, t):
        pass

    def set_combine_stderr(self, flag):
        pass

    def exec_command(self, command):
        self.cmd = command
        self.key = re.search("RA_READY_([a-f0-9]+)", command)[1].encode()
        self.incoming = [
            (b"RA_AUTH_" if self.prompt else b"RA_READY_") + self.key + b"\n"
        ]

    def recv_ready(self):
        return bool(self.incoming)

    def recv(self, num):
        return self.incoming.pop(0)

    def exit_status_ready(self):
        return not self.incoming

    def sendall(self, data):
        self.sent.append(data)
        if self.prompt and len(self.sent) == 1:
            self.incoming.extend([b"RA_RE", b"ADY_" + self.key + b"\n"])

    def shutdown_write(self):
        self.incoming.append(b"RA_RESULT_" + self.key + b' {"ok":true,"data":"test"}\n')

    def close(self):
        self.closed = True


class Elevated(unittest.TestCase):
    def test_challenge_and_passwordless(self):
        for prompt in (True, False):
            transport = Wire(prompt)
            secret = bytearray(b"test secret")
            answer = run_request(
                transport, "", dict(action="inspect", port=3000), password=secret
            )
            self.assertNotIn("test secret", transport.cmd)
            self.assertTrue(transport.closed)
            self.assertFalse(any(secret))
            self.assertEqual(len(transport.sent), 1 + int(prompt))
            self.assertEqual(json.loads(transport.sent[-1])["port"], 3000)
            self.assertEqual(answer, "test")

    def test_transport_lost_during_close_does_not_hide_completed_reply(self):
        class Disconnected(Wire):
            def close(self):
                raise EOFError()

        answer = run_request(Disconnected(False), "", dict(action="inspect", port=3000))
        self.assertEqual(answer, "test")

    def test_no_challenge_no_secret(self):
        t = Wire()
        with self.assertRaises(RemoteError):
            run_request(t, "", dict(action="launch"), password=bytearray(b"test"))
        self.assertFalse(t.sent)
        with self.assertRaises(RemoteError):
            run_request(t, "", dict(action="inspect"), password=bytearray(b""))
        self.assertFalse(t.sent)


@unittest.skipUnless(sys.platform.startswith("linux"), "Linux /proc")
class Jobs(unittest.TestCase):
    def run_script(self, mode, extension):
        from tasks import agent

        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            path = root / ("file with $ ' and ;" + extension)
            path.write_text(
                'import time,sys\nprint("started",flush=True)\nopen("result","w").write(sys.argv[1])\ntime.sleep(16)\n'
                if extension == ".py"
                else 'printf "%s" "$1" > result\nsleep 16\n'
            )
            val = "demo ; $(touch unsupported) ' end"
            row = agent.dispatch(
                dict(action="launch", script=str(path), mode=mode, args=[val])
            )
            try:
                self.assertTrue(row["running"], row)
                self.assertEqual((root / "result").read_text(), val)
                self.assertFalse((root / "unsupported").exists())
                self.assertEqual(
                    agent.dispatch(dict(action="status", items=[row])), [True]
                )
                self.assertIn(
                    "跳过", agent.act(dict(row, start=row["start"] - 1), 0, False)
                )
                self.assertIn("跳过", agent.act(dict(row, token="1" * 24), 0, False))
                restored = {k: v for k, v in row.items() if k != "token"}
                self.assertTrue(agent.same(agent.ident(row["pid"]), restored))
                self.assertFalse(
                    agent.same(agent.ident(row["pid"]), dict(restored, boot="bad"))
                )
                self.assertFalse(
                    agent.same(
                        agent.ident(row["pid"]), dict(restored, receipt="0" * 64)
                    )
                )
                if mode == "nohup":
                    self.assertIn(
                        "started",
                        agent.dispatch(dict(action="output", items=[restored]))["text"],
                    )
                    annotated = agent.annotate(
                        [agent.ident(row["pid"])], [], [restored]
                    )
                    self.assertTrue(annotated[0]["managed"])
                    self.assertEqual(annotated[0]["origin"], "nohup")
                agent.dispatch(dict(action="end", items=[restored]))
                self.assertEqual(
                    agent.dispatch(dict(action="status", items=[row])), [False]
                )
            finally:
                agent.act(row, 0, True)
                if mode == "nohup":
                    try:
                        os.waitpid(row["pid"], 0)
                    except ChildProcessError:
                        pass

    def test_python_nohup(self):
        self.run_script("nohup", ".py")

    @unittest.skipUnless(shutil.which("tmux"), "requires tmux")
    def test_shell_tmux(self):
        self.run_script("tmux", ".sh")
