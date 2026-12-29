"""Cancellable SSH event reads. Run Reader.read on a single background worker."""

import base64
import json
import zlib
import posixpath
import shlex
import threading
import time
from pathlib import Path

import paramiko

from . import events

# Only the packaged helper is code. Paths, tags and all event content stay on
# the JSON data channel. Keep the command below Windows' 32K launcher limit.
_HELPER = Path(__file__).with_name("events.py").read_bytes()
SOURCE = (
    "import base64,zlib\n"
    "exec(compile(zlib.decompress(base64.b64decode("
    + repr(base64.b64encode(zlib.compress(_HELPER)))
    + ")), 'events.py', 'exec'))"
)
COMMAND = shlex.join(["python3", "-I", "-u", "-c", SOURCE])
QUERY_TIMEOUT = 25
ERRORS = {
    "invalid": "日志路径无效。",
    "missing": "找不到日志目录或事件文件。",
    "permission": "无权读取日志目录或事件文件。",
    "read": "读取事件文件失败。",
    "large": "事件读取结果超过上限。",
    "remote": "远端采集不可用，请检查 SSH 和远端 Python 3。",
}


class RemoteUnavailable(RuntimeError):
    """Ask before switching to SFTP, which transfers raw event data."""


class _SFTP:
    def __init__(self, client):
        self.client = client

    def resolve(self, path):
        if path == "~" or path.startswith("~/"):
            return posixpath.join(self.client.normalize("."), path[1:].lstrip("/"))
        return path

    def stat(self, path):
        return self.client.stat(path)

    def entries(self, path):
        for attr in self.client.listdir_iter(path, read_aheads=8):
            yield attr.filename, attr

    def open(self, path):
        # Buffer adjacent TFRecords locally, avoiding round trips for each scalar.
        return self.client.open(path, "rb", bufsize=32768)


def _remote(channel, request):
    line = json.dumps(request, separators=(",", ":")).encode("ascii") + b"\n"
    if len(line) > events.MAX_REQUEST:
        raise ValueError(ERRORS["large"])
    channel.set_combine_stderr(True)
    channel.exec_command(COMMAND)
    channel.sendall(line)
    channel.shutdown_write()
    deadline = time.monotonic() + 18
    buffer = bytearray()
    received = 0
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError()
        channel.settimeout(remaining)
        data = channel.recv(65536)
        if not data:
            raise EOFError()
        received += len(data)
        if received > events.MAX_RESPONSE + 65536:
            raise ValueError(ERRORS["large"])
        start = len(buffer)
        buffer.extend(data)
        if b"\n" in data:
            while True:
                end = buffer.find(b"\n", start)
                if end < 0:
                    break
                if buffer.startswith(events.PREFIX):
                    return json.loads(buffer[len(events.PREFIX) : end])
                del buffer[: end + 1]
                start = 0


class Reader:
    """One cursor per source. No channel is held between polls.

    A completed read yields only new points. Apply resets and purges before
    merging the points, and persist state with the corresponding point cache.
    Close permanently cancels the reader, leaving its SSH transport intact.
    """

    def __init__(self, path, recursive=True, mode="auto"):
        self.path = str(path)
        self.recursive = recursive
        self.mode = mode
        self.state = {}
        self.files = 0
        self.runs = []
        self.stats = {}
        self.backlog = False
        self.resets = set()
        self.purges = {}
        self.backend = ""
        self.rich = []
        self._closed = threading.Event()
        self._channel = None

    def close(self):
        self._closed.set()
        channel = self._channel
        if channel is not None:
            channel.close()

    def _check(self):
        if self._closed.is_set():
            raise InterruptedError("事件读取已停止。")

    def _query(self, transport, mode, media=None):
        self._check()
        request = {"path": self.path, "recursive": self.recursive}
        if media is not None:
            request["media"] = media
        else:
            request.update(rich=True, state=self.state)
        channel = transport.open_session(timeout=8)
        # Paramiko's socket timeout does not cover the server's acknowledgement
        # of an exec/subsystem request. Close only our channel on a stalled query.
        expired = threading.Event()

        def expire():
            expired.set()
            channel.close()

        timer = threading.Timer(QUERY_TIMEOUT, expire)
        timer.daemon = True
        try:
            self._channel = channel
            self._check()
            timer.start()
            channel.settimeout(12)
            if mode == "sftp":
                channel.invoke_subsystem("sftp")
                with paramiko.SFTPClient(channel) as client:
                    return events.query(request, _SFTP(client), byte_limit=1024 * 1024)
            return _remote(channel, request)
        except (EOFError, OSError, paramiko.SSHException) as exc:
            self._check()
            if expired.is_set() or isinstance(exc, TimeoutError):
                raise TimeoutError() from exc
            if mode == "sftp":
                raise
            active = getattr(transport, "is_active", None)
            if mode == "auto" and (not active or active()):
                raise RemoteUnavailable(ERRORS["remote"]) from exc
            raise RuntimeError(ERRORS["remote"]) from exc
        finally:
            timer.cancel()
            self._channel = None
            channel.close()

    def media(self, transport, locator):
        if not 0 < locator["bytes"] <= events.MEDIA_LIMIT:
            raise ValueError("媒体超过预览大小限制")
        reply = self._query(transport, self.mode, locator)
        if "error" in reply:
            raise ValueError(ERRORS.get(reply["error"], ERRORS["read"]))
        value = base64.b64decode(reply["data"], validate=True)
        if len(value) != locator["bytes"] or len(value) > events.MEDIA_LIMIT:
            raise ValueError(ERRORS["read"])
        return value

    def read(self, transport):
        mode = self.mode
        if mode not in ("auto", "remote", "sftp"):
            raise ValueError("unknown event reader mode")
        try:
            reply = self._query(transport, mode)
        except TimeoutError as exc:
            raise TimeoutError("事件读取超时。") from exc
        self._check()
        if "error" in reply:
            raise ValueError(ERRORS.get(reply["error"], ERRORS["read"]))
        result = {
            run: {
                tag: [
                    (int(step), float(wall), float(value))
                    for step, wall, value in points
                ]
                for tag, points in tags.items()
            }
            for run, tags in reply["points"].items()
        }
        self.rich = reply.get("rich", [])
        self.files = reply["files"]
        self.runs = reply["runs"]
        self.stats = reply["stats"]
        self.resets = set(reply["resets"])
        self.purges = reply["purges"]
        self.backlog = reply["backlog"]
        self.backend = "sftp" if mode == "sftp" else "remote"
        self.state = reply["state"]
        return result
