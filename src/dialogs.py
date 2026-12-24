"""Connection and experiment editors."""

from pathlib import Path, PurePosixPath

from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLineEdit,
    QMessageBox,
    QSpinBox,
)

from fleet import Board, Server, ports
from key_input import MAX_INPUT, signer
from visual import GRAY, button, label, layout, line


def field(value="", placeholder=""):
    w = QLineEdit(value)
    w.setPlaceholderText(placeholder)
    w.setMinimumWidth(130)
    return w


def spin(value, limit=65535):
    w = QSpinBox()
    w.setButtonSymbols(QSpinBox.NoButtons)
    w.setRange(1, limit)
    w.setValue(value)
    return w


def choice(items, current):
    w = QComboBox()
    for k, v in items:
        w.addItem(k, v)
    w.setCurrentIndex(max(0, w.findData(current)))
    return w


class Editor(QDialog):
    def __init__(self, parent, title, caption):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.resize(512, 350)
        self.box = layout(self, True, 22, 12)
        label(self.box, title, 21, weight=700)
        label(self.box, caption, 13, GRAY, wrap=True)
        self.form = QFormLayout()
        self.form.setVerticalSpacing(10)
        self.form.setHorizontalSpacing(18)
        self.box.addLayout(self.form)
        self.form.setFieldGrowthPolicy(QFormLayout.AllNonFixedFieldsGrow)

    def finish(self, text):
        line(self.box)
        row = QHBoxLayout()
        self.box.addLayout(row)
        row.addStretch()
        button(row, "取消", self.reject)
        button(row, text, self.submit, "primary").setDefault(True)

    def submit(self):
        try:
            self.value = self.read()
        except ValueError as e:
            QMessageBox.warning(self, "请检查配置", str(e))
            return
        self.accept()


class ServerEditor(Editor):
    def __init__(self, parent, servers, current=None):
        super().__init__(
            parent,
            "编辑服务器" if current else "添加服务器",
            "每台服务器只需连接一次，GPU 和各个 TensorBoard 任务共用此连接。",
        )
        self.servers, self.current = servers, current
        s = current or Server("", "", "")
        self.name = field(s.name, "例如 训练机 A，留空时使用主机名")
        self.group = field(s.group, "例如 视觉组、实验室，留空为未分组")
        self.group.setMaxLength(45)
        self.reconnect = QCheckBox("意外断线后自动重连")
        self.reconnect.setChecked(s.reconnect)
        self.reconnect.setToolTip(
            "仅在本次会话的内存中保留认证信息，手动断开或退出即释放。"
        )
        self.host = field(s.host, "主机名或 IP 地址")
        self.ssh = spin(s.ssh)
        self.ssh.setMaximumWidth(100)
        self.user = field(s.user, "SSH 用户名")
        self.auth = choice(
            [
                ("密码登录", "password"),
                ("SSH 私钥文件", "key"),
                ("粘贴私钥", "inline"),
                ("SSH Agent", "agent"),
            ],
            s.auth,
        )
        self.key = field(s.key, "选择本机的 SSH 私钥文件")
        self.conda = field(s.conda, "自动查找，或填 ~/miniconda3/bin/conda")
        self.interval = spin(s.interval, 300)
        self.interval.setSuffix("  秒")
        f = self.form
        f.addRow("服务器别名", self.name)
        f.addRow("服务器分组", self.group)
        row = QHBoxLayout()
        row.addWidget(self.host, 1)
        row.addWidget(self.ssh)
        f.addRow("地址与端口", row)
        f.addRow("用户名", self.user)
        f.addRow("登录方式", self.auth)
        row = QHBoxLayout()
        row.addWidget(self.key, 1)
        browse = button(row, "浏览", self.pick)
        f.addRow("私钥文件", row)
        f.addRow("Conda 路径", self.conda)
        f.addRow("采样间隔", self.interval)
        f.addRow("", self.reconnect)

        hint = label(self.box, "", 12, GRAY, wrap=True)

        def update():
            active = self.auth.currentData() == "key"
            self.key.setEnabled(active)
            browse.setEnabled(active)
            f.setRowVisible(row, active)
            hint.setText(
                "连接时粘贴私钥，开启自动重连时仅在本次会话内存中保留签名密钥。"
                if self.auth.currentData() == "inline"
                else "密码和口令不落盘。开启自动重连时仅在本次会话内存中保留凭据。"
            )

        update()
        self.auth.currentIndexChanged.connect(update)
        self.auto = QCheckBox("保存后立即连接")
        self.auto.setChecked(not current)
        self.box.addWidget(self.auto)
        self.finish("保存服务器")

    def pick(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "选择 SSH 私钥", str(Path.home() / ".ssh")
        )
        if path:
            self.key.setText(path)

    def read(self):
        name = self.name.text().strip() or self.host.text().strip()
        s = Server(
            name,
            self.host.text().strip(),
            self.user.text().strip(),
            self.ssh.value(),
            self.auth.currentData(),
            self.key.text().strip() if self.auth.currentData() == "key" else "",
            self.interval.value(),
            self.conda.text().strip(),
            self.current.boards if self.current else [],
            self.group.text().strip(),
            self.reconnect.isChecked(),
            self.current.watches if self.current else [],
        )
        s.config().validate()
        for other in self.servers:
            if other is self.current:
                continue
            if other.name == s.name:
                raise ValueError("此显示名称已使用，请为服务器设置不同名称。")
            if (other.host.lower(), other.ssh, other.user) == (
                s.host.lower(),
                s.ssh,
                s.user,
            ):
                raise ValueError(
                    "此 SSH 账户已经存在，请在该服务器下直接添加日志目录。"
                )
        return s


