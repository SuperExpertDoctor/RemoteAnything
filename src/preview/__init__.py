"""UI entry points for opening remote files locally and confirming write-back."""

import os
from pathlib import Path
import posixpath
import queue
import subprocess
import sys
import time

from PySide6.QtCore import QObject, Qt, QTimer, QUrl, QStandardPaths
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QApplication, QFileDialog, QMenu, QMessageBox

from connection import number
from files import sftp
from i18n import tr
from integration import child_env
from session import background
from transfer.transfer_worker import safe_name
from .cache import Cache, LargeFile, MIB, stamp, clean_copy, read_state, entry_path


AUTO = set(
    ".txt .log .json .yaml .yml .toml .ini .md .rst .csv .tsv .png .jpg .jpeg .webp .gif .bmp .pdf .xlsx .docx .pptx".split()
)
SCRIPTS = set(
    ".py .sh .bash .cmd .bat .ps1 .js .vbs .php .rb .pl .lua .r .ts .java .cpp .c .h .css .html .xml .sql".split()
)


def open_local(w, path, choose):
    suffix = path.suffix.lower()
    # Never execute a downloaded program through its file association.
    if (
        not choose
        and suffix in AUTO
        and QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))
    ):
        return True
    if not choose and suffix in SCRIPTS and os.name == "nt":
        program = str(Path(os.environ["WINDIR"]) / "System32/notepad.exe")
    elif (
        not choose
        and suffix in SCRIPTS
        and w.editors.items.get("VS Code")
        and w.editors.items["VS Code"].path
    ):
        program = w.editors.items["VS Code"].path
    elif os.name == "nt" and suffix in AUTO:
        import ctypes

        class OpenAs(ctypes.Structure):
            _fields_ = [
                ("file", ctypes.c_wchar_p),
                ("kind", ctypes.c_wchar_p),
                ("flags", ctypes.c_uint),
            ]

        return (
            ctypes.windll.shell32.SHOpenWithDialog(
                ctypes.c_void_p(int(w.winId())),
                ctypes.byref(OpenAs(str(path), None, 0x04 | 0x20)),
            )
            == 0
        )
    else:
        program, _ = QFileDialog.getOpenFileName(
            w,
            tr("打开方式 · 选择本地查看器"),
            "",
            tr("应用程序 (*.exe)") if sys.platform == "win32" else tr("所有文件 (*)"),
        )
        if not program:
            return False
    subprocess.Popen([program, str(path)], env=child_env())
    return True


