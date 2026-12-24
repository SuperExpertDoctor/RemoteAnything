"""Open a forwarded TensorBoard in the local browser and per-session instructions."""

from i18n import tr

import shlex

from PySide6.QtCore import QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QApplication, QDialog, QMessageBox, QPlainTextEdit

from visual import INK, button, frame, label, layout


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
    text = tr(
        "1. 当前连接\n\n远端主机    {0}@{1}    SSH {2}\n端口转发    本地 {3} → 远端 {4}\n本地地址    {5}\n\n本次隧道已经建立。点击「在本地浏览器打开」或复制上面的地址。\n保持 RemoteAnything 的服务器连接和监视任务开启。"
    ).format(cfg.user, cfg.host, cfg.ssh, cfg.local, cfg.remote, cfg.url)
    if cfg.mode == "launch":
        text += tr(
            "\n\n2. 如需脱离软件手动启动\n\n先停止软件中的任务，释放端口。在远端已初始化 Conda 的 Bash 终端运行以下命令。"
        )
        if cfg.conda:
            text += tr("\nConda 安装路径    {0}").format(cfg.conda)

        def arg(s):
            if s.startswith("~/"):
                return '"$HOME"/' + shlex.quote(s[2:])
            if s == "~":
                return '"$HOME"'
            return shlex.quote(s)

        text += tr(
            '\n\ncd "$HOME"\nconda activate {0}\npython -m tensorboard.main --host 127.0.0.1 --port {1} --logdir {2}\n\n保持此终端运行。若上述端口已被占用，请在启动和转发命令中同步更换。'
        ).format(arg(cfg.env), cfg.remote, arg(cfg.logdir))
    else:
        text += tr(
            "\n\n2. 转发现有实例\n\n先停止本软件的转发任务。保持服务器上已有的 TensorBoard 运行。"
        )
    text += tr("\n\n3. 在本机 PowerShell 中手动转发\n\n") + " ".join(ssh)
    text += tr("\n\n按提示完成 SSH 登录，保持 PowerShell 窗口打开。")
    if cfg.auth == "inline":
        text += tr(
            "当前使用粘贴私钥登录，手动连接请使用本地私钥文件（-i）或 SSH Agent。"
        )
    return text + tr("\n浏览器访问 {0} 。结束时在转发窗口按 Ctrl+C。").format(cfg.url)


def show_board(parent, j):
    if not j.worker or j.state != "运行中":
        return
    url = j.worker.cfg.url
    if not QDesktopServices.openUrl(QUrl(url)):
        QMessageBox.warning(
            parent, tr("无法打开浏览器"), tr("请在本地浏览器访问 {0}").format(url)
        )


def show_guide(parent, j):
    d = QDialog(parent)
    d.setWindowTitle(tr("TensorBoard 远程连接教程"))
    d.resize(740, 540)
    box = layout(d, True, 16, 12)
    label(box, tr("远程连接教程"), 19, INK, 700)
    view = QPlainTextEdit()
    view.setReadOnly(True)
    view.setPlainText(j.instructions)
    box.addWidget(view)
    row = frame(box)
    button(
        row,
        tr("复制教程"),
        lambda: QApplication.clipboard().setText(view.toPlainText()),
        "",
        "copy",
    )
    row.addStretch()
    button(
        row, tr("在本地浏览器打开"), lambda: show_board(parent, j), "primary", "open"
    )
    button(row, tr("关闭"), d.reject)
    d.exec()
    d.deleteLater()
