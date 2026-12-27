"""Appended to boards/worker.py. The client owns one SSH channel per interactive link."""

import contextlib
import os
import select
import shutil
import signal
import subprocess
import sys
import time

if "prepare" not in globals():
    from boards.worker import (
        canonical,
        describe,
        inspect_all,
        listening,
        prepare,
        reserve_port,
        stop_owned,
    )


def mobile_environment(source, argv):
    folder, port, mode, owner, env, conda = argv
    if not env:
        return
    if env.startswith("-") or conda.startswith("-"):
        raise ValueError("请检查 Conda 环境名和路径。")
    tool = os.path.expanduser(conda) if conda else shutil.which("conda")
    if not tool:
        for name in (
            "~/miniconda3",
            "~/anaconda3",
            "~/miniforge3",
            "~/mambaforge",
            "/opt/conda",
            "/opt/miniconda3",
            "/opt/anaconda3",
        ):
            candidate = os.path.expanduser(name + "/bin/conda")
            if os.access(candidate, os.X_OK):
                tool = candidate
                break
    if tool and os.path.isdir(tool):
        tool = os.path.join(tool, "bin/conda")
    if not tool or not os.access(tool, os.X_OK):
        raise ValueError("找不到 Conda，请检查安装位置。")
    # Activate in a separate shell. No interpolation of user input into shell code.
    script = """
set -e
base=$("$1" info --base)
source "$base/etc/profile.d/conda.sh"
conda activate "$2"
test -x "$CONDA_PREFIX/bin/python"
exec "$CONDA_PREFIX/bin/python" -u -B -c "$3" "$4" "$5" "$6" "$7" '' ''
"""
    os.execv(
        "/bin/bash",
        [
            "bash",
            "-c",
            script,
            "ra",
            tool,
            os.path.expanduser(env),
            source,
            folder,
            port,
            mode,
            owner,
        ],
    )


def mobile_end(*_args):
    raise SystemExit(0)


def mobile_control(folder, port, mode, owner):
    """STOP is explicit. An EOF, timeout or SIGHUP only detaches a tmux link."""
    if mode not in ("direct", "tmux") or not owner or not 0 <= int(port) <= 65535:
        raise ValueError("启动方式或端口无效。")
    folder = canonical(folder)
    for sig in (signal.SIGHUP, signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, mobile_end)
    with open(os.devnull, "w") as sink, contextlib.redirect_stdout(sink):
        task = prepare(folder, port, "0", "", owner, mode)
    if task is None:
        raise ValueError("目录已有其他实例。请恢复原有模式或先停止原服务。")
    child = None
    stop_requested = False
    try:
        if mode == "direct":
            number, lock = reserve_port(port, "0", "")
            child = subprocess.Popen(
                [
                    sys.executable,
                    "-m",
                    "tensorboard.main",
                    "--host",
                    "127.0.0.1",
                    "--port",
                    str(number),
                    "--logdir",
                    folder,
                ],
                start_new_session=True,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            task.close()
            until = time.monotonic() + 75
            while True:
                info = describe(child.pid)
                if (
                    info
                    and info["path"] == folder
                    and info["port"] == number
                    and listening(info)
                ):
                    break
                if child.poll() is not None or time.monotonic() >= until:
                    raise ValueError(
                        "TensorBoard 启动失败，请检查 Python 环境和日志目录。"
                    )
                time.sleep(0.20)
        else:
            number = task["port"]
        print("RA_TB READY", number, flush=True)
        lease = time.monotonic() + 75
        verify = time.monotonic() + 8
        buf = b""
        while time.monotonic() < lease:
            if select.select([0], [], [], 0.7)[0]:
                data = os.read(0, 256)
                if not data:
                    return
                buf += data
                if len(buf) > 512:
                    return
                while b"\n" in buf:
                    msg, buf = buf.split(b"\n", 1)
                    if msg == b"PING":
                        lease = time.monotonic() + 75
                    elif msg == b"STOP":
                        stop_requested = True
                        if not child and not stop_owned(folder, owner, task):
                            raise ValueError("远端实例已变化，未停止其他进程。")
                        return
            if child and child.poll() is not None:
                raise ValueError("直连服务已退出。")
            if not child and time.monotonic() >= verify:
                current = inspect_all([folder], owner).get(folder)
                if not current or any(
                    current[k] != task[k] for k in ("pid", "birth", "pane", "port")
                ):
                    raise ValueError("tmux 实例已结束或更换，请重新启动。")
                verify = time.monotonic() + 8
    finally:
        if child:
            for sig in (signal.SIGHUP, signal.SIGINT, signal.SIGTERM):
                signal.signal(sig, signal.SIG_IGN)
            if child.poll() is None:
                try:
                    os.killpg(child.pid, signal.SIGTERM)
                    child.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    os.killpg(child.pid, signal.SIGKILL)
                    child.wait(timeout=2)
                except ProcessLookupError:
                    pass
        if stop_requested and sys.exc_info()[0] is None:
            print("RA_TB STOPPED", flush=True)


if __name__ == "__main__":
    try:
        mobile_environment(globals().get("ra_source", ""), sys.argv[1:])
        mobile_control(*sys.argv[1:5])
    except (SystemExit, Exception) as failure:
        if not isinstance(failure, SystemExit) or failure.code:
            print("RA_TB ERROR", " ".join(str(failure).split())[:180], flush=True)
            raise SystemExit(1)
