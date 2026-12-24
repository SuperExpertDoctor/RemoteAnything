"""Two-pane SSH file manager. Remote operations never run on the GUI thread."""

import os
import posixpath
import queue
import re
import stat
import threading
import time
from pathlib import Path

import paramiko
from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QAbstractItemView,
    QFileDialog,
    QFrame,
    QHeaderView,
    QInputDialog,
    QLineEdit,
    QMessageBox,
    QProgressBar,
    QSplitter,
    QTreeWidget,
    QTreeWidgetItem,
)

from session import background
from visual import BLUE, GRAY, INK, button, frame, icon, label, layout


def fmt_size(n):
    for unit in ["B", "KiB", "MiB", "GiB", "TiB"]:
        if n < 1024 or unit == "TiB":
            return f"{n:.1f} {unit}" if unit != "B" else f"{n} B"
        n /= 1024


def sftp(transport):
    channel = transport.open_session(timeout=12)
    channel.settimeout(30)
    try:
        channel.invoke_subsystem("sftp")
        return paramiko.SFTPClient(channel)
    except Exception:
        channel.close()
        raise


def safe_name(name):
    if (
        not name
        or name in (".", "..")
        or any(c in name for c in "/\\\0:\r\n")
        or (
            os.name == "nt"
            and (
                os.path.isreserved(name)
                if hasattr(os.path, "isreserved")
                else name.endswith((" ", "."))
            )
        )
    ):
        raise ValueError("文件名在本机不可用。")
    if os.name == "nt" and (
        re.match(r"^(con|prn|aux|nul|com[0-9]|lpt[0-9])(\.|$)", name, re.I)
        or any(c in name for c in '<>"|?*')
    ):
        raise ValueError("不支持此 Windows 文件名。")
    return name


def limited(items):
    for index, item in enumerate(items):
        if index >= 20000:
            raise ValueError("目录超过两万项，请在地址栏输入子目录或用终端操作。")
        yield item


def children(client, path):
    if client is not None:
        path = client.normalize(path)
        items = [
            (a.filename, a.st_mode, a.st_size or 0, a.st_mtime or 0)
            for a in limited(client.listdir_iter(path, read_aheads=12))
        ]
    else:
        path = os.path.realpath(os.path.expanduser(path))
        items = []
        with os.scandir(path) as entries:
            for item in limited(entries):
                try:
                    a = item.stat(follow_symlinks=False)
                    if getattr(item, "is_junction", lambda: False)():
                        continue
                    items.append((item.name, a.st_mode, a.st_size, a.st_mtime))
                except OSError:
                    continue
    return path, sorted(
        items, key=lambda x: (not stat.S_ISDIR(x[1] or 0), x[0].casefold())
    )


def copy_batch(client, upload, source, destination, names, stop, report):
    """Create only new files and directories. An existing destination is never opened for writing."""
    src, dst = (None, client) if upload else (client, None)
    sj, dj = (
        (os.path.join, posixpath.join) if upload else (posixpath.join, os.path.join)
    )
    plan = []
    total = 0

    def check():
        if stop.is_set():
            raise InterruptedError("已取消，已完成的文件会保留。")

    def visit(s, d, name):
        nonlocal total
        check()
        if len(plan) >= 50000:
            raise ValueError("单次最多传输五万项，请分批选择。")
        safe_name(name)
        a = sj(s, name)
        b = dj(d, name)
        attr = src.lstat(a) if src else os.lstat(a)
        if not src and getattr(os.path, "isjunction", lambda x: False)(a):
            raise ValueError("不支持传输目录联接。")
        if stat.S_ISDIR(attr.st_mode):
            plan.append((a, b, None))
            if src:
                for child in [
                    it.filename for it in limited(src.listdir_iter(a, read_aheads=12))
                ]:
                    visit(a, b, child)
            else:
                with os.scandir(a) as children_iter:
                    for child in children_iter:
                        visit(a, b, child.name)
        elif stat.S_ISREG(attr.st_mode):
            plan.append((a, b, attr.st_size))
            total += attr.st_size
        else:
            raise ValueError("仅支持普通文件和目录，不能复制链接或设备。")

    for name in names:
        visit(source, destination, name)
    done = 0
    last = 0
    for a, b, size in plan:
        check()
        if size is None:
            (dst.mkdir if dst else os.mkdir)(b)
            continue
        inp = src.open(a, "rb") if src else open(a, "rb")
        with inp:
            try:
                out = dst.open(b, "wx") if dst else open(b, "xb")
            except OSError as exc:
                raise OSError(f"无法新建 {b}，请检查重名或写入权限。") from exc
            try:
                with out:
                    if dst:
                        out.set_pipelined(True)
                    if src and size:
                        inp.prefetch(size, max_concurrent_requests=24)
                    remaining = size
                    while remaining:
                        check()
                        chunk = inp.read(min(256 * 1024, remaining))
                        if not chunk:
                            raise IOError("源文件在传输时变短。")
                        out.write(chunk)
                        remaining -= len(chunk)
                        done += len(chunk)
                        if time.monotonic() - last > 0.15:
                            report(done, total, os.path.basename(a))
                            last = time.monotonic()
                actual = dst.stat(b).st_size if dst else os.path.getsize(b)
                if actual != size:
                    raise IOError("目标文件长度不符")
            except Exception:
                try:
                    (dst.remove if dst else os.remove)(b)
                except OSError:
                    pass
                raise
    report(done, total, "完成")
    return len([p for p in plan if p[-1] is not None])


