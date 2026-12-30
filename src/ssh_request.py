"""Bounded, one-shot SSH requests. Only fixed application code goes in argv."""

import json
import secrets
import shlex
import time
import threading

from session import close_ssh


class RemoteError(RuntimeError):
    pass


def run_request(
    transport,
    source,
    request,
    *,
    timeout=18,
    limit=4 << 20,
    password=None,
    cancelled=None,
):
    """Run a Python helper with JSON on stdin. Call from a worker thread.

    A sudo password is a single-use bytearray, never part of the request.
    Wait for sudo's private challenge; NOPASSWD must not feed a password to
    the program. Only the predefined process/port operations opt into this.
    """
    channel = watchdog = None
    try:
        body = json.dumps(request, ensure_ascii=True, allow_nan=False).encode() + b"\n"
        if len(body) > 256 * 1024:
            raise RemoteError("请求内容过长")
        nonce = secrets.token_hex(12)
        prompt = ("RA_AUTH_" + nonce).encode()
        ready = ("RA_READY_" + nonce).encode()
        end = ("RA_RESULT_" + nonce + " ").encode()
        driver = f"""
import json,sys
print({ready.decode()!r}, flush=True)
data=json.loads(sys.stdin.buffer.readline(262145))
try:
    out=dispatch(data)
    reply={{'ok':True,'data':out}}
except Exception as e:
    reply={{'ok':False,'error':str(e)[:2048] or type(e).__name__}}
print({end.decode()!r}+json.dumps(reply, ensure_ascii=True, allow_nan=False), flush=True)
"""
        elevated = password is not None
        if elevated:
            if request["action"] not in {"inspect", "end"}:
                raise RemoteError("此操作不支持 sudo")
            if (
                not isinstance(password, bytearray)
                or any(x in password for x in (0, 10, 13))
                or len(password) > 4096
            ):
                raise RemoteError("密码格式不正确")
        command = (
            "sudo -k -S -p " + prompt.decode() + " -- /usr/bin/python3"
            if elevated
            else "python3"
        )
        command += " -I -B -u -c " + shlex.quote(source + "\n" + driver)
        until = time.monotonic() + timeout
        if cancelled and cancelled.is_set():
            raise RemoteError("操作已取消")
        channel = transport.open_session(timeout=min(timeout, 8))
        channel.settimeout(min(timeout, 8))
        channel.set_combine_stderr(True)
        # Paramiko's exec acknowledgement is not covered by Channel.settimeout().
        remaining = until - time.monotonic()
        if remaining <= 0:
            raise RemoteError("远端操作超时，请刷新确认结果")
        watchdog = threading.Timer(remaining, close_ssh, args=(channel,))
        watchdog.daemon = True
        watchdog.start()
        channel.exec_command(command)
        buffer = bytearray()
        attempted = sent = False
        while True:
            if cancelled and cancelled.is_set():
                raise RemoteError("操作已取消")
            if time.monotonic() >= until:
                raise RemoteError("远端操作超时，请刷新确认结果")
            if channel.recv_ready():
                part = channel.recv(32768)
                if not part:
                    break
                buffer.extend(part)
                if len(buffer) > limit:
                    raise RemoteError("返回内容过大，请缩小范围")
                if not sent:
                    if ready in buffer:
                        sent = True
                        buffer.clear()
                        if cancelled and cancelled.is_set():
                            raise RemoteError("操作已取消")
                        channel.sendall(body)
                        channel.shutdown_write()
                    elif elevated and prompt in buffer:
                        if attempted or not password:
                            raise RemoteError("sudo 验证失败，操作已取消")
                        attempted = True
                        buffer.clear()
                        channel.sendall(bytes(password) + b"\n")
                        password[:] = b"\0" * len(password)
            elif channel.exit_status_ready() or channel.closed:
                break
            else:
                time.sleep(0.012)
        if not sent or end not in buffer:
            if elevated:
                raise RemoteError("sudo 授权失败，请检查密码和权限")
            raise RemoteError("远端助手未返回结果，请检查 Python 3 和 SSH 连接")
        value = json.loads(buffer.split(end, 1)[1].split(b"\n", 1)[0])
        if not value.get("ok"):
            raise RemoteError(value.get("error", "请求失败"))
        return value["data"]
    finally:
        if watchdog is not None:
            watchdog.cancel()
        if isinstance(password, bytearray):
            password[:] = b"\0" * len(password)
        if channel is not None:
            close_ssh(channel)
