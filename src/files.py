"""Two-pane SSH file manager. Remote operations never run on the GUI thread."""

import os
import posixpath
import queue
import stat
import threading
import time
from functools import partial
from pathlib import Path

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

from i18n import tr
from path_completion import RemoteFolders, directory_names, remote_path
from session import background
from transfer.transfer_worker import copy_batch, limited, safe_name
from visual import BLUE, GRAY, INK, button, frame, icon, label, layout


def fmt_size(n):
    for unit in ["B", "KiB", "MiB", "GiB", "TiB"]:
        if n < 1024 or unit == "TiB":
            return f"{n:.1f} {unit}" if unit != "B" else f"{n} B"
        n /= 1024


def sftp(transport):
    import paramiko

    channel = transport.open_session(timeout=12)
    channel.settimeout(30)
    try:
        channel.invoke_subsystem("sftp")
        return paramiko.SFTPClient(channel)
    except Exception:
        channel.close()
        raise


def children(client, path):
    if client is not None:
        path = client.normalize(path).rstrip("/") or "/"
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


def is_folder(mode):
    return stat.S_ISDIR(mode or 0) or stat.S_ISLNK(mode or 0)


def read_folders(transport, path):
    with sftp(transport) as client:
        return directory_names(
            item.filename
            for item in limited(client.listdir_iter(path, read_aheads=12))
            if is_folder(item.st_mode)
        )


def complete_folders(edit, transport):
    return RemoteFolders(edit, partial(read_folders, transport))


