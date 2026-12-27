"""A per-connection SSH PTY. The only page receiving a WebChannel is the bundled terminal."""

from i18n import tr

import codecs
import queue
import shlex
import threading
from functools import cache
from pathlib import Path

from PySide6.QtCore import QObject, Qt, QTimer, QUrl, Signal, Slot
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QMenu,
    QMessageBox,
    QSplitter,
    QStackedLayout,
)

from feedback import LoadingPanel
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


GIT_RC = r"""
for __ra_script in /usr/share/bash-completion/completions/git /usr/share/git/completion/git-completion.bash /etc/bash_completion.d/git; do
 if [[ -r "$__ra_script" ]]; then . "$__ra_script"; break; fi
done
if ! complete -p git >/dev/null 2>&1; then
 __ra_git_complete() {
   COMPREPLY=()
   if (( COMP_CWORD == 1 )); then
     local commands='add am apply bisect blame branch checkout cherry-pick clean clone commit config describe diff fetch grep init log merge mv pull push rebase reflog remote reset restore revert rm show stash status switch tag worktree'
     mapfile -t COMPREPLY < <(compgen -W "$commands" -- "${COMP_WORDS[COMP_CWORD]}")
   fi
 }
 complete -o bashdefault -o default -F __ra_git_complete git
fi
"""


def git_shell(directory):
    if not directory.startswith("/") or any(ord(c) < 32 for c in directory):
        raise ValueError("Invalid repository path")
    script = RC + GIT_RC + "\nbuiltin cd -- " + shlex.quote(directory) + " || exit 1\n"
    return "bash -c " + shlex.quote(
        "exec bash --rcfile <(printf '%s' " + shlex.quote(script) + ") -i"
    )


PTY_READY = object()


@cache
def _terminal_page_type():
    # Register one Qt type on first use. Each terminal still has its own page.
    from PySide6.QtWebEngineCore import QWebEnginePage

    class TerminalPage(QWebEnginePage):
        def acceptNavigationRequest(self, url, kind, main):
            return main and url == QUrl.fromLocalFile(str(TERMINAL))

    return TerminalPage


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
            if self.owner.pane is None:
                self.owner.cwd = path
                return
            if path != self.owner.cwd or path != self.owner.pane.path:
                self.owner.cwd = path
                self.owner.pane.load(path)

    @Slot(str)
    def selection(self, text):
        if text:
            QApplication.clipboard().setText(text)


