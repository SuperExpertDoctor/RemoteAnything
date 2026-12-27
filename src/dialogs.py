"""Connection and experiment editors."""

from i18n import tr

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
from vault import VaultError, binding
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
        button(row, tr("取消"), self.reject)
        button(row, text, self.submit, "primary").setDefault(True)

    def submit(self):
        try:
            self.value = self.read()
        except ValueError as e:
            QMessageBox.warning(self, tr("请检查配置"), str(e))
            return
        self.accept()


class ServerEditor(Editor):
    def __init__(self, parent, servers, current=None):
        super().__init__(
            parent,
            tr("编辑服务器") if current else tr("添加服务器"),
            tr("每台服务器只需连接一次，GPU 和各个 TensorBoard 任务共用此连接。"),
        )
        self.owner = parent
        self.servers, self.current = servers, current
        s = current or Server("", "", "")
        self.name = field(
            "" if s.name == s.default_name else s.name,
            tr("选填，默认使用 IP-User-Port"),
        )
        self.host = field(s.host, tr("主机名或 IP 地址"))
        self.ssh = spin(s.ssh)
        self.user = field(s.user, tr("SSH 用户名"))
        self.auth = choice(
            [
                (tr("密码登录"), "password"),
                (tr("密钥登录（文件路径）"), "key"),
                (tr("密钥登录（粘贴密钥）"), "inline"),
            ],
            s.auth,
        )
        self.password = field(placeholder=tr("输入 SSH 登录密码"))
        self.key = field(s.key, tr("选择本机 SSH 私钥文件"))
        self.inline_key = field(placeholder=tr("粘贴完整私钥，包含 BEGIN 和 END 行"))
        for secret in (self.password, self.inline_key):
            secret.setEchoMode(QLineEdit.Password)
            secret.setClearButtonEnabled(True)
        self.inline_key.setMaxLength(MAX_INPUT + 1)
        self.interval = spin(s.interval, 300)
        self.interval.setSuffix(tr("  秒"))
        f = self.form
        f.addRow(tr("服务器名称（选填）"), self.name)
        f.addRow(tr("地址"), self.host)
        f.addRow(tr("用户名"), self.user)
        f.addRow(tr("SSH 端口"), self.ssh)
        f.addRow(tr("登录方式"), self.auth)
        f.addRow(tr("SSH 登录密码"), self.password)
        row = QHBoxLayout()
        row.addWidget(self.key, 1)
        self.browse = button(row, tr("浏览"), self.pick)
        f.addRow(tr("密钥路径"), row)
        row = QHBoxLayout()
        row.addWidget(self.inline_key, 1)
        self.paste_button = button(row, tr("粘贴"), self.paste_key)
        f.addRow(tr("密钥内容"), row)
        paste_row = row
        self.phrase = field(placeholder=tr("加密密钥的解锁口令（选填）"))
        self.phrase.setEchoMode(QLineEdit.Password)
        self.phrase.setClearButtonEnabled(True)
        f.addRow(tr("私钥口令"), self.phrase)
        self.filled = None
        f.addRow(tr("采样间隔"), self.interval)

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
                    else tr("当前登录方式无需填写")
                )
            f.setRowVisible(self.phrase, mode in ("key", "inline"))
            self.browse.setEnabled(mode == "key")
            self.paste_button.setEnabled(mode == "inline")

        for widget in (self.password, self.key, self.inline_key):
            widget.setProperty("prompt", widget.placeholderText())
        update()
        self.auth.currentIndexChanged.connect(update)
        for edit in (self.host, self.user):
            edit.textChanged.connect(self.clear_secrets)
        self.key.textChanged.connect(self.clear_secrets)
        for secret in (self.password, self.inline_key, self.phrase):
            secret.textEdited.connect(self.manual_secret)
        self.ssh.valueChanged.connect(self.clear_secrets)
        self.auto = QCheckBox(tr("保存后立即连接"))
        self.auto.setChecked(not current)
        self.box.addWidget(self.auto)

        # Saving an offline profile stores parameters only. Never silently discard
        # a password the user entered into what looks like an active field.
        def login_fields():
            if not self.auto.isChecked():
                self.clear_secrets()
            for widget in (self.password, paste_row, self.phrase):
                f.setRowVisible(
                    widget,
                    self.auto.isChecked()
                    and (
                        widget is not self.phrase
                        or self.auth.currentData() in ("key", "inline")
                    ),
                )

        self.auto.toggled.connect(login_fields)
        self.auth.currentIndexChanged.connect(login_fields)
        login_fields()
        self.finish(tr("保存服务器"))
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
                tr("已记住，留空直接连接，输入可更新")
                if self.saved_node()
                else widget.property("prompt")
            )

    def manual_secret(self, *_):
        self.filled = None

    def fill_secrets(self, node):
        self.clear_secrets()
        if not node or self.saved_node() is not node:
            return
        try:
            stored = self.owner.vault.read(node.server)
        except VaultError:
            # Leave the form editable. A connection attempt can retry the vault.
            return
        if not stored or self.saved_node() is not node:
            return
        mode = node.server.auth
        if mode == "inline":
            self.inline_key.setText(stored.value.text)
            self.phrase.setText(stored.value.phrase)
        elif mode == "key":
            self.phrase.setText(stored.value)
        else:
            self.password.setText(stored.value)
        self.filled = (node, node.server.credential_id, stored)

    def clear_secrets(self, *_):
        self.filled = None
        self.phrase.setText("")
        self.password.setText("")
        self.inline_key.setText("")

    def paste_key(self):
        self.clear_secrets()
        self.inline_key.setText(QApplication.clipboard().text())
        self.inline_key.setFocus()

    def form_secret(self):
        mode = self.auth.currentData()
        if self.filled:
            node, slot, stored = self.filled
            if self.saved_node() is not node or node.server.credential_id != slot:
                self.clear_secrets()
            elif (
                mode == "password"
                and self.password.text() == stored.value
                or mode == "key"
                and self.phrase.text() == stored.value
                or mode == "inline"
                and self.inline_key.text() == stored.value.text
                and self.phrase.text() == stored.value.phrase
            ):
                return stored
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
                raise ValueError(tr("请填写 SSH 登录密码。"))
            return self.password.text()
        if mode == "key":
            return self.phrase.text() or None
        text = self.inline_key.text()
        if not text:
            self.inline_key.setFocus()
            raise ValueError(tr("请在密钥内容框粘贴完整的 SSH 私钥。"))
        if self.phrase.text():
            return signer(text, self.phrase.text())
        try:
            return signer(text, "")
        except ValueError as exc:
            if str(exc) != BAD_KEY:
                raise
        phrase, ok = QInputDialog.getText(
            self, tr("解锁 SSH 私钥"), tr("私钥口令"), QLineEdit.Password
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
            QMessageBox.warning(self, tr("检查连接信息"), str(exc))
            return
        self.accept()

    def done(self, code):
        self.clear_secrets()
        super().done(code)

    def pick(self):
        path, _ = QFileDialog.getOpenFileName(
            self, tr("选择 SSH 私钥"), str(Path.home() / ".ssh")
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
                    tr("此 SSH 账户已经存在，请在该服务器下直接添加日志目录。")
                )
        return s


class PasteKeyDialog(QDialog):
    def __init__(self, parent, server):
        super().__init__(parent)
        self.result_key = None
        self.setWindowTitle(tr("粘贴 SSH 私钥"))
        self.resize(540, 330)
        box = layout(self, True, 22, 10)
        label(box, tr("粘贴 SSH 私钥"), 20, weight=700)
        label(
            box,
            f"{server.name}   ·   {server.user}@{server.host}:{server.ssh}",
            13,
            GRAY,
            wrap=True,
        )
        label(
            box,
            tr("复制完整私钥，包含 BEGIN 和 END 两行。支持 OpenSSH 和 PEM 格式。"),
            13,
            GRAY,
            wrap=True,
        )
        row = QHBoxLayout()
        box.addLayout(row)
        self.key = field(placeholder=tr("按 Ctrl+V 粘贴完整私钥"))
        self.key.setEchoMode(QLineEdit.Password)
        self.key.setMaxLength(MAX_INPUT + 1)
        self.key.setClearButtonEnabled(True)
        row.addWidget(self.key, 1)
        button(row, tr("从剪贴板粘贴"), self.paste)
        label(box, tr("私钥口令"), 13, weight=600)
        self.pw = field(placeholder=tr("未加密的私钥请留空"))
        self.pw.setEchoMode(QLineEdit.Password)
        box.addWidget(self.pw)
        line(box)
        actions = QHBoxLayout()
        box.addLayout(actions)
        actions.addStretch()
        button(actions, tr("取消"), self.reject)
        button(actions, tr("连接"), self.submit, "primary").setDefault(True)

    def paste(self):
        self.key.setText(QApplication.clipboard().text())
        self.pw.setFocus()

    def submit(self):
        try:
            self.result_key = signer(self.key.text(), self.pw.text())
        except ValueError as exc:
            self.pw.clear()
            self.pw.setFocus()
            QMessageBox.warning(self, tr("私钥验证失败"), str(exc))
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
            tr("编辑监视任务") if current else tr("添加日志目录"),
            tr("{0}  ·  {1}@{2}   /   每个任务使用独立端口。").format(
                server.name, server.user, server.host
            ),
        )
        self.resize(620, 450)
        self.server = server
        self.owner = parent
        self.current = current
        self.local_used, self.remote_used = ports(servers, server, current)
        b = current or Board("", 0, 0)
        self.name = field(
            "" if b.auto_name else b.name, tr("选填，默认用日志目录的父目录名")
        )
        self.mode = choice(
            [
                (tr("tmux 后台常驻"), "tmux"),
                (tr("SSH 直连"), "direct"),
                (tr("仅转发现有 TensorBoard"), "forward"),
            ],
            b.runtime if b.mode == "launch" else "forward",
        )
        self.conda = field(
            server.conda if b.conda is None else b.conda,
            tr("留空自动查找，或填 ~/miniconda3/bin/conda"),
        )
        self.env = field(b.env, tr("环境名或绝对路径"))
        self.path = field(b.logdir, "/data/experiment/runs")
        self.remote = field(str(b.remote or ""), tr("自动选择"))
        self.local = field(str(b.local or ""), tr("自动选择"))
        from PySide6.QtGui import QIntValidator

        for w in [self.remote, self.local]:
            w.setValidator(QIntValidator(1, 65535, w))
            w.setClearButtonEnabled(True)
        for caption, widget in [
            (tr("任务名称"), self.name),
            (tr("启动方式"), self.mode),
            (tr("Conda 路径"), self.conda),
            (tr("Conda 环境"), self.env),
            (tr("远端日志目录"), self.path),
        ]:
            if widget is self.path:
                row = QHBoxLayout()
                row.addWidget(widget, 1)
                self.browse_button = button(row, tr("浏览"), self.browse, "", "folder")
                self.form.addRow(caption, row)
            else:
                self.form.addRow(caption, widget)

        def port_row(title, field, port, last):
            row = QHBoxLayout()
            row.addWidget(field, 1)
            auto = QCheckBox(tr("自动选择"))
            row.addWidget(auto)
            self.form.addRow(title, row)
            auto.setChecked(not port)
            field.setDisabled(not port)
            if not port and last:
                field.setText(str(last))
            auto.toggled.connect(field.setDisabled)
            return auto

        self.remote_auto = port_row(
            tr("远端服务端口"), self.remote, b.remote, b.last_remote
        )
        self.local_auto = port_row(
            tr("本地访问端口"), self.local, b.local, b.last_local
        )
        checks = QHBoxLayout()
        self.scan_button = button(checks, tr("扫描并预览"), self.scan, "link", "chart")
        checks.addStretch()
        button(checks, tr("端口检测"), self.inspect, "link", "tasks")
        self.box.addLayout(checks)

        def update():
            self.env.setEnabled(self.mode.currentData() != "forward")
            self.conda.setEnabled(self.env.isEnabled())
            self.path.setEnabled(self.env.isEnabled())
            self.browse_button.setEnabled(self.env.isEnabled())
            self.scan_button.setEnabled(self.env.isEnabled())
            self.name.setPlaceholderText(
                tr("自动 · ") + experiment_name(self.path.text().strip())
                if self.env.isEnabled()
                else "TensorBoard"
            )
            self.remote.setPlaceholderText(
                tr("自动选择")
                if self.env.isEnabled()
                else tr("自动识别已有实例，未找到时尝试 6006")
            )

        self.mode.currentIndexChanged.connect(update)
        self.path.textChanged.connect(update)
        update()
        self.auto = QCheckBox(tr("保存后启动 TensorBoard 并建立端口映射"))
        self.auto.setChecked(False)
        self.box.addWidget(self.auto)

        self.finish(tr("保存任务"))

    def scan(self):
        from training.scan import preview

        n = next(
            (n for n in self.owner.nodes if n.server is self.server and n.active), None
        )
        path = self.path.text().strip()
        if not path:
            self.path.setFocus()
            return
        if n and n.conn:
            preview(self, n.conn.transport, path)

    def browse(self):
        from gitgraph.panel import Directory

        n = next(
            (n for n in self.owner.nodes if n.server is self.server and n.active), None
        )
        if not n or not n.conn:
            return
        dlg = Directory(self, n.conn.transport, self.path.text().strip() or ".")
        if dlg.exec():
            self.path.setText(dlg.chosen())
        dlg.deleteLater()

    def ports_only(self):
        self.scan_button.setEnabled(False)
        self.browse_button.setEnabled(False)
        self.setWindowTitle(tr("修改端口"))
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
                raise ValueError(tr("请输入 1 至 65535 的端口号，或勾选自动选择。"))
        runtime = self.mode.currentData()
        mode = "forward" if runtime == "forward" else "launch"
        path = self.path.text().strip()
        b = Board(
            self.name.text().strip(),
            0 if self.local_auto.isChecked() else int(self.local.text()),
            0 if self.remote_auto.isChecked() else int(self.remote.text()),
            self.env.text().strip(),
            path,
            mode,
            self.conda.text().strip(),
            runtime=runtime if mode == "launch" else "tmux",
        )
        if self.current and b.logdir == self.current.logdir:
            b.previous = self.current.previous
            b.last_open = self.current.last_open
            b.last_success = self.current.last_success
            b.good_env = self.current.good_env or (
                self.current.env if self.current.last_remote else ""
            )
            b.good_conda = (
                self.current.good_conda if self.current.good_env else self.current.conda
            )
            b.last_local, b.last_remote = (
                self.current.last_local,
                self.current.last_remote,
            )
        self.server.config(b).validate()
        if b.local and b.local in self.local_used:
            raise ValueError(tr("此本地端口已分配给其他任务。"))
        if b.remote and b.remote in self.remote_used:
            raise ValueError(tr("该服务器上的远端端口已分配给其他任务。"))
        return b