class Pane(QFrame):
    directoryChanged = Signal(str)
    loading = Signal()
    openFile = Signal(str)

    def __init__(self, transport, compact=False, initial=None, folders_only=False):
        super().__init__()
        self.setObjectName("card")
        self.transport = transport
        self.remote = transport is not None
        self.path = ""
        self.compact = compact
        self.folders_only = folders_only
        self.seq = 0
        self.jobs = queue.Queue(maxsize=16)
        self.listing = queue.Queue(maxsize=2)
        self.dead = threading.Event()
        box = layout(self, True, 12, 8)
        head = frame(box, gap=3)
        label(head, tr("远端目录") if self.remote else tr("本地电脑"), 15, INK, 650, 1)
        if not self.remote:
            button(head, "", self.choose_folder, "icon", "folder", tr("选择磁盘或目录"))
        if folders_only:
            button(head, "~", lambda: self.load("."), "link", tip=tr("返回主目录"))
        button(head, "", self.up, "icon", "up", tr("上一级"))
        if not compact:
            button(head, "", self.mkdir, "icon", "add", tr("新建文件夹"))
        button(head, "", self.refresh, "icon", "refresh", tr("刷新"))
        self.address = QLineEdit()
        self.address.setPlaceholderText(tr("输入路径后回车"))
        if self.remote:
            self.address.setPlaceholderText(tr("输入远端路径，Tab 补全，回车进入"))
            self.folders = complete_folders(self.address, transport)
            self.folders.picked.connect(self.load)
        self.address.returnPressed.connect(lambda: self.load(self.address.text()))
        box.addWidget(self.address)
        self.tree = QTreeWidget()
        self.tree.setRootIsDecorated(False)
        self.tree.setUniformRowHeights(True)
        self.chunk = QTimer(self)
        self.chunk.setSingleShot(True)
        self.chunk.timeout.connect(self.render_more)
        self.pending_rows = []
        self.tree.setAlternatingRowColors(True)
        self.tree.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.tree.setHeaderLabels([tr("名称"), tr("大小"), tr("修改时间")])
        self.tree.header().setSectionResizeMode(0, QHeaderView.Stretch)
        self.tree.header().setStretchLastSection(False)
        self.tree.setColumnWidth(1, 83)
        self.tree.setColumnWidth(2, 120)
        self.tree.itemDoubleClicked.connect(self.enter)
        self.tree.itemSelectionChanged.connect(self.summary)
        box.addWidget(self.tree, 1)
        self.status = label(box, tr("正在读取…"), 12, GRAY, wrap=True)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.poll)
        self.timer.start(100)
        background(self.worker)
        self.load(initial or ("." if self.remote else str(Path.home())))

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self.tree.setColumnHidden(2, self.width() < 485)
        self.tree.setColumnHidden(1, self.folders_only or self.width() < 300)

    def stop(self):
        self.timer.stop()
        self.chunk.stop()
        self.pending_rows = []
        if self.remote:
            self.folders.stop()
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
            except (FileNotFoundError, NotADirectoryError) as exc:
                message = (
                    tr("该远端目录不存在，请检查路径后重试。")
                    if self.remote
                    else str(exc)
                )
                self.publish((seq, None, message))
            except PermissionError as exc:
                message = (
                    tr("无法读取目录，请检查 SFTP 权限。") if self.remote else str(exc)
                )
                self.publish((seq, None, message))
            except Exception as exc:
                self.publish(
                    (seq, None, str(exc) or tr("无法读取目录，请检查 SFTP 权限。"))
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
        if self.jobs.full():
            self.status.setText(tr("目录请求较多，请稍后刷新"))
            return
        if self.remote:
            self.folders.cancel()
            self.requested = path
            self.address.setText(path)
            path = remote_path(path, self.path)
        self.seq += 1
        self.chunk.stop()
        self.pending_rows = []
        self.timer.setInterval(90)
        self.tree.clear()
        self.tree.setEnabled(False)
        self.loading.emit()
        self.status.setText(tr("读取中…"))
        self.jobs.put((self.seq, path, newdir))

    def poll(self):
        if self.listing.empty() and self.tree.isEnabled():
            self.timer.setInterval(400 if self.isVisible() else 1200)
        while not self.listing.empty():
            seq, result, error = self.listing.get()
            if seq != self.seq:
                continue
            editing = self.remote and self.address.text() != self.requested
            if error:
                if not editing:
                    self.status.setText(error[:240])
                if not self.remote:
                    self.address.setText(self.path)
                continue
            self.path, items = result
            if self.remote:
                self.folders.seed(
                    self.path, (name for name, mode, *_ in items if is_folder(mode))
                )
            if not editing:
                path = self.path
                if self.remote and self.requested.endswith("/") and path != "/":
                    path += "/"
                self.address.setText(path)
                self.address.end(False)
            self.tree.setEnabled(True)
            self.tree.clear()
            self.pending_rows = items
            self.offset = 0
            self.render_more()
            self.directoryChanged.emit(self.path)

    def render_more(self):
        folder, file = icon("folder", BLUE), icon("log", GRAY)
        start = self.offset
        chunk = self.pending_rows[start : start + 240]
        self.offset += len(chunk)
        batch = []
        for name, mode, size, mtime in chunk:
            isdir = stat.S_ISDIR(mode or 0)
            link = stat.S_ISLNK(mode or 0)
            if self.folders_only and not (isdir or link):
                continue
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
                [
                    name,
                    tr("链接") if link else "—" if isdir else fmt_size(size),
                    date,
                ]
            )
            item.setIcon(0, folder if isdir else file)
            item.setData(0, Qt.UserRole, isdir or link)
            item.setData(1, Qt.UserRole, None if isdir or link else size)
            batch.append(item)
        self.tree.addTopLevelItems(batch)
        self.summary()
        if self.offset < len(self.pending_rows):
            self.chunk.start(5 if self.isVisible() else 100)
        else:
            self.pending_rows = []

    def summary(self):
        self.status.setText(
            tr("{0} 项    ·    已选 {1} 项").format(
                self.tree.topLevelItemCount(), len(self.tree.selectedItems())
            )
        )

    def choose_folder(self):
        path = QFileDialog.getExistingDirectory(self, tr("选择本地目录"), self.path)
        if path:
            self.load(path)

    def enter(self, item, *args):
        if item.data(0, Qt.UserRole):
            self.load(
                (posixpath if self.remote else os.path).join(self.path, item.text(0))
            )

        elif self.remote:
            self.openFile.emit(item.text(0))

    def up(self):
        if self.path:
            self.load((posixpath if self.remote else os.path).dirname(self.path))

    def refresh(self):
        self.load(self.path or ("." if self.remote else str(Path.home())))

    def mkdir(self):
        if not self.path:
            return
        text, ok = QInputDialog.getText(self, tr("新建文件夹"), tr("文件夹名称"))
        if ok:
            try:
                self.load(self.path, safe_name(text.strip()))
            except ValueError as exc:
                QMessageBox.warning(self, tr("名称无效"), str(exc))


