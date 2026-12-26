"""A per-connection SSH PTY. The only page receiving a WebChannel is the bundled terminal."""

from i18n import tr

import codecs
import queue
import shlex
import threading
from pathlib import Path

from PySide6.QtCore import QObject, Qt, QTimer, QUrl, Signal, Slot
from PySide6.QtWidgets import QMenu
from PySide6.QtWebChannel import QWebChannel
from PySide6.QtWebEngineCore import QWebEnginePage, QWebEngineSettings
from PySide6.QtWebEngineWidgets import QWebEngineView
from PySide6.QtWidgets import QApplication, QFrame, QMessageBox, QSplitter

from files import Pane
from session import background
from visual import layout

TERMINAL = Path(__file__).with_name("assets") / "terminal.html"
RC = r"""
if [ -r "$HOME/.bashrc" ]; then . "$HOME/.bashrc"; fi
__ra_dir() { printf '\033]777;RA;%s\007' "$PWD"; }
if [[ $(declare -p PROMPT_COMMAND 2>/dev/null) == "declare -a"* ]]; then
 PROMPT_COMMAND+=(__ra_dir)
else
 PROMPT_COMMAND=( "$PROMPT_COMMAND" __ra_dir )
fi
"""
CMD = "bash -c " + shlex.quote(
    "exec bash --rcfile <(printf '%s' " + shlex.quote(RC) + ") -i"
)


class TerminalPage(QWebEnginePage):
    def acceptNavigationRequest(self, url, kind, main):
        return main and url == QUrl.fromLocalFile(str(TERMINAL))


class Bridge(QObject):
    output = Signal(str)
    focusTerm = Signal()
    clearScreen = Signal()
    copyRequest = Signal()
    selectAll = Signal()

    @Slot()
    def pasteRequest(self):
        self.owner.paste()

    def __init__(self, owner):
        super().__init__(owner)
        self.owner = owner

    @Slot(int, int)
    def ready(self, cols, rows):
        self.owner.begin(cols, rows)

    @Slot(int, int)
    def resize(self, cols, rows):
        if 1 <= cols <= 1000 and 1 <= rows <= 1000:
            self.owner.enqueue((cols, rows))

    @Slot(str)
    def input(self, text):
        if self.owner.running:
            self.owner.enqueue(text.encode("utf8"))

    @Slot()
    def consumed(self):
        self.owner.pending = max(0, self.owner.pending - 1)

    @Slot(str)
    def directory(self, path):
        if (
            path.startswith("/")
            and not any(ord(c) < 32 for c in path)
            and len(path) < 4096
        ):
            if path != self.owner.cwd or path != self.owner.pane.path:
                self.owner.cwd = path
                self.owner.pane.load(path)

    @Slot(str)
    def selection(self, text):
        if text:
            QApplication.clipboard().setText(text)


