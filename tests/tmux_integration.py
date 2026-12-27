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
from boards.worker import inspect_all, stop_owned

if __name__ == "__main__":
    if not shutil.which("tmux"):
        raise SystemExit("Requires tmux")
    owner = uuid.uuid4().hex

    def launch(path, env=os.environ["RA_TB_TEST_ENV"]):
        cfg = SimpleNamespace(
            env=env,
            conda=os.environ["CONDA_EXE"],
            logdir=path,
            remote=0,
            last_remote=0,
            reserved_remote=[],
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
            assert stop_owned(paths[0], owner, details[paths[0]])
            time.sleep(0.5)
            assert set(inspect_all(paths, owner)) == {paths[1]}
            print("TMUX INTEGRATION PASSED")
        finally:
            for path, info in inspect_all(paths, owner).items():
                print("cleanup", info["name"], stop_owned(path, owner, info))