class Pane(QFrame):
    directoryChanged = Signal(str)

    def __init__(self, transport, compact=False):
        super().__init__()
        self.setObjectName("card")
        self.transport = transport
        self.remote = transport is not None
        self.path = ""
        self.compact = compact
        self.seq = 0
        self.jobs = queue.Queue(maxsize=16)
        self.listing = queue.Queue(maxsize=2)
        self.dead = threading.Event()
        box = layout(self, True, 12, 8)
        head = frame(box, gap=3)
        label(head, "远端目录" if self.remote else "本地电脑", 15, INK, 650, 1)
        if not self.remote:
            button(head, "", self.choose_folder, "icon", "folder", "选择磁盘或目录")
        button(head, "", self.up, "icon", "up", "上一级")
        if not compact:
            button(head, "", self.mkdir, "icon", "add", "新建文件夹")
        button(head, "", self.refresh, "icon", "refresh", "刷新")
        self.address = QLineEdit()
        self.address.setPlaceholderText("输入路径后回车")
        self.address.returnPressed.connect(lambda: self.load(self.address.text()))
        box.addWidget(self.address)
        self.tree = QTreeWidget()
        self.tree.setRootIsDecorated(False)
        self.tree.setAlternatingRowColors(True)
        self.tree.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.tree.setHeaderLabels(["名称", "大小", "修改时间"])
        self.tree.header().setSectionResizeMode(0, QHeaderView.Stretch)
        self.tree.header().setStretchLastSection(False)
        self.tree.setColumnWidth(1, 83)
        self.tree.setColumnWidth(2, 120)
        self.tree.itemDoubleClicked.connect(self.enter)
        self.tree.itemSelectionChanged.connect(self.summary)
        box.addWidget(self.tree, 1)
        self.status = label(box, "正在读取…", 12, GRAY, wrap=True)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.poll)
        self.timer.start(100)
        background(self.worker)
        self.load("." if self.remote else str(Path.home()))

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self.tree.setColumnHidden(2, self.width() < 485)
        self.tree.setColumnHidden(1, self.width() < 300)

    def stop(self):
        self.timer.stop()
        self.dead.set()
        if not self.jobs.full():
            self.jobs.put_nowait(None)

    def publish(self, item):
        if self.listing.full():
            try:
                self.listing.get_nowait()
            except queue.Empty:
                pass
        self.listing.put_nowait(item)

    def worker(self):
        while not self.dead.is_set():
            task = self.jobs.get()
            if task is None:
                break
            seq, path, newdir = task
            if seq != self.seq and not newdir:
                continue
            c = None
            try:
                if self.remote:
                    c = sftp(self.transport)
                if newdir:
                    if c:
                        c.mkdir(posixpath.join(path, newdir))
                    else:
                        os.mkdir(os.path.join(path, newdir))
                self.publish((seq, children(c, path), None))
            except Exception as exc:
                self.publish(
                    (seq, None, str(exc) or "无法读取目录，请检查 SFTP 权限。")
                )
            finally:
                if c:
                    try:
                        c.close()
                    except Exception:
                        pass

    def load(self, path, newdir=None):
        if not path or self.dead.is_set():
            return
        if self.remote and path.startswith("~/"):
            path = path[2:] or "."
        elif (
            self.path
            and not path.startswith("/")
            and self.remote
            and path not in (".", "~")
        ):
            path = posixpath.join(self.path, path)
        if self.remote and path == "~":
            path = "."
        if self.jobs.full():
            self.status.setText("目录请求较多，请稍后刷新")
            return
        self.seq += 1
        self.tree.clear()
        self.tree.setEnabled(False)
        self.status.setText("读取中…")
        self.jobs.put((self.seq, path, newdir))

    def poll(self):
        while not self.listing.empty():
            seq, result, error = self.listing.get()
            if seq != self.seq:
                continue
            if error:
                self.status.setText(error[:240])
                self.address.setText(self.path)
                continue
            self.path, items = result
            self.address.setText(self.path)
            self.address.setToolTip(self.path)
            self.address.setCursorPosition(len(self.path))
            self.tree.setEnabled(True)
            self.tree.clear()
            folder = icon("folder", BLUE)
            file = icon("log", GRAY)
            for name, mode, size, mtime in items:
                isdir = stat.S_ISDIR(mode or 0)
                link = stat.S_ISLNK(mode or 0)
                if name in (".", "..") or "/" in name:
                    continue
                try:
                    date = (
                        time.strftime("%y-%m-%d %H:%M", time.localtime(mtime))
                        if mtime
                        else "—"
                    )
                except (OSError, OverflowError, ValueError):
                    date = "—"
                item = QTreeWidgetItem(
                    [name, "链接" if link else "—" if isdir else fmt_size(size), date]
                )
                item.setIcon(0, folder if isdir else file)
                item.setData(0, Qt.UserRole, isdir or link)
                item.setToolTip(0, name)
                self.tree.addTopLevelItem(item)
            self.summary()
            self.directoryChanged.emit(self.path)

    def summary(self):
        self.status.setText(
            f"{self.tree.topLevelItemCount()} 项    ·    已选 {len(self.tree.selectedItems())} 项"
        )

    def choose_folder(self):
        path = QFileDialog.getExistingDirectory(self, "选择本地目录", self.path)
        if path:
            self.load(path)

    def enter(self, item, *args):
        if item.data(0, Qt.UserRole):
            self.load(
                (posixpath if self.remote else os.path).join(self.path, item.text(0))
            )

    def up(self):
        if self.path:
            self.load((posixpath if self.remote else os.path).dirname(self.path))

    def refresh(self):
        self.load(self.path or ("." if self.remote else str(Path.home())))

    def mkdir(self):
        if not self.path:
            return
        text, ok = QInputDialog.getText(self, "新建文件夹", "文件夹名称")
        if ok:
            try:
                self.load(self.path, safe_name(text.strip()))
            except ValueError as exc:
                QMessageBox.warning(self, "名称无效", str(exc))


