"""A single, cancellable, latest-request-wins queue per server."""

import json
import queue
import shlex
import threading
import time
from pathlib import Path

from PySide6.QtCore import QObject, QTimer

from session import background, read_available

SOURCE = Path(__file__).with_name("reader.py").read_text(encoding="utf-8")
ERRORS = {
    "invalid": "请填写有效的远端目录。",
    "absent": "当前分支范围内没有匹配的提交。",
    "directory": "该远端目录不存在，请检查路径后重试。",
    "permission": "无法读取该目录或仓库，请检查访问权限和仓库配置。",
    "subfolder": "该目录下没有找到 Git 仓库。是否打开它所属的上级仓库？",
    "missing": "远端未找到 Git，请检查安装和 PATH。",
    "repository": "该目录下没有找到 Git 仓库，请选择包含 .git 的项目目录。",
    "large": "结果超过读取上限，请尝试较小的分支或提交。",
    "timeout": "Git 查询超时，请稍后重试。",
    "changed": "仓库引用已变化，请刷新后重试。",
    "read": "读取 Git 数据失败，请检查远端对象和权限。",
    "ssh": "无法执行查询，请检查 SSH 和远端 Python 3。",
}


def query(transport, request, cancel):
    command = shlex.join(["python3", "-I", "-c", SOURCE, json.dumps(request)])
    with transport.open_session(timeout=8) as channel:
        if cancel.is_set():
            return
        channel.set_combine_stderr(True)
        channel.settimeout(20)
        channel.exec_command(command)
        deadline = time.monotonic() + 22
        buf = bytearray()
        while not cancel.is_set():
            chunk = read_available(channel)
            buf.extend(chunk)
            if len(buf) > 4 * 1024 * 1024:
                return {"error": "large"}
            if time.monotonic() > deadline:
                return {"error": "timeout"}
            if channel.exit_status_ready() and not channel.recv_ready():
                break
            if not chunk:
                cancel.wait(0.04)
        if cancel.is_set():
            return
        for line in reversed(buf.splitlines()):
            if line.startswith(b"RA_GIT "):
                return json.loads(line[7:])
    return {"error": "ssh"}


def execute(transport, request, cancel, results):
    from paramiko import SSHException

    try:
        value = query(transport, request, cancel)
    except (EOFError, OSError, ValueError, SSHException):
        value = {"error": "ssh"}
    results.put(value)


class Reader(QObject):
    def __init__(self, parent, transport):
        super().__init__(parent)
        self.transport = transport
        self.results = queue.Queue(maxsize=1)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.poll)
        self.cancel = self.pending = self.callback = None
        self.stopped = False

    def request(self, request, callback):
        if self.stopped:
            return
        if self.cancel:
            self.cancel.set()
            self.pending = request, callback
            return
        self.cancel = threading.Event()
        self.callback = callback
        background(execute, self.transport, request, self.cancel, self.results)
        self.timer.start(45)

    def discard(self):
        if self.cancel:
            self.cancel.set()
        self.pending = self.callback = None

    def poll(self):
        try:
            value = self.results.get_nowait()
        except queue.Empty:
            return
        self.timer.stop()
        callback, self.callback, self.cancel = self.callback, None, None
        if self.pending:
            request, self.pending = self.pending, None
            self.request(*request)
        elif callback and value is not None:
            callback(value)

    def stop(self):
        self.stopped = True
        self.timer.stop()
        self.discard()
