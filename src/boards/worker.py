"""Linux helper executed over SSH. No script or state file is installed on the host."""

import hashlib
import importlib.util
import json
import os
import shlex
import shutil
import socket
import subprocess
import sys
import time
from pathlib import Path


def canonical(path):
    return os.path.realpath(
        os.path.join(os.path.expanduser("~"), os.path.expanduser(path))
    )


def session_name(path, owner):
    key = hashlib.sha256((owner + "\0" + canonical(path)).encode()).hexdigest()
    return "ra-tb-" + key[:20]


def tmux(*args):
    return subprocess.run(
        ["tmux", *args],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        timeout=5,
        encoding="utf8",
        errors="replace",
    )


def panes():
    if not shutil.which("tmux"):
        return {}
    data = tmux("list-panes", "-a", "-F", "#{session_name} #{pane_id} #{pane_pid}")
    found = {}
    for line in data.stdout.splitlines():
        if line.startswith("ra-tb-"):
            name, pane, pid = line.rsplit(" ", 2)
            if pid.isdigit():
                found.setdefault(name, []).append((pane, int(pid)))
    return found


def flag(argv, key, default=""):
    for i, token in enumerate(argv):
        if token == key and i + 1 < len(argv):
            return argv[i + 1]
        if token.startswith(key + "="):
            return token[len(key) + 1 :]
    return default


def describe(pid):
    # Ignore unrelated processes, including TensorBoard's data server and other users.
    root = Path("/proc") / str(pid)
    try:
        if root.stat().st_uid != os.getuid():
            return
        with (root / "cmdline").open("rb") as fh:
            args = os.fsdecode(fh.read(65536)).rstrip("\0").split("\0")
        if not any(
            os.path.basename(a) in ("tensorboard", "tensorboard.main") for a in args[:5]
        ):
            return
        folder = flag(args, "--logdir")
        if not folder:
            return
        path = os.path.realpath(
            os.path.join(os.readlink(root / "cwd"), os.path.expanduser(folder))
        )
        stat = (root / "stat").read_text(errors="replace").rsplit(")", 1)[1].split()
        age = max(
            0,
            int(
                float(Path("/proc/uptime").read_text().split()[0])
                - int(stat[19]) / os.sysconf("SC_CLK_TCK")
            ),
        )
        return dict(
            path=path,
            pid=int(pid),
            birth=stat[19],
            age=age,
            port=int(flag(args, "--port", "6006")),
            host=flag(args, "--host"),
        )
    except (OSError, ValueError, IndexError):
        return


def listening(info):
    # A recycled port on a different process must never become a recovered tunnel.
    fd = Path("/proc") / str(info["pid"]) / "fd"
    try:
        sockets = set()
        for f in fd.iterdir():
            try:
                target = os.readlink(f)
                if target.startswith("socket:["):
                    sockets.add(target[8:-1])
            except OSError:
                continue
        with open("/proc/net/tcp") as table:
            for line in table:
                row = line.split()
                if (
                    len(row) > 9
                    and row[3] == "0A"
                    and row[9] in sockets
                    and row[1] == "0100007F:%04X" % info["port"]
                ):
                    return True
    except OSError:
        pass
    return False


def owned(path, owner, sessions):
    name = session_name(path, owner)
    items = sessions.get(name, [])
    if len(items) != 1:
        return
    pane, pid = items[0]
    info = describe(pid)
    if (
        info
        and info["path"] == canonical(path)
        and info["host"] == "127.0.0.1"
        and 0 < info["port"] < 65536
    ):
        return dict(info, pane=pane, name=name)


def inspect_all(paths, owner):
    sessions = panes()
    result = {}
    for path in paths:
        info = owned(path, owner, sessions)
        if info and listening(info):
            result[path] = info
    return result


def stop_owned(path, owner, expected):
    info = owned(path, owner, panes())
    if not info:
        return session_name(path, owner) not in panes()
    if any(
        info[k] != expected.get(k) for k in ("name", "birth", "pid", "port", "pane")
    ):
        return False
    # Use the exact pane id rather than a prefix or a process-name match.
    return tmux("kill-pane", "-t", info["pane"]).returncode == 0