class Transfer(QFrame):
    def __init__(self, transport):
        super().__init__()
        self.transport = transport
        self.report = lambda text: None
        self.local = Pane(None)
        self.remote = Pane(transport)
        box = layout(self, True, gap=12)
        split = QSplitter()
        split.setHandleWidth(12)
        split.addWidget(self.local)
        split.addWidget(self.remote)
        split.setSizes([500, 500])
        box.addWidget(split, 1)
        bottom = frame(box, "card", True, 14, 10)
        row = frame(bottom)
        self.send = button(
            row, "上传到远端", lambda: self.start(True), "primary", "right"
        )
        self.receive = button(row, "下载到本地", lambda: self.start(False), "", "left")
        row.addStretch()
        self.cancel = button(row, "取消传输", lambda: self.abort.set(), "stop")
        self.cancel.setEnabled(False)
        self.status = label(
            bottom,
            "选择文件或文件夹后传输。已有同名文件不会被覆盖。",
            13,
            GRAY,
            wrap=True,
        )
        self.progress = QProgressBar()
        self.progress.setRange(0, 100)
        self.progress.setTextVisible(False)
        self.progress.setFixedHeight(7)
        bottom.addWidget(self.progress)
        self.messages = queue.Queue(maxsize=8)
        self.abort = threading.Event()
        self.busy = False
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.poll)
        self.timer.start(120)

    def start(self, upload):
        if self.busy:
            return
        src, dst = (self.local, self.remote) if upload else (self.remote, self.local)
        names = [item.text(0) for item in src.tree.selectedItems()]
        if not names or not dst.tree.isEnabled() or not dst.path:
            self.status.setText("请在来源面板选择文件，并确认目标目录已打开。")
            return
        self.report(("上传" if upload else "下载") + f" {len(names)} 项")
        self.busy = True
        self.abort.clear()
        self.send.setEnabled(False)
        self.receive.setEnabled(False)
        self.cancel.setEnabled(True)
        self.status.setText(f"正在准备 {len(names)} 项 → {dst.path}")
        self.progress.setValue(0)
        background(self.transfer, upload, src.path, dst.path, names)

    def transfer(self, upload, src, dst, names):
        try:
            with sftp(self.transport) as client:
                n = copy_batch(
                    client,
                    upload,
                    src,
                    dst,
                    names,
                    self.abort,
                    lambda *x: (
                        self.messages.put_nowait(x)
                        if self.messages.qsize() < 7
                        else None
                    ),
                )
            self.messages.put((True, f"已传输 {n} 个文件  ·  {dst}"))
        except Exception as exc:
            self.messages.put((False, str(exc) or "传输中断"))

    def poll(self):
        while not self.messages.empty():
            m = self.messages.get()
            if len(m) == 3:
                self.progress.setValue(round(100 * m[0] / m[1]) if m[1] else 100)
                self.status.setText(f"{m[2]}    {fmt_size(m[0])} / {fmt_size(m[1])}")
            else:
                self.busy = False
                self.send.setEnabled(True)
                self.receive.setEnabled(True)
                self.cancel.setEnabled(False)
                self.status.setText(m[1][:340])
                self.report(m[1][:340])
                self.local.refresh()
                self.remote.refresh()

    def stop(self):
        self.abort.set()
        self.local.stop()
        self.remote.stop()
        self.timer.stop()
