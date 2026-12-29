"""Opt-in Linux lifecycle check with a real Conda env via RA_TB_TEST_ENV."""

import json
import os
from pathlib import Path
import sys
import subprocess
import tempfile
import time
import shutil
import uuid
import urllib.request

sys.path.insert(0, "src")
from boards.worker import inspect_all, stop_owned  # noqa: E402

program = "\n".join(
    Path("src", x).read_text("utf8")
    for x in ["boards/worker.py", "mobile/shared/mobile_board.py"]
)


def check(folder):
    owner = "qa-" + uuid.uuid4().hex
    jobs = []

    def connect(mode, port=0, expect=True):
        argv = [
            "python3",
            "-I",
            "-u",
            "-c",
            "import sys;ra_source=sys.argv.pop(1);exec(ra_source)",
            program,
            folder,
            str(port),
            mode,
            owner,
            os.environ["RA_TB_TEST_ENV"],
            os.environ.get("CONDA_EXE", ""),
        ]
        p = subprocess.Popen(
            argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, encoding="utf8"
        )
        jobs.append(p)
        text = p.stdout.readline().strip()
        if mode.startswith("scan"):
            assert text.startswith("RA_FOUND "), text
            assert p.wait(timeout=5) == 0
            return json.loads(text.split(" ", 1)[1])
        print(mode.split(":")[0], text, flush=True)
        if not expect:
            assert text.startswith("RA_TB ERROR") and p.wait(timeout=5) != 0
            return
        assert text.startswith("RA_TB READY "), text
        number = int(text.split()[-1])
        with urllib.request.urlopen(f"http://127.0.0.1:{number}/", timeout=8) as result:
            assert result.status == 200
        return p, number

    def stop(p):
        p.stdin.write("PING\nST")
        p.stdin.flush()
        time.sleep(0.15)
        output = p.communicate("OP\n", timeout=15)[0]
        assert p.returncode == 0 and "RA_TB STOPPED" in output, output

    try:
        p, chosen = connect("tmux")
        p.communicate(timeout=10)  # unexpected EOF detaches
        row = inspect_all([folder], owner)[folder]
        assert row["port"] == chosen
        assert connect("scan-tmux") == []
        assert connect("scan")[0]["pid"] == row["pid"]
        connect("direct", chosen, expect=False)
        p, reused = connect("tmux")
        assert (
            reused == chosen
            and row["pid"] == inspect_all([folder], owner)[folder]["pid"]
        )
        stop(p)
        assert not inspect_all([folder], owner)
        p, direct = connect("direct", chosen)
        assert direct == chosen
        (item,) = connect("scan")
        assert item["port"] == direct
        mode = f"reuse:{item['pid']}:{item['identity']}"
        connect(mode + "1", direct, expect=False)
        link, reused = connect(mode, direct)
        assert reused == direct
        stop(link)
        assert connect("scan") == [item]  # detaching a borrowed link never kills it
        stop(p)
        connect(mode, direct, expect=False)
        assert connect("scan") == []
        p, repeated = connect("direct", chosen)
        p.communicate(timeout=10)
        assert p.returncode == 0
        print("detach / reattach / explicit stop / direct / close passed")
    finally:
        for p in jobs:
            if p.poll() is None:
                p.communicate(timeout=90)
        for old in inspect_all([folder], owner).values():
            assert stop_owned(folder, owner, old)


if __name__ == "__main__":
    if not shutil.which("tmux"):
        raise SystemExit("requires tmux")
    with tempfile.TemporaryDirectory(prefix="ra-mobile-tb-") as root:
        folder = Path(root) / "session ' A"
        folder.mkdir()
        check(str(folder))