class ShellView(QFrame):
    def __init__(self, transport, git_directory=None):
        super().__init__()
        self.command = git_shell(git_directory) if git_directory is not None else CMD
        self.transport = transport
        self.running = False
        self.report = lambda text: None
        self.closed = threading.Event()
        self.pty_lock = threading.Lock()
        self.pty = None
        self.outgoing = queue.Queue(maxsize=128)
        self.pending = 0
        self.incoming = queue.Queue(maxsize=64)
        self.cwd = ""
        box = layout(self, True, gap=10)
        split = QSplitter()
        split.setHandleWidth(12)
        box.addWidget(split, 1)
        self.bridge = Bridge(self)
        self.pane = None
        if git_directory is None:
            self.pane = Pane(transport, True)
            self.pane.setMinimumWidth(214)
            split.addWidget(self.pane)
        self.host = QFrame()
        self.host.setStyleSheet("QFrame#terminalHost{background:#0F192E;}")
        self.host.setObjectName("terminalHost")
        self.layers = QStackedLayout(self.host)
        self.layers.setStackingMode(QStackedLayout.StackAll)
        self.loading = LoadingPanel(
            tr("正在初始化终端…"), self.restart_shell, terminal=True
        )
        self.layers.addWidget(self.loading)
        split.addWidget(self.host)
        split.setSizes([280, 710])
        self.web = None
        self.web_ready = self.pty_ready = self.opening = False
        self.cancel = threading.Event()
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.poll)
        self.watchdog = QTimer(self)
        self.watchdog.setSingleShot(True)
        self.watchdog.timeout.connect(
            lambda: self.failed(tr("初始化终端超时，请检查 SSH 连接。"))
        )

    def showEvent(self, event):
        super().showEvent(event)
        if self.web is None and not self.opening and not self.loading.retry.isVisible():
            self.start()

    def start(self):
        if self.closed.is_set() or self.opening or self.running:
            return
        self.opening = True
        self.pty_ready = self.web_ready = False
        self.cwd = ""
        self.pending = 0
        self.outgoing = queue.Queue(maxsize=128)
        self.incoming = queue.Queue(maxsize=64)
        self.cancel = threading.Event()
        self.layers.setCurrentWidget(self.loading)
        self.loading.show_status(tr("正在初始化终端…"))
        self.timer.start(25)
        self.watchdog.start(25000)
        # Start the PTY in parallel with the local renderer. The first real
        # xterm fit replaces this provisional size before exposing input.
        background(self.pump, self.cancel, self.incoming, self.outgoing)
        QTimer.singleShot(20, self, self.load_terminal)

    def load_terminal(self):
        if self.closed.is_set() or not self.opening:
            return
        try:
            if not self.web:
                self.make_web()
            self.web.load(QUrl.fromLocalFile(str(TERMINAL)))
        except Exception as exc:
            self.failed(tr("终端组件加载失败") + " · " + str(exc)[:180])

    def make_web(self):
        from PySide6.QtWebChannel import QWebChannel
        from PySide6.QtWebEngineCore import QWebEngineSettings
        from PySide6.QtWebEngineWidgets import QWebEngineView

        TerminalPage = _terminal_page_type()
        self.web = QWebEngineView()
        self.web.setPage(TerminalPage(self.web))
        self.web.page().setBackgroundColor(QColor("#0F192E"))
        self.web.setAcceptDrops(False)
        self.web.setContextMenuPolicy(Qt.CustomContextMenu)
        self.web.customContextMenuRequested.connect(self.menu)
        self.web.settings().setAttribute(
            QWebEngineSettings.WebAttribute.LocalContentCanAccessRemoteUrls, False
        )
        self.channel = QWebChannel(self.web.page())
        self.channel.registerObject("shell", self.bridge)
        self.web.page().setWebChannel(self.channel)
        self.web.loadFinished.connect(self.loaded)
        self.web.page().renderProcessTerminated.connect(self.renderer_stopped)
        self.layers.addWidget(self.web)
        self.loading.raise_()

    def loaded(self, ok):
        if not ok and self.opening:
            self.failed(tr("终端组件加载失败"))

    def renderer_stopped(self, *_):
        if not self.closed.is_set():
            self.failed(tr("终端组件已退出"))

    def failed(self, reason):
        if self.closed.is_set():
            return
        self.watchdog.stop()
        self.timer.stop()
        self.abort_pty()
        self.running = self.opening = self.web_ready = self.pty_ready = False
        self.report(reason)
        self.layers.setCurrentWidget(self.loading)
        self.loading.show_status(reason, failed=True)

    def reveal(self):
        if not self.opening or self.closed.is_set():
            return
        if not self.pty_ready or not self.web_ready:
            if self.web_ready:
                self.loading.show_status(tr("正在建立 SSH 会话…"))
            return
        self.watchdog.stop()
        self.opening = False
        self.running = True
        self.loading.hide()
        self.layers.setCurrentWidget(self.web)
        if self.isVisible():
            self.web.setFocus()
            self.bridge.focusTerm.emit()

    def menu(self, point):
        menu = QMenu(self.web)
        menu.addAction(tr("复制选区") + "\tCtrl+Shift+C", self.bridge.copyRequest.emit)
        menu.addAction(tr("粘贴") + "\tCtrl+Shift+V", self.paste).setEnabled(
            self.running
        )
        menu.addAction(tr("全选"), self.bridge.selectAll.emit)
        menu.addSeparator()
        menu.addAction(tr("清屏") + "\tCtrl+L", self.bridge.clearScreen.emit)
        if self.pane is not None:
            menu.addAction(tr("切到左侧目录"), self.change_dir).setEnabled(
                self.running and self.pane.tree.isEnabled()
            )
        menu.addSeparator()
        menu.addAction(tr("重开"), self.restart_shell).setEnabled(not self.running)
        menu.setAttribute(Qt.WA_DeleteOnClose)
        menu.popup(self.web.mapToGlobal(point))

    def restart_shell(self):
        self.start()

    def begin(self, cols, rows):
        if self.opening and not self.web_ready and not self.closed.is_set():
            self.web_ready = True
            self.outgoing.put_nowait((max(10, cols), max(3, rows)))
            self.reveal()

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
                    tr("确认粘贴"),
                    tr("剪贴板包含换行或控制字符，粘贴可能立即执行命令。继续？"),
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

    def abort_pty(self):
        # get_pty and exec_command may wait for an SSH request acknowledgement.
        # Closing just this channel wakes those waits and leaves the connection intact.
        self.cancel.set()
        with self.pty_lock:
            channel, self.pty = self.pty, None
        if channel is not None and not channel.closed:
            background(channel.close)

    def pump(self, cancel, incoming, outgoing):
        def post(value):
            while not cancel.is_set():
                try:
                    incoming.put(value, timeout=0.1)
                    break
                except queue.Full:
                    pass

        try:
            with self.transport.open_session(timeout=12) as channel:
                with self.pty_lock:
                    if cancel.is_set():
                        return
                    self.pty = channel
                channel.settimeout(12)
                channel.get_pty(term="xterm-256color", width=100, height=28)
                if cancel.is_set():
                    return
                channel.exec_command(self.command)
                post(PTY_READY)
                decode = codecs.getincrementaldecoder("utf8")("replace")
                while not cancel.is_set():
                    for _ in range(16):
                        try:
                            msg = outgoing.get_nowait()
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
                        cancel.wait(0.016)
        except Exception as exc:
            post((str(exc) or type(exc).__name__,))
        finally:
            with self.pty_lock:
                if self.cancel is cancel:
                    self.pty = None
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
        if self.pending >= 3 or not self.web_ready:
            return
        parts = []
        for _ in range(5):
            try:
                text = self.incoming.get_nowait()
            except queue.Empty:
                break
            if text is PTY_READY:
                self.pty_ready = True
                self.reveal()
                continue
            if isinstance(text, tuple):
                if self.opening:
                    self.failed(tr("无法打开 SSH 终端") + " · " + text[0][:180])
                    return
                text = "\r\n" + text[0]
            if text is None:
                self.running = False
                self.timer.stop()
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
        self.running = self.opening = False
        self.abort_pty()
        self.watchdog.stop()
        if self.pane is not None:
            self.pane.stop()
        self.timer.stop()
        if self.web:
            self.web.stop()
            self.web.page().setWebChannel(None)
