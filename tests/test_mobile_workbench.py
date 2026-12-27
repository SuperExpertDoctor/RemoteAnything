"""Checks for the offline UI bundle and each remote command boundary."""

import base64
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1] / "src"
SHARED = ROOT / "mobile" / "shared"


def mobile(file, action, body, scope=""):
    program = "__name__='ra'\n" + (ROOT / file).read_text(encoding="utf-8")
    program += "\n" + (SHARED / "mobile_rpc.py").read_text(encoding="utf-8")
    raw = subprocess.run(
        [sys.executable, "-I", "-B", "-u", "-c", program, action, scope],
        input=(json.dumps(body) + "\n").encode(),
        stdout=subprocess.PIPE,
        check=True,
        timeout=12,
    ).stdout
    return json.loads(raw.split(b"RA_RESULT ", 1)[1])


class MobileWorkbenchTests(unittest.TestCase):
    def test_offline_page_only_allows_its_own_script(self):
        page = (SHARED / "workbench.html").read_text(encoding="utf-8")
        self.assertEqual(page.count("<script>"), 1)
        source = page.split("<script>")[1].split("</script>")[0]
        expected = base64.b64encode(hashlib.sha256(source.encode()).digest()).decode()
        self.assertIn("script-src 'sha256-" + expected + "'", page)
        self.assertIn("default-src 'none'", page)
        for forbidden in (
            "innerHTML",
            "eval(",
            "document.write(",
            "new Function(",
            "<iframe",
            "<script src",
        ):
            self.assertNotIn(forbidden, page)
        for build in (
            "android/app/build.gradle",
            "ios/project.yml",
            "harmony/build-ssh.sh",
        ):
            recipe = (SHARED.parent / build).read_text(encoding="utf-8")
            for asset in (
                "workbench.html",
                "mobile_rpc.py",
                "agent.py",
                "reader.py",
                "worktree.py",
                "events.py",
            ):
                self.assertIn(asset, recipe)

    def test_only_an_exact_grant_can_change_files(self):
        with tempfile.TemporaryDirectory() as temp:

            def run_git(*args):
                return subprocess.check_output(["git", "-C", temp, *args])

            run_git("init", "-q")
            (Path(temp) / "space π.txt").write_text("a", encoding="utf-8")
            payload = dict(path=temp, writable=True)
            graph = mobile("gitgraph/reader.py", "page", dict(payload, exact=True))
            self.assertEqual(graph["rows"], [])
            status = mobile("gitgraph/worktree.py", "status", payload)
            payload.update(stamp=status["stamp"], paths=["space π.txt"])
            for scope in ("", temp + "/else"):
                result = mobile("gitgraph/worktree.py", "stage", payload, scope)
                self.assertIn("只读", result["error"])
                self.assertFalse(run_git("ls-files"))
            self.assertIn(
                "message", mobile("gitgraph/worktree.py", "stage", payload, temp)
            )
            self.assertTrue(run_git("ls-files"))

    @unittest.skipUnless(sys.platform.startswith("linux"), "Linux procfs")
    def test_remote_job_watch_and_probe_no_persistent_secret(self):
        discovery = mobile("tasks/agent.py", "capabilities", {})
        self.assertIn("bash", discovery["tools"])
        proc = next(
            p for p in mobile("tasks/agent.py", "list", {}) if p["pid"] == os.getpid()
        )
        self.assertEqual(
            mobile("tasks/agent.py", "watch", dict(items=[proc]))[0]["start"],
            proc["start"],
        )
        proc.update(watched=True, alive=True)

        def update(items):
            output = subprocess.check_output(
                [sys.executable, "-I", str(SHARED / "probe.py")],
                input=(json.dumps(items) + "\n").encode(),
                timeout=10,
            )
            result = json.loads(output.split(b"RA_METRICS ")[1])
            return json.loads(result["watchState"]), result["exits"]

        rows, exits = update([proc])
        self.assertFalse(exits)
        rows[0]["start"] -= 1
        rows, exits = update(rows)
        self.assertFalse(exits)
        rows, exits = update(rows)
        self.assertEqual(exits, [os.getpid()])
        self.assertFalse(update(rows)[1])