class ShellView(QFrame):
    def __init__(self, transport):
        super().__init__()
        self.transport = transport
        self.running = False
        self.report = lambda text: None
        self.closed = threading.Event()
        self.outgoing = queue.Queue(maxsize=128)
        self.pending = 0
        self.incoming = queue.Queue(maxsize=64)
        self.cwd = ""
        box = layout(self, True, gap=10)
        split = QSplitter()
        split.setHandleWidth(12)
        box.addWidget(split, 1)
        self.web = QWebEngineView()
        self.web.setPage(TerminalPage(self.web))
        self.web.setAcceptDrops(False)
        self.web.setContextMenuPolicy(Qt.CustomContextMenu)
        self.web.customContextMenuRequested.connect(self.menu)
        self.web.settings().setAttribute(
            QWebEngineSettings.WebAttribute.LocalContentCanAccessRemoteUrls, False
        )
        self.channel = QWebChannel(self.web.page())
        self.bridge = Bridge(self)
        self.channel.registerObject("shell", self.bridge)
        self.web.page().setWebChannel(self.channel)
        self.pane = Pane(transport, True)
        self.pane.setMinimumWidth(214)
        split.addWidget(self.pane)
        split.addWidget(self.web)
        split.setSizes([280, 710])
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.poll)
        self.timer.start(25)
        self.web.load(QUrl.fromLocalFile(str(TERMINAL)))

    def menu(self, point):
        menu = QMenu(self.web)
        menu.addAction(tr("复制选区") + "\tCtrl+Shift+C", self.bridge.copyRequest.emit)
        menu.addAction(tr("粘贴") + "\tCtrl+Shift+V", self.paste).setEnabled(
            self.running
        )
        menu.addAction(tr("全选"), self.bridge.selectAll.emit)
        menu.addSeparator()
        menu.addAction(tr("清屏") + "\tCtrl+L", self.bridge.clearScreen.emit)
        menu.addAction(tr("切到左侧目录"), self.change_dir).setEnabled(
            self.running and self.pane.tree.isEnabled()
        )
        menu.addSeparator()
        menu.addAction(tr("重开"), self.restart_shell).setEnabled(not self.running)
        menu.setAttribute(Qt.WA_DeleteOnClose)
        menu.popup(self.web.mapToGlobal(point))

    def restart_shell(self):
        if not self.running and not self.closed.is_set():
            self.cwd = ""
            self.web.reload()

    def begin(self, cols, rows):
        if self.running or self.closed.is_set():
            return
        self.outgoing = queue.Queue(maxsize=128)
        self.pending = 0
        self.running = True
        background(self.pump, max(10, cols), max(3, rows))

    def enqueue(self, data):
        if not self.running:
            return
        if (
            isinstance(data, bytes)
            and len(data) > 1024 * 1024
            or self.outgoing.full()
            or (
                isinstance(data, bytes)
                and len(data) > 8192
                and self.outgoing.qsize() > 4
            )
        ):
            self.bridge.output.emit(
                "\r\n" + tr("终端输入积压或内容太大，本次输入未发送") + "\r\n"
            )
            return
        self.outgoing.put_nowait(data)

    def paste(self):
        text = QApplication.clipboard().text()
        if not text:
            return
        if len(text) > 1024 * 1024:
            QMessageBox.warning(self, tr("内容太长"), tr("请使用文件传输。"))
            return
        if any(c in text for c in "\n\r\x1b"):
            if (
                QMessageBox.question(
                    self,
                    "确认粘贴",
                    "剪贴板包含换行或控制字符，粘贴可能立即执行命令。继续？",
                    QMessageBox.Yes | QMessageBox.No,
                    QMessageBox.No,
                )
                != QMessageBox.Yes
            ):
                return
        self.bridge.input(text)
        self.bridge.focusTerm.emit()

    def change_dir(self):
        path = self.pane.path
        if path and self.pane.tree.isEnabled() and not any(ord(c) < 32 for c in path):
            self.bridge.input("\x15cd -- " + shlex.quote(path) + "\r")
            self.bridge.focusTerm.emit()

    def pump(self, cols, rows):
        def post(value):
            while not self.closed.is_set():
                try:
                    self.incoming.put(value, timeout=0.1)
                    break
                except queue.Full:
                    pass

        try:
            with self.transport.open_session(timeout=12) as channel:
                channel.get_pty(term="xterm-256color", width=cols, height=rows)
                channel.exec_command(CMD)
                decode = codecs.getincrementaldecoder("utf8")("replace")
                while not self.closed.is_set():
                    for _ in range(16):
                        try:
                            msg = self.outgoing.get_nowait()
                        except queue.Empty:
                            break
                        if isinstance(msg, tuple):
                            channel.resize_pty(width=msg[0], height=msg[1])
                        else:
                            channel.sendall(msg)
                    if channel.recv_ready():
                        post(decode.decode(channel.recv(32768)))
                    elif channel.exit_status_ready() or channel.closed:
                        break
                    else:
                        self.closed.wait(0.016)
        except Exception as exc:
            post("\r\n" + str(exc))
        finally:
            post(None)

    def poll(self):
        # Keep draining hidden PTYs with backpressure but avoid a 40 Hz idle wakeup.
        rate = (
            (25 if self.isVisible() else 65)
            if not self.incoming.empty()
            else (70 if self.isVisible() else 350)
        )
        if self.timer.interval() != rate:
            self.timer.setInterval(rate)
        if self.pending >= 3:
            return
        parts = []
        for _ in range(5):
            try:
                text = self.incoming.get_nowait()
            except queue.Empty:
                break
            if text is None:
                self.running = False
                self.report(tr("终端会话已结束"))
                parts.append(
                    "\r\n" + tr("终端已退出，右键选择「重开」可重新连接。") + "\r\n"
                )
            else:
                parts.append(text)
        if parts:
            self.pending += 1
            self.bridge.output.emit("".join(parts))

    def stop(self):
        self.closed.set()
        self.pane.stop()
        self.timer.stop()
        self.web.stop()
