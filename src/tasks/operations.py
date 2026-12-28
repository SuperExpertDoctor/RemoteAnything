"""Process operations. Local and SSH ownership are checked independently."""

import os
from pathlib import Path
import socket

from ssh_request import run_request

PROGRAM = Path(__file__).with_name("agent.py").read_text(encoding="utf-8")


def remote(
    transport, action, port=0, items=(), force=False, *, password=None, **options
):
    payload = dict(
        action=action,
        port=port,
        force=force,
        **options,
        items=[
            {
                k: r[k]
                for k in (
                    "pid",
                    "start",
                    "name",
                    "uid",
                    "token",
                    "mode",
                    "boot",
                    "receipt",
                )
                if k in r
            }
            for r in items
        ],
    )
    return run_request(transport, PROGRAM, payload, password=password)


def local_available(port):
    try:
        with socket.socket() as s:
            if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
                s.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            s.bind(("127.0.0.1", port))
            s.listen()
            return True
    except OSError:
        return False


def local_info(port):
    import psutil

    pids = {
        c.pid
        for c in psutil.net_connections(kind="tcp")
        if c.laddr.port == port and c.status == psutil.CONN_LISTEN
    }
    if not pids and local_available(port):
        return dict(name="空闲", free=True)
    result = dict(
        name="多个进程共享" if len(pids) > 1 else "占用或无权限",
        suggest=next((p for p in range(16006, 16134) if local_available(p)), None),
    )
    if len(pids) == 1 and None not in pids:
        pid = pids.pop()
        result["pid"] = pid
        try:
            p = psutil.Process(pid)
            result.update(name=p.name(), start=p.create_time(), user=p.username())
            result["cwd"] = p.cwd()
        except psutil.Error:
            pass
    return result


def release_local(port, old):
    import psutil

    now = local_info(port)
    pid = now.get("pid")
    if (
        not pid
        or pid in (1, os.getpid())
        or now.get("start") != old.get("start")
        or pid != old["pid"]
    ):
        raise ValueError("端口或进程已变化，已取消")
    p = psutil.Process(pid)
    if (
        p.create_time() != old.get("start")
        or p.username() != psutil.Process().username()
    ):
        raise ValueError("无法管理此进程")
    p.terminate()
    try:
        p.wait(timeout=1.8)
    except psutil.TimeoutExpired:
        raise ValueError("已请求结束本地进程 · 仍在运行") from None
    if not local_info(port).get("free"):
        raise ValueError("端口未释放，请重新检测")
    return ["已请求结束本地进程"]
