"""Connection and experiment editors."""

from pathlib import Path

from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QInputDialog,
    QLineEdit,
    QMessageBox,
    QSpinBox,
)

from fleet import Board, Server, experiment_name, ports
from key_input import BAD_KEY, MAX_INPUT, pasted_signer as signer
from vault import binding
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
        self.owner = parent
        self.servers, self.current = servers, current
        s = current or Server("", "", "")
        self.name = field(
            "" if s.name == s.default_name else s.name, "选填，默认使用 IP-User-Port"
        )
        self.host = field(s.host, "主机名或 IP 地址")
        self.ssh = spin(s.ssh)
        self.user = field(s.user, "SSH 用户名")
        self.auth = choice(
            [
                ("密码登录", "password"),
                ("密钥登录（文件路径）", "key"),
                ("密钥登录（粘贴密钥）", "inline"),
            ],
            s.auth,
        )
        self.password = field(placeholder="输入 SSH 登录密码")
        self.key = field(s.key, "选择本机 SSH 私钥文件")
        self.inline_key = field(placeholder="粘贴完整私钥，包含 BEGIN 和 END 行")
        for secret in (self.password, self.inline_key):
            secret.setEchoMode(QLineEdit.Password)
            secret.setClearButtonEnabled(True)
        self.inline_key.setMaxLength(MAX_INPUT + 1)
        self.interval = spin(s.interval, 300)
        self.interval.setSuffix("  秒")
        f = self.form
        f.addRow("服务器名称（选填）", self.name)
        f.addRow("地址", self.host)
        f.addRow("用户名", self.user)
        f.addRow("SSH 端口", self.ssh)
        f.addRow("登录方式", self.auth)
        f.addRow("SSH 登录密码", self.password)
        row = QHBoxLayout()
        row.addWidget(self.key, 1)
        self.browse = button(row, "浏览", self.pick)
        f.addRow("密钥路径", row)
        row = QHBoxLayout()
        row.addWidget(self.inline_key, 1)
        self.paste_button = button(row, "粘贴", self.paste_key)
        f.addRow("密钥内容", row)
        f.addRow("采样间隔", self.interval)

        def update():
            mode = self.auth.currentData()
            self.clear_secrets()
            for widget, method in [
                (self.password, "password"),
                (self.key, "key"),
                (self.inline_key, "inline"),
            ]:
                widget.setEnabled(mode == method)
                widget.setPlaceholderText(
                    widget.property("prompt")
                    if mode == method
                    else "当前登录方式无需填写"
                )
            self.browse.setEnabled(mode == "key")
            self.paste_button.setEnabled(mode == "inline")

        for widget in (self.password, self.key, self.inline_key):
            widget.setProperty("prompt", widget.placeholderText())
        update()
        self.auth.currentIndexChanged.connect(update)
        for edit in (self.host, self.user):
            edit.textEdited.connect(self.clear_secrets)
        self.ssh.valueChanged.connect(self.clear_secrets)
        self.auto = QCheckBox("保存后立即连接")
        self.auto.setChecked(not current)
        self.box.addWidget(self.auto)
        self.finish("保存服务器")
        for field_widget in (self.host, self.user, self.key):
            field_widget.textChanged.connect(self.refresh_hint)
        self.auth.currentIndexChanged.connect(self.refresh_hint)
        self.ssh.valueChanged.connect(self.refresh_hint)
        self.refresh_hint()

    def saved_node(self):
        if not self.owner.vault_enabled:
            return None
        mode = self.auth.currentData()
        fields = (
            self.host.text().strip(),
            self.ssh.value(),
            self.user.text().strip(),
            mode,
            self.key.text().strip() if mode == "key" else "",
        )
        return next(
            (
                n
                for n in self.owner.nodes
                if n.archived
                and n.server.credential_id
                and not n.skip_vault
                and binding(n.server) == fields
            ),
            None,
        )

    def refresh_hint(self, *_):
        mode = self.auth.currentData()
        if mode in ("password", "inline"):
            widget = self.password if mode == "password" else self.inline_key
            widget.setPlaceholderText(
                "已记住，留空直接连接，输入可更新"
                if self.saved_node()
                else widget.property("prompt")
            )

    def clear_secrets(self, *_):
        self.password.clear()
        self.inline_key.clear()

    def paste_key(self):
        self.inline_key.setText(QApplication.clipboard().text())
        self.inline_key.setFocus()

    def form_secret(self):
        mode = self.auth.currentData()
        if (mode == "password" and not self.password.text()) or (
            mode == "inline" and not self.inline_key.text()
        ):
            node = self.saved_node()
            if node:
                result = self.owner.credentials(node)
                if result is None:
                    raise InterruptedError()
                return result
        if mode == "password":
            if not self.password.text():
                self.password.setFocus()
                raise ValueError("请填写 SSH 登录密码。")
            return self.password.text()
        if mode == "key":
            return None
        text = self.inline_key.text()
        if not text:
            self.inline_key.setFocus()
            raise ValueError("请在密钥内容框粘贴完整的 SSH 私钥。")
        try:
            return signer(text, "")
        except ValueError as exc:
            if str(exc) != BAD_KEY:
                raise
        phrase, ok = QInputDialog.getText(
            self, "解锁 SSH 私钥", "私钥口令", QLineEdit.Password
        )
        if not ok:
            raise InterruptedError()
        return signer(text, phrase)

    def submit(self):
        try:
            self.value = self.read()
            self.login_secret = self.form_secret() if self.auto.isChecked() else None
        except InterruptedError:
            return
        except ValueError as exc:
            QMessageBox.warning(self, "检查连接信息", str(exc))
            return
        self.accept()

    def done(self, code):
        self.clear_secrets()
        super().done(code)

    def pick(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "选择 SSH 私钥", str(Path.home() / ".ssh")
        )
        if path:
            self.key.setText(path)

    def read(self):
        s = Server(
            self.name.text().strip(),
            self.host.text().strip(),
            self.user.text().strip(),
            self.ssh.value(),
            self.auth.currentData(),
            self.key.text().strip() if self.auth.currentData() == "key" else "",
            self.interval.value(),
            self.current.conda if self.current else "",
            self.current.boards if self.current else [],
            self.current.watches if self.current else [],
        )
        s.name = s.name or s.default_name
        s.config().validate()
        for other in self.servers:
            if other is self.current:
                continue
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
        self.owner = parent
        self.current = current
        self.local_used, self.remote_used = ports(servers, server, current)
        b = current or Board("", 0, 0)
        self.name = field(
            "" if b.auto_name else b.name, "选填，默认用日志目录的父目录名"
        )
        self.mode = choice(
            [
                ("启动并转发 TensorBoard", "launch"),
                ("仅转发现有 TensorBoard", "forward"),
            ],
            b.mode,
        )
        self.conda = field(
            server.conda if b.conda is None else b.conda,
            "留空自动查找，或填 ~/miniconda3/bin/conda",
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
            ("Conda 路径", self.conda),
            ("Conda 环境", self.env),
            ("远端日志目录", self.path),
        ]:
            self.form.addRow(caption, widget)

        def port_row(title, field, port, last):
            row = QHBoxLayout()
            row.addWidget(field, 1)
            auto = QCheckBox("自动选择")
            row.addWidget(auto)
            self.form.addRow(title, row)
            auto.setChecked(not port)
            field.setDisabled(not port)
            if not port and last:
                field.setText(str(last))
            auto.toggled.connect(field.setDisabled)
            return auto

        self.remote_auto = port_row(
            "远端服务端口", self.remote, b.remote, b.last_remote
        )
        self.local_auto = port_row("本地访问端口", self.local, b.local, b.last_local)
        checks = QHBoxLayout()
        checks.addStretch()
        button(checks, "端口检测", self.inspect, "link", "tasks")
        self.box.addLayout(checks)

        def update():
            self.env.setEnabled(self.mode.currentData() == "launch")
            self.conda.setEnabled(self.env.isEnabled())
            self.path.setEnabled(self.env.isEnabled())
            self.name.setPlaceholderText(
                "自动 · " + experiment_name(self.path.text().strip())
                if self.env.isEnabled()
                else "TensorBoard"
            )
            self.remote.setPlaceholderText(
                "自动选择"
                if self.env.isEnabled()
                else "自动识别已有实例，未找到时尝试 6006"
            )

        self.mode.currentIndexChanged.connect(update)
        self.path.textChanged.connect(update)
        update()
        self.auto = QCheckBox("保存后启动此任务")
        self.auto.setChecked(not current)
        self.box.addWidget(self.auto)
        self.finish("保存任务")

    def ports_only(self):
        self.setWindowTitle("修改端口")
        for widget in (self.mode, self.name, self.conda, self.env, self.path):
            widget.setEnabled(False)
        self.auto.hide()

    def inspect(self):
        from tasks.task_panel import port_dialog

        n = next(
            (n for n in self.owner.nodes if n.server is self.server and n.active), None
        )
        if not n:
            return

        def apply(remote, local, forward):
            for edit, auto, p in (
                (self.remote, self.remote_auto, remote),
                (self.local, self.local_auto, local),
            ):
                if p:
                    auto.setChecked(False)
                    edit.setText(str(p))
            if forward:
                self.mode.setCurrentIndex(self.mode.findData("forward"))

        port_dialog(
            self,
            self.owner,
            n,
            int(self.remote.text() or 0),
            int(self.local.text() or 0),
            apply,
        )

    def read(self):
        for field, auto in [
            (self.local, self.local_auto),
            (self.remote, self.remote_auto),
        ]:
            if not auto.isChecked() and (
                not field.text().isascii()
                or not field.text().isdigit()
                or not 1 <= int(field.text()) <= 65535
            ):
                raise ValueError("请输入 1 至 65535 的端口号，或勾选自动选择。")
        mode = self.mode.currentData()
        path = self.path.text().strip()
        b = Board(
            self.name.text().strip(),
            0 if self.local_auto.isChecked() else int(self.local.text()),
            0 if self.remote_auto.isChecked() else int(self.remote.text()),
            self.env.text().strip(),
            path,
            mode,
            self.conda.text().strip(),
        )
        if self.current:
            b.last_local, b.last_remote = (
                self.current.last_local,
                self.current.last_remote,
            )
        self.server.config(b).validate()
        if b.local and b.local in self.local_used:
            raise ValueError("此本地端口已分配给其他任务。")
        if b.remote and b.remote in self.remote_used:
            raise ValueError("该服务器上的远端端口已分配给其他任务。")
        return b