class Previews(QObject):
    def __init__(self, w, root=None):
        super().__init__(w)
        self.w = w
        folder = Path(
            QStandardPaths.writableLocation(QStandardPaths.GenericCacheLocation)
        )
        self.cache = Cache(root or folder / "RemoteAnything" / "preview-v1")
        self.active = {}
        self.queue = queue.Queue(maxsize=1)
        self.pending = False
        self.last_check = 0
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.tick)
        self.timer.start(400)
        self.last_trim = time.monotonic() - 3595
        self.usage = 0
        self.asking = False

    def attach(self, pane, n):
        pane.openFile.connect(lambda filename: self.open_item(pane, n, filename, False))
        pane.tree.setContextMenuPolicy(Qt.CustomContextMenu)

        def menu(point):
            item = pane.tree.itemAt(point)
            if not pane.path:
                return
            popup = QMenu(pane)
            popup.setAttribute(Qt.WA_DeleteOnClose)
            name = posixpath.join(pane.path, item.text(0)) if item else pane.path
            if not item or item.data(0, Qt.UserRole):
                popup.addAction(
                    tr("使用 Git Graph 打开"), lambda: self.w.open_git(n, name)
                )
            else:
                from training.studio import open_research

                popup.addAction(
                    tr("科研文件预览"), lambda: open_research(self.w, n, path=name)
                )
                for title, choose in [(tr("打开"), False), (tr("打开方式…"), True)]:
                    popup.addAction(
                        title,
                        lambda checked=False, choice=choose: self.fetch(
                            n, name, choice
                        ),
                    )
            popup.popup(pane.tree.viewport().mapToGlobal(point))

        pane.tree.customContextMenuRequested.connect(menu)

    def open_item(self, pane, n, filename, choose):
        self.fetch(n, posixpath.join(pane.path, filename), choose)

    def limits(self):
        p = self.w.preferences
        return (
            number(p, "cache/max", 512, 102400) * MIB,
            number(p, "cache/hours", 24, 8760),
            number(p, "cache/direct", 50, 102400) * MIB,
        )

    def work(self, fn, done):
        if self.pending or self.asking:
            return False
        self.pending = True

        def run():
            try:
                result = fn()
            except Exception as exc:
                result = exc
            self.queue.put((done, result))

        background(run)
        return True

    def fetch(self, n, remote, choose, confirmed=False):
        if not n.active or self.w.closing:
            return
        transport = n.conn.transport
        opts = self.limits()
        gen = n.generation

        def download():
            safe_name(posixpath.basename(remote))
            with sftp(transport) as c:
                return self.cache.fetch(c, n.server, remote, *opts, confirmed)

        def finished(result):
            if not n.active or gen != n.generation:
                return
            if isinstance(result, LargeFile):
                if self.w.ask(
                    tr("文件大小为 {0:.1f} MiB，超过直接打开上限，继续下载？").format(
                        result.args[0] / MIB
                    )
                ):
                    self.fetch(n, remote, choose, True)
            elif isinstance(result, Exception):
                QMessageBox.warning(self.w, tr("无法打开文件"), str(result))
            else:
                path, dirty = result
                if dirty and not self.w.ask(tr("已有未同步的本地修改，打开本地副本？")):
                    return
                if len(self.cache.pinned) >= 64 and path not in self.cache.pinned:
                    raise OSError(tr("请先在缓存设置中释放已关闭的预览。"))
                self.cache.pinned.add(path)
                if not open_local(self.w, path, choose):
                    if path not in self.active:
                        self.cache.pinned.discard(path)
                    return
                self.active[path] = [n, remote, None if dirty else stamp(path), None]

        if not self.work(download, finished):
            QMessageBox.information(
                self.w, tr("文件预览"), tr("正在处理其他文件，请稍后重试。")
            )

    def trim(self, all_unused=False, done=None):
        limit, hours, _ = self.limits()

        def finish(result):
            if not isinstance(result, Exception):
                self.usage = result
            if done:
                done(result)

        return self.work(
            lambda: self.cache.trim(limit, hours, all_unused=all_unused), finish
        )

    def shutdown(self):
        self.timer.stop()
        if (
            not self.pending
            and self.cache.root.exists()
            and self.w.preferences.value("cache/exit", True, type=bool)
        ):
            # Copies still open in external applications remain pinned.
            try:
                self.cache.trim(*self.limits()[:2], all_unused=True)
            except OSError:
                pass

    def tick(self):
        if self.w.closing or self.asking:
            return
        if self.pending:
            try:
                callback, result = self.queue.get_nowait()
            except queue.Empty:
                return
            self.pending = False
            try:
                callback(result)
            except (OSError, ValueError) as exc:
                QMessageBox.warning(self.w, tr("文件预览"), str(exc))
            return
        now = time.monotonic()
        if now - self.last_trim >= 3600:
            self.last_trim = now
            self.trim()
            return
        if (
            now - self.last_check < 1
            or not self.w.isVisible()
            or self.w.isMinimized()
            or QApplication.activeModalWidget()
        ):
            return
        self.last_check = now
        for path, entry in list(self.active.items()):
            n, remote, last, candidate = entry
            if (
                n not in self.w.nodes
                or entry_path(self.cache.root, n.server, remote) != path
            ):
                self.active.pop(path, None)
                continue
            if not n.active:
                continue
            current = stamp(path)
            if not current or current == last:
                entry[3] = None
                continue
            if current != candidate:
                entry[3] = current
                continue
            self.check_edit(path, entry, current)
            return

    def check_edit(self, path, entry, current):
        n, remote, _, _ = entry
        limit = self.limits()[0]
        gen = n.generation

        def ask(clean):
            if not n.active or n.generation != gen or stamp(path) != current:
                return
            if (
                not self.w.isVisible()
                or self.w.isMinimized()
                or QApplication.activeModalWidget()
            ):
                return
            entry[2:] = [current, None]
            if clean is True:
                return
            self.asking = True
            try:
                box = QMessageBox(self.w)
                box.setWindowTitle(tr("检测到本地修改"))
                box.setTextFormat(Qt.PlainText)
                box.setText(tr("是否将本地修改同步至远端服务器？"))
                box.setInformativeText(
                    n.server.display
                    + "\n"
                    + remote
                    + "\n\n"
                    + tr("本地副本")
                    + "\n"
                    + str(path)
                )
                later = box.addButton(tr("暂不同步"), QMessageBox.RejectRole)
                send = box.addButton(tr("同步至远端"), QMessageBox.AcceptRole)
                box.setDefaultButton(later)
                box.exec()
                yes = box.clickedButton() is send
                box.deleteLater()
            finally:
                self.asking = False
            if not yes or not n.active or n.generation != gen or stamp(path) != current:
                return
            transport = n.conn.transport

            def upload():
                with sftp(transport) as c:
                    if stamp(path) != current:
                        raise OSError(tr("文件已发生变化，请重新打开。"))
                    self.cache.sync(c, path, remote, limit)

            def sent(result):
                if isinstance(result, Exception):
                    QMessageBox.warning(self.w, tr("未同步文件"), str(result))
                else:
                    from notifications import alert

                    alert(self.w, tr("文件已同步"), [remote], n)

            self.work(upload, sent)

        self.work(lambda: clean_copy(path, read_state(path)), ask)
