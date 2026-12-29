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
    paths = (file,) if isinstance(file, str) else file
    program = "__name__='ra'\n" + "\n".join(
        (ROOT / path).read_text(encoding="utf-8") for path in paths
    )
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
                "artifacts.py",
                "mobile_rpc.py",
                "agent.py",
                "related_agent.py",
                "worker.py",
                "reader.py",
                "worktree.py",
                "events.py",
            ):
                self.assertIn(asset, recipe)

    @unittest.skipUnless(sys.platform.startswith("linux"), "Linux SSH filesystem")
    def test_archive_confines_paths_and_rejects_replaced_weight_chunks(self):
        script = "mobile/shared/artifacts.py"
        with tempfile.TemporaryDirectory(prefix="ra-mobile-") as temp:
            src = Path(temp) / "experiment"
            run = src / "seed_5"
            run.mkdir(parents=True)
            other = src / "unselected"
            other.mkdir()
            (other / "other.pth").write_bytes(b"x")
            foreign = Path(temp) / "outside.pt"
            foreign.write_bytes(b"outside")
            (run / "alias.pt").symlink_to(foreign)
            (run / "escape").symlink_to(temp, target_is_directory=True)
            (run / "config.json").write_text(
                json.dumps({"lr": 0.03, "seed": 5, "auth": {"apiToken": "PRIVATE"}})
            )
            (run / "hparams.yaml").write_text(
                "model:\n  width: 42\nprivate:\n  item: PRIVATE\n"
                "'api key':\n  value: PRIVATE\npassword: |\n  x: PRIVATE\n",
                encoding="utf-8",
            )
            (run / "unrelated.json").write_text('{"ignore": "PRIVATE"}')
            weight = run / "best.pt"
            content = b"x" * 1048576 + b"tail"
            weight.write_bytes(content)
            request = dict(path=str(src), runs=["seed_5"])
            scan = mobile(script, "scan", request)
            (entry,) = scan["weights"]
            self.assertEqual(entry["name"], "seed_5/best.pt")
            self.assertEqual(entry["size"], len(content))
            self.assertNotIn("PRIVATE", json.dumps(scan))
            self.assertEqual(len(scan["configs"]), 2)
            self.assertIn("model.width", json.dumps(scan["configs"]))
            self.assertIn('"lr": 0.03', json.dumps(scan["configs"]))
            self.assertTrue(scan["limited"])
            args = dict(request, name=entry["name"], stamp=entry["stamp"], offset=0)
            alias = Path(temp) / "alias"
            alias.symlink_to(src, target_is_directory=True)
            redirect = dict(args, path=str(alias / "seed_5"), name="best.pt")
            self.assertIn("error", mobile(script, "scan", redirect))
            self.assertIn("error", mobile(script, "part", redirect))
            part1 = mobile(script, "part", args)
            part2 = mobile(script, "part", dict(args, offset=1048576))
            self.assertEqual(
                base64.b64decode(part1["chunk"]) + base64.b64decode(part2["chunk"]),
                content,
            )
            for name in [
                "../outside.pt",
                "seed_5/alias.pt",
                "seed_5/escape/outside.pt",
                str(foreign),
                "seed_5/config.json",
            ]:
                self.assertIn("error", mobile(script, "part", dict(args, name=name)))
            self.assertIn("error", mobile(script, "part", dict(args, offset=1)))
            self.assertIn("error", mobile(script, "delete", args))
            self.assertEqual(weight.read_bytes(), content)
            weight.unlink()
            weight.write_bytes(b"new")
            self.assertIn("error", mobile(script, "part", args))

    @unittest.skipUnless(sys.platform.startswith("linux"), "Linux SSH filesystem")
    def test_archive_limits_config_bytes_and_never_reads_pipes(self):
        with tempfile.TemporaryDirectory(prefix="ra-mobile-") as temp:
            root = Path(temp)
            os.mkfifo(root / "config.json")
            (root / "hparams.json").write_bytes(b"x" * 65537)
            result = mobile("mobile/shared/artifacts.py", "scan", dict(path=temp))
            self.assertTrue(result["limited"])
            self.assertFalse(result["configs"])
            self.assertFalse(result["weights"])

    @unittest.skipUnless(sys.platform.startswith("linux"), "Linux /proc required")
    def test_related_process_requires_an_exact_writable_log_and_live_identity(self):
        parts = ("boards/worker.py", "tasks/agent.py", "boards/related_agent.py")
        with tempfile.TemporaryDirectory(prefix="ra-scan-") as root:
            handle = Path(root) / "events.out.tfevents.mobile"
            handle.touch()
            writer = subprocess.Popen(
                [
                    sys.executable,
                    "-c",
                    "import sys,time; f=open(sys.argv[1],'ab'); print('ok',flush=True); time.sleep(60)",
                    str(handle),
                ],
                stdout=subprocess.PIPE,
            )
            with writer:
                try:
                    self.assertEqual(writer.stdout.readline().strip(), b"ok")
                    rows = mobile(parts, "scan", {"folder": root})["rows"]
                    (item,) = [r for r in rows if r["pid"] == writer.pid]
                    self.assertEqual(item["kind"], "writer")
                    self.assertTrue(all(isinstance(v, str) for v in item["directory"]))
                    # An outdated/inexact directory identity cannot stop the child.
                    old = dict(item, directory=["0", "0"])
                    response = mobile(
                        parts, "stop", dict(folder=root, force=False, items=[old])
                    )
                    self.assertIn("已跳过", response[0]["state"])
                    self.assertIsNone(writer.poll())
                    response = mobile(
                        parts, "stop", dict(folder=root, force=False, items=[item])
                    )
                    self.assertEqual(writer.wait(timeout=4), -15)
                    self.assertIn(response[0]["state"], ("已退出", "仍在运行"))
                finally:
                    if writer.poll() is None:
                        writer.terminate()
            self.assertFalse(mobile(parts, "scan", {"folder": root})["rows"])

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