class PasteKeyDialog(QDialog):
    def __init__(self, parent, server):
        super().__init__(parent)
        self.result_key = None
        self.setWindowTitle("粘贴 SSH 私钥")
        self.resize(540, 330)
        box = layout(self, True, 22, 10)
        label(box, "粘贴 SSH 私钥", 20, weight=700)
        label(
            box,
            f"{server.name}   ·   {server.user}@{server.host}:{server.ssh}",
            13,
            GRAY,
            wrap=True,
        )
        label(
            box,
            "复制完整私钥，包含 BEGIN 和 END 两行。支持 OpenSSH 和 PEM 格式。",
            13,
            GRAY,
            wrap=True,
        )
        row = QHBoxLayout()
        box.addLayout(row)
        self.key = field(placeholder="按 Ctrl+V 粘贴完整私钥")
        self.key.setEchoMode(QLineEdit.Password)
        self.key.setMaxLength(MAX_INPUT + 1)
        self.key.setClearButtonEnabled(True)
        row.addWidget(self.key, 1)
        button(row, "从剪贴板粘贴", self.paste)
        label(box, "私钥口令", 13, weight=600)
        self.pw = field(placeholder="未加密的私钥请留空")
        self.pw.setEchoMode(QLineEdit.Password)
        box.addWidget(self.pw)
        label(
            box,
            "私钥和口令仅用于本次连接，不写入配置、日志或临时文件。",
            12,
            GRAY,
            wrap=True,
        )
        line(box)
        actions = QHBoxLayout()
        box.addLayout(actions)
        actions.addStretch()
        button(actions, "取消", self.reject)
        button(actions, "连接", self.submit, "primary").setDefault(True)

    def paste(self):
        self.key.setText(QApplication.clipboard().text())
        self.pw.setFocus()

    def submit(self):
        try:
            self.result_key = signer(self.key.text(), self.pw.text())
        except ValueError as exc:
            self.pw.clear()
            self.pw.setFocus()
            QMessageBox.warning(self, "私钥验证失败", str(exc))
            return
        self.accept()

    def done(self, code):
        self.key.setText("")
        self.pw.setText("")
        super().done(code)

    @classmethod
    def request(cls, parent, server):
        dialog = cls(parent, server)
        try:
            if dialog.exec():
                return dialog.result_key
        finally:
            dialog.result_key = None
            dialog.deleteLater()


class BoardEditor(Editor):
    def __init__(self, parent, servers, server, current=None):
        super().__init__(
            parent,
            "编辑监视任务" if current else "添加日志目录",
            f"{server.name}  ·  {server.user}@{server.host}   /   每个任务使用独立端口。",
        )
        self.server = server
        self.local_used, self.remote_used = ports(servers, server, current)
        b = current or Board("", 0, 0)
        self.name = field(b.name, "例如 基线实验，留空时使用目录名")
        self.mode = choice(
            [
                ("启动并转发 TensorBoard", "launch"),
                ("仅转发现有 TensorBoard", "forward"),
            ],
            b.mode,
        )
        self.env = field(b.env, "环境名或绝对路径")
        self.path = field(b.logdir, "/data/experiment/runs")
        self.remote = field(str(b.remote or ""), "自动选择")
        self.local = field(str(b.local or ""), "自动选择")
        from PySide6.QtGui import QIntValidator

        for w in [self.remote, self.local]:
            w.setValidator(QIntValidator(1, 65535, w))
            w.setClearButtonEnabled(True)
        for caption, widget in [
            ("任务名称", self.name),
            ("启动方式", self.mode),
            ("Conda 环境", self.env),
            ("远端日志目录", self.path),
            ("远端服务端口", self.remote),
            ("本地访问端口", self.local),
        ]:
            self.form.addRow(caption, widget)

        def update():
            self.env.setEnabled(self.mode.currentData() == "launch")
            self.path.setEnabled(self.env.isEnabled())
            self.remote.setPlaceholderText(
                "自动选择"
                if self.env.isEnabled()
                else "自动识别已有实例，未找到时尝试 6006"
            )

        self.mode.currentIndexChanged.connect(update)
        update()
        self.auto = QCheckBox("保存后启动此任务")
        self.auto.setChecked(not current)
        self.box.addWidget(self.auto)
        self.finish("保存任务")

    def read(self):
        mode = self.mode.currentData()
        path = self.path.text().strip()
        name = self.name.text().strip() or (
            PurePosixPath(path).name if mode == "launch" else ""
        )
        b = Board(
            name or "TensorBoard",
            int(self.local.text().strip() or 0),
            int(self.remote.text().strip() or 0),
            self.env.text().strip(),
            path,
            mode,
        )
        self.server.config(b).validate()
        if b.local and b.local in self.local_used:
            raise ValueError("此本地端口已分配给其他任务。")
        if b.remote and b.remote in self.remote_used:
            raise ValueError("该服务器上的远端端口已分配给其他任务。")
        return b