class Transfer(QFrame):
    def __init__(self, transport):
        super().__init__()
        from PySide6.QtWidgets import QWidget

        self.transport = transport
        self.report = lambda text: None
        self.local = Pane(None)
        self.remote = Pane(transport)
        self.busy = False
        self.upload = None
        self.failed = False
        self.messages = queue.Queue(maxsize=10)
        self.abort = threading.Event()
        self.paused = threading.Event()
        box = layout(self, True, gap=10)
        split = QSplitter()
        split.setChildrenCollapsible(False)
        split.setHandleWidth(8)
        mid = QWidget()
        self.arrow_box = mid
        col = layout(mid, True, gap=14)
        col.addStretch()
        self.send = button(
            col, "", lambda: self.choose(True), "icon", "right", tr("上传至远端"), BLUE
        )
        self.receive = button(
            col, "", lambda: self.choose(False), "icon", "left", tr("下载到本地"), BLUE
        )
        for arrow in (self.send, self.receive):
            arrow.setCheckable(True)
            arrow.setFixedHeight(42)
            arrow.setStyleSheet(
                "QPushButton{padding:2px;border:1px solid #BCCBE6;border-radius:10px;font-weight:600;} QPushButton:checked {background:#3759DB;color:white;border-color:#3759DB;}"
            )
        col.addStretch()
        for pane in (self.local, mid, self.remote):
            split.addWidget(pane)
        self.retranslate()
        split.setSizes([500, mid.width(), 500])
        box.addWidget(split, 1)
        bottom = frame(box, "card", True, 14, 8)
        row = frame(bottom)
        self.direction = label(row, tr("选择文件和传输方向"), 13, INK, 600, 1, True)
        self.start_btn = button(row, tr("开始传输"), self.start, "primary", "play")
        self.pause_btn = button(row, tr("暂停传输"), self.pause)
        self.current = label(bottom, tr("等待传输"), 12, GRAY, wrap=True)
        self.progress = QProgressBar()
        self.progress.setRange(0, 1000)
        self.progress.setTextVisible(False)
        self.progress.setFixedHeight(8)
        self.progress.setValue(0)
        bottom.addWidget(self.progress)
        self.status = label(bottom, tr("0 / 0 个文件   ·   0 B/s"), 12, GRAY, wrap=True)
        self.stats = None
        for pane in (self.local, self.remote):
            pane.tree.itemSelectionChanged.connect(self.controls)
            pane.directoryChanged.connect(self.controls)
        self.controls()
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.poll)
        self.timer.start(120)

    def retranslate(self):
        for b, text, hint in (
            (self.send, "上传", "上传至远端"),
            (self.receive, "下载", "下载到本地"),
        ):
            b.setText(tr(text))
            b.setAccessibleName(tr(hint))
        width = max(
            b.fontMetrics().horizontalAdvance(b.text()) + b.iconSize().width() + 18
            for b in (self.send, self.receive)
        )
        self.arrow_box.setFixedWidth(max(70, width))

    def choose(self, upload):
        if self.busy:
            return
        self.upload = None if self.upload is upload else upload
        self.failed = False
        self.stats = None
        self.progress.setValue(0)
        self.current.setText(tr("等待传输"))
        self.status.setText("")
        self.direction.setText(
            tr("选择文件和传输方向")
            if self.upload is None
            else tr("本地电脑  →  远端服务器")
            if self.upload
            else tr("远端服务器  →  本地电脑")
        )
        for arrow, selected, glyph in [
            (self.send, self.upload is True, "right"),
            (self.receive, self.upload is False, "left"),
        ]:
            arrow.setChecked(selected)
            arrow.setIcon(icon(glyph, "white" if selected else BLUE, 19))
        self.controls()

    def controls(self, *args):
        for item in (self.send, self.receive, self.local, self.remote):
            item.setEnabled(not self.busy)
        src = self.local if self.upload else self.remote
        if (
            not self.busy
            and not self.failed
            and not self.stats
            and self.upload is not None
        ):
            files = src.tree.selectedItems()
            sizes = [item.data(1, Qt.UserRole) for item in files]
            self.status.setText(
                tr("已选 {0} 项  ·  {1}").format(
                    len(files),
                    tr("开始后统计目录大小") if None in sizes else fmt_size(sum(sizes)),
                )
            )
        self.start_btn.setEnabled(
            not self.busy
            and self.upload is not None
            and bool(src.tree.selectedItems())
            and all(p.path and p.tree.isEnabled() for p in (self.local, self.remote))
        )
        self.start_btn.setText(tr("重新传输") if self.failed else tr("开始传输"))
        self.pause_btn.setEnabled(self.busy)
        self.pause_btn.setText(
            tr("继续传输") if self.paused.is_set() else tr("暂停传输")
        )

    def pause(self):
        if self.busy:
            if self.paused.is_set():
                self.paused.clear()
            else:
                self.paused.set()
            self.controls()
            self.display()

    def start(self):
        if self.busy or not self.start_btn.isEnabled():
            return
        src, dst = (
            (self.local, self.remote) if self.upload else (self.remote, self.local)
        )
        names = [i.text(0) for i in src.tree.selectedItems()]
        self.busy = True
        self.failed = False
        self.stats = None
        self.controls()
        self.report(self.direction.text() + tr("  {0} 项").format(len(names)))
        self.current.setText(tr("正在准备 {0} 项").format(len(names)))
        self.status.setText(tr("正在计算文件大小…"))
        self.progress.setValue(0)
        self.timer.setInterval(120)
        background(self.transfer, self.upload, src.path, dst.path, names)

    def resolve(self, *info):
        response = queue.Queue(1)
        self.messages.put(("conflict", info, response))
        while not self.abort.is_set():
            try:
                return response.get(timeout=0.2)
            except queue.Empty:
                pass
        return "cancel", False

    def conflict(self, source, target, a, b):
        from PySide6.QtWidgets import QCheckBox

        box = QMessageBox(self)
        box.setWindowTitle(tr("文件已存在"))
        box.setTextFormat(Qt.PlainText)
        box.setText(tr("目标文件已存在，是否覆盖？\n{0}").format(target))

        def describe(attr):
            return f"{fmt_size(attr.st_size)}   ·   " + time.strftime(
                "%Y-%m-%d %H:%M:%S", time.localtime(attr.st_mtime or 0)
            )

        box.setInformativeText(
            tr("源文件      {0}\n目标文件   {1}").format(describe(a), describe(b))
        )
        all_files = QCheckBox(tr("对后续所有同名文件执行相同操作"))
        box.setCheckBox(all_files)
        actions = {}
        for title, choice in [
            (tr("覆盖"), "overwrite"),
            (tr("保留两者"), "both"),
            (tr("跳过"), "skip"),
            (tr("取消传输"), "cancel"),
        ]:
            actions[
                box.addButton(
                    title,
                    QMessageBox.RejectRole
                    if choice == "cancel"
                    else QMessageBox.ActionRole,
                )
            ] = choice
        box.setDefaultButton(next(k for k, v in actions.items() if v == "skip"))
        box.exec()
        result = actions.get(box.clickedButton(), "cancel"), all_files.isChecked()
        box.deleteLater()
        return result

    def transfer(self, upload, src, dst, names):
        def report(*values):
            if self.messages.qsize() < 7 or values[2][0] == "完成":
                self.messages.put(("stats", values, None))

        try:
            with sftp(self.transport) as c:
                n = copy_batch(
                    c,
                    upload,
                    src,
                    dst,
                    names,
                    self.abort,
                    report,
                    pause=self.paused,
                    resolve=self.resolve,
                )
            self.messages.put(("done", tr("已传输 {0} 个文件").format(n), None))
        except Exception as exc:
            self.messages.put(("error", str(exc)[:340] or tr("传输失败"), None))

    def display(self):
        if not self.stats:
            self.status.setText(
                tr("已暂停") if self.paused.is_set() else tr("正在准备…")
            )
            return
        done, total, (name, count, number, skip, speed, written) = self.stats
        pct = done / total if total else 1
        self.progress.setValue(round(1000 * pct))
        self.current.setText(name)
        if self.paused.is_set():
            speed = 0
            eta = tr("已暂停")
        else:
            eta = (
                tr("剩余约 {0} 秒").format(int((total - done) / speed))
                if speed
                else tr("完成")
            )
        self.status.setText(
            tr(
                "{0:.1%}    ·    {1} / {2} 个文件    ·    跳过 {3}    ·    {4} / {5}    ·    {6}/s    ·    {7}"
            ).format(
                pct,
                count,
                number,
                skip,
                fmt_size(written),
                fmt_size(total),
                fmt_size(speed),
                eta,
            )
        )

    def poll(self):
        if not self.busy:
            self.timer.setInterval(800)
        while not self.messages.empty() and not self.abort.is_set():
            kind, value, reply = self.messages.get_nowait()
            if kind == "stats":
                self.stats = value
                self.display()
            elif kind == "conflict":
                reply.put(self.conflict(*value))
            else:
                self.busy = False
                self.failed = kind == "error"
                self.paused.clear()
                self.current.setText(value)
                self.report(value)
                if self.failed:
                    if hasattr(self, "failed_notice"):
                        self.failed_notice(value)
                    self.status.setText(tr("传输已停止，已完成的文件会保留"))
                else:
                    (self.remote if self.upload else self.local).refresh()
                    if hasattr(self, "finished_notice"):
                        self.finished_notice(value)
                self.controls()

    def stop(self):
        self.abort.set()
        self.paused.clear()
        self.local.stop()
        self.remote.stop()
        self.timer.stop()