def prepare(folder, port, last, reserved, owner):
    path = canonical(folder)
    if not os.path.isdir(path) or not os.access(path, os.R_OK | os.X_OK):
        sys.exit("无法读取日志目录，请检查远端路径和权限。")
    name = session_name(path, owner)
    guard = socket.socket(socket.AF_UNIX)
    try:
        guard.bind("\0RemoteAnything.dir." + hashlib.sha256(path.encode()).hexdigest())
    except OSError:
        sys.exit("此日志目录正在启动，请稍后刷新。")
    sessions = panes()
    info = owned(path, owner, sessions)
    if info:
        if int(port) and int(port) != info["port"]:
            sys.exit("已有托管实例，请先恢复或停止后再修改远端端口。")
        if not listening(info):
            sys.exit("已有同目录进程尚未就绪，请稍后刷新。")
        return info
    if name in sessions:
        sys.exit("同名 tmux 会话身份不匹配，未接管或关闭该会话。")
    for pid in os.listdir("/proc"):
        if not pid.isdigit():
            continue
        other = describe(pid)
        if other and other["path"] == path:
            # Never assume ownership of a manually launched or another client's service.
            print("RA_EXTERNAL", other["port"], flush=True)
            return None
    if importlib.util.find_spec("tensorboard") is None:
        sys.exit("该 Conda 环境缺少 TensorBoard，请切换环境或安装 tensorboard。")
    if not shutil.which("tmux"):
        # Preserve compatibility with the original channel-bound supervisor.
        return guard
    manual = int(port)
    blocked = set(int(v) for v in reserved.split(",") if v)
    ports = (
        [manual]
        if manual
        else ([int(last)] if int(last) else []) + list(range(6006, 6134)) + [0]
    )
    for candidate in dict.fromkeys(ports):
        if not manual and candidate in blocked:
            continue
        lock = socket.socket(socket.AF_UNIX)
        try:
            with socket.socket() as sock:
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                sock.bind(("127.0.0.1", candidate))
                sock.listen()
                number = sock.getsockname()[1]
                lock.bind("\0RemoteAnything.tensorboard." + str(number))
                break
        except OSError:
            lock.close()
            if manual:
                sys.exit("无法监听远端端口 " + port + "，请更换端口或选择仅转发。")
    else:
        sys.exit("远端没有可用端口")
    argv = [
        sys.executable,
        "-m",
        "tensorboard.main",
        "--host",
        "127.0.0.1",
        "--port",
        str(number),
        "--logdir",
        path,
    ]
    # Use a fresh environment for every tmux pane, even if the user's tmux
    # server was started from a different Conda environment.
    cmd = "exec " + " ".join(shlex.quote(a) for a in argv)
    flags = []
    for var in (
        "PATH",
        "CONDA_PREFIX",
        "CONDA_DEFAULT_ENV",
        "LD_LIBRARY_PATH",
        "PYTHONPATH",
    ):
        flags.extend(["-e", var + "=" + os.environ.get(var, "")])
    result = tmux(
        "new-session", "-d", "-s", name, "-c", os.path.expanduser("~"), *flags, cmd
    )
    if result.returncode:
        sys.exit("tmux 启动失败：" + result.stderr.strip()[:240])
    # Announce identity immediately so cancellation can target just this pane.
    for _ in range(60):
        sessions = panes()
        info = owned(path, owner, sessions)
        if info and info["port"] == number:
            print("RA_MANAGED " + json.dumps(info), flush=True)
            deadline = time.monotonic() + 75
            while time.monotonic() < deadline:
                if not describe(info["pid"]):
                    sys.exit("TensorBoard 进程已退出，请检查环境依赖和日志目录。")
                if listening(info):
                    return info
                time.sleep(0.25)
            stop_owned(path, owner, info)
            sys.exit("TensorBoard 启动超时，未检测到监听端口。")
        if name not in sessions:
            break
        time.sleep(0.05)
    sys.exit("tmux 中的 TensorBoard 启动失败，请检查环境依赖。")
