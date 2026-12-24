"""Embedded loopback TensorBoard and per-session instructions."""

import shlex
import webbrowser

from PySide6.QtCore import Qt, QUrl
from PySide6.QtWebEngineCore import QWebEnginePage, QWebEngineSettings
from PySide6.QtWebEngineWidgets import QWebEngineView
from PySide6.QtWidgets import QApplication, QDialog, QPlainTextEdit

from visual import GRAY, INK, button, frame, label, layout


def guide(cfg):
    ssh = ["ssh", "-p", str(cfg.ssh)]
    if cfg.auth == "key":
        ssh += ["-i", '"' + cfg.key.replace('"', "") + '"']
    ssh += [
        "-o",
        "ExitOnForwardFailure=yes",
        "-N",
        "-L",
        f"127.0.0.1:{cfg.local}:127.0.0.1:{cfg.remote}",
        f"{cfg.user}@{cfg.host}",
    ]
    text = f"""1. 当前连接

远端主机    {cfg.user}@{cfg.host}    SSH {cfg.ssh}
端口转发    本地 {cfg.local} → 远端 {cfg.remote}
本地地址    {cfg.url}

本次隧道已经建立。点击「软件内打开」或在本机浏览器访问上面的地址。
保持 RemoteAnything 的服务器连接和监视任务开启。"""
    if cfg.mode == "launch":
        text += """

2. 如需脱离软件手动启动

先停止软件中的任务，释放端口。在远端已初始化 Conda 的 Bash 终端运行以下命令。"""
        if cfg.conda:
            text += f"\nConda 安装路径    {cfg.conda}"

        def arg(s):
            if s.startswith("~/"):
                return '"$HOME"/' + shlex.quote(s[2:])
            if s == "~":
                return '"$HOME"'
            return shlex.quote(s)

        text += f"""

cd "$HOME"
conda activate {arg(cfg.env)}
python -m tensorboard.main --host 127.0.0.1 --port {cfg.remote} --logdir {arg(cfg.logdir)}

保持此终端运行。若上述端口已被占用，请在启动和转发命令中同步更换。"""
    else:
        text += "\n\n2. 转发现有实例\n\n先停止本软件的转发任务。保持服务器上已有的 TensorBoard 运行。"
    text += "\n\n3. 在本机 PowerShell 中手动转发\n\n" + " ".join(ssh)
    text += "\n\n按提示完成 SSH 登录，保持 PowerShell 窗口打开。"
    if cfg.auth == "inline":
        text += "当前使用粘贴私钥登录，手动连接请使用本地私钥文件（-i）或 SSH Agent。"
    return text + f"\n浏览器访问 {cfg.url} 。结束时在转发窗口按 Ctrl+C。"


class LocalPage(QWebEnginePage):
    def __init__(self, url, parent):
        super().__init__(parent)
        self.port = QUrl(url).port()

    def acceptNavigationRequest(self, url, kind, main):
        return (
            url.scheme() == "http"
            and url.host() == "127.0.0.1"
            and url.port() == self.port
        ) or (not main and url.scheme() in ("blob", "data", "about"))


class BoardView(QDialog):
    def __init__(self, parent, j):
        super().__init__(parent)
        self.setWindowTitle("RemoteAnything   /   TensorBoard    ·    " + j.board.name)
        self.setAttribute(Qt.WA_DeleteOnClose)
        self.setWindowFlag(Qt.WindowMaximizeButtonHint, True)
        self.resize(
            min(1320, parent.screen().availableGeometry().width() - 48),
            min(850, parent.screen().availableGeometry().height() - 72),
        )
        box = layout(self, True, 12, 10)
        row = frame(box)
        label(row, j.board.name, 16, INK, 650, 1)
        url = j.worker.cfg.url
        label(row, url, 13, GRAY)
        button(row, "刷新", lambda: self.web.reload(), "", "refresh")
        button(row, "连接教程", lambda: show_guide(self, j))
        button(row, "外部浏览器", lambda: webbrowser.open(url), "", "open")
        self.web = QWebEngineView()
        self.web.setPage(LocalPage(url, self.web))
        self.web.settings().setAttribute(
            QWebEngineSettings.WebAttribute.LocalContentCanAccessFileUrls, False
        )
        box.addWidget(self.web, 1)
        self.web.load(QUrl(url))


def show_board(parent, j):
    if j.viewer is not None:
        j.viewer.showNormal()
        j.viewer.raise_()
        j.viewer.activateWindow()
    elif j.worker and j.state == "运行中":
        j.viewer = BoardView(parent, j)
        j.viewer.finished.connect(lambda _: setattr(j, "viewer", None))
        j.viewer.show()


def show_guide(parent, j):
    d = QDialog(parent)
    d.setWindowTitle("TensorBoard 远程连接教程")
    d.resize(740, 540)
    box = layout(d, True, 16, 12)
    label(box, "远程连接教程", 19, INK, 700)
    view = QPlainTextEdit()
    view.setReadOnly(True)
    view.setPlainText(j.instructions)
    box.addWidget(view)
    row = frame(box)
    button(
        row,
        "复制教程",
        lambda: QApplication.clipboard().setText(view.toPlainText()),
        "",
        "copy",
    )
    row.addStretch()
    if not isinstance(parent, BoardView):
        button(
            row,
            "软件内打开",
            lambda: (d.accept(), show_board(parent, j)),
            "primary",
            "open",
        )
    button(row, "关闭", d.reject)
    d.exec()
    d.deleteLater()
