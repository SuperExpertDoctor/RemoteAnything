"""Optional Linux integration. Run from the repo root with a disposable Conda environment."""

import sys
import subprocess
import tempfile
import os
import uuid
import time
import urllib.request
import shutil
from types import SimpleNamespace

sys.path.insert(0, "src")
from remote import start_command
from boards.worker import inspect_all, stop_owned, tmux
from boards.related import SOURCE

if __name__ == "__main__":
    if not shutil.which("tmux"):
        raise SystemExit("Requires tmux")
    owner = uuid.uuid4().hex

    def check_related(path, pid, managed):
        namespace = {}
        exec(SOURCE, namespace)
        dispatch = namespace["dispatch"]
        rows = dispatch(dict(action="scan", folder=path, owner=owner))["rows"]
        assert len(rows) == 1 and rows[0]["pid"] == pid, rows
        assert rows[0]["managed"] == managed, rows
        assert dispatch(dict(action="verify", folder=path, items=rows))

    def launch(path, env=os.environ["RA_TB_TEST_ENV"], runtime="tmux"):
        cfg = SimpleNamespace(
            env=env,
            conda=os.environ["CONDA_EXE"],
            logdir=path,
            remote=0,
            last_remote=0,
            reserved_remote=[],
            runtime=runtime,
        )
        return subprocess.Popen(
            start_command(cfg, owner),
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            shell=True,
            stdin=subprocess.PIPE,
        )

    with tempfile.TemporaryDirectory(prefix="ra-test-") as td:
        paths = [td + "/one 'x", td + "/two t"]
        for p in paths:
            os.mkdir(p)
        sessions = []
        try:
            for p in paths:
                sessions.append(launch(p))
            for proc in sessions:
                result = proc.communicate(timeout=98)[0]
                print(proc.returncode, result[-500:], flush=True)
                assert "RA_STARTED" in result
            details = inspect_all(paths, owner)
            check_related(paths[0], details[paths[0]]["pid"], True)
            assert len(details) == 2
            assert len(set(i["port"] for i in details.values())) == 2
            for info in details.values():
                with urllib.request.urlopen(
                    "http://127.0.0.1:%d/" % info["port"], timeout=5
                ) as res:
                    assert b"tensorboard" in res.read().lower()
            repeat = launch(paths[0]).communicate(timeout=24)[0]
            print("reuse", repeat[-240:])
            assert (
                "RA_STARTED" in repeat
                and inspect_all(paths, owner)[paths[0]]["pid"]
                == details[paths[0]]["pid"]
            )
            assert not stop_owned(paths[0], owner, dict(details[paths[0]], birth="0"))
            # Simulate a user ending TensorBoard with remain-on-exit enabled.
            # Only interact with the private pane just launched by this test.
            pane = details[paths[0]]["pane"]
            assert not tmux(
                "set-option", "-w", "-t", pane, "remain-on-exit", "on"
            ).returncode
            assert not tmux("send-keys", "-t", pane, "C-c").returncode
            for _ in range(80):
                if (
                    tmux(
                        "display-message", "-p", "-t", pane, "#{pane_dead}"
                    ).stdout.strip()
                    == "1"
                ):
                    break
                time.sleep(0.125)
            else:
                raise AssertionError("The ephemeral test pane did not stop")
            assert set(inspect_all(paths, owner)) == {paths[1]}
            recovered = launch(paths[0]).communicate(timeout=98)[0]
            assert "RA_STARTED" in recovered, recovered
            after = inspect_all(paths, owner)
            assert after[paths[0]]["pid"] != details[paths[0]]["pid"]
            for key in ("pid", "birth", "name", "pane", "port"):
                assert after[paths[1]][key] == details[paths[1]][key]
            print("DEAD PANE REPLACED")
            assert stop_owned(paths[0], owner, after[paths[0]])
            time.sleep(0.5)
            assert set(inspect_all(paths, owner)) == {paths[1]}
            print("TMUX INTEGRATION PASSED")
            # Run a channel-bound service with tmux installed and another session live.
            direct = launch(paths[0], runtime="direct")
            try:
                import select

                output = b""
                until = time.monotonic() + 60
                while b"RA_STARTED " not in output and time.monotonic() < until:
                    if select.select([direct.stdout], [], [], 1)[0]:
                        chunk = os.read(direct.stdout.fileno(), 8192)
                        if not chunk:
                            break
                        output += chunk
                assert b"RA_DIRECT" in output and b"RA_STARTED " in output, output
                pid = int(output.split(b"RA_CHILD ")[1].split()[0])
                port = int(output.split(b"RA_STARTED ")[1].split()[0])
                assert port != details[paths[1]]["port"]
                direct.stdin.write(".")
                direct.stdin.flush()
                for _ in range(90):
                    try:
                        with urllib.request.urlopen(
                            f"http://127.0.0.1:{port}/", timeout=2
                        ) as res:
                            assert b"tensorboard" in res.read().lower()
                        break
                    except OSError:
                        time.sleep(0.2)
                else:
                    raise AssertionError("Direct TensorBoard did not become ready")
                assert set(inspect_all(paths, owner)) == {paths[1]}
                existing = launch(paths[0]).communicate(timeout=20)[0]
                check_related(paths[0], pid, False)
                assert (
                    f"RA_EXTERNAL {port}" in existing and "RA_STARTED " not in existing
                )
            finally:
                direct.stdin.close()
                direct.wait(timeout=12)
            assert not os.path.exists(f"/proc/{pid}")
            assert set(inspect_all(paths, owner)) == {paths[1]}
            print("SSH DIRECT INTEGRATION PASSED")
        finally:
            for path, info in inspect_all(paths, owner).items():
                print("cleanup", info["name"], stop_owned(path, owner, info))
