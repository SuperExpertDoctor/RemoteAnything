"""Start one remote job, with no commands or credentials saved in the archive."""

import posixpath
import shlex
import time

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDialog,
    QLineEdit,
    QTreeWidgetItem,
)

from adaptive import confirm_action, details
from files import Pane
from i18n import tr
from tasks.operations import remote
from tasks.process_watch import add_rule
from tasks.task_panel import RequestPanel, tree
from visual import BLUE, GRAY, INK, RED, TEAL, button, frame, label, layout, tone


class Launcher(QDialog):
    def __init__(self, w, n):
        super().__init__(w)
        self.w, self.n = w, n
        self.generation = n.generation
        self.setWindowTitle(tr("启动远端脚本"))
        self.resize(660, 463)
        self.setSizeGripEnabled(True)
        self.tools = {}
        self.probing = False
        self.workspace = None
        box = layout(self, True, 18, 10)
        label(box, tr("启动远端脚本"), 18, INK, 650)
        label(box, n.server.display, 13, BLUE, 550, wrap=True)
        self.panel = RequestPanel(w, n)
        box.addWidget(self.panel, 1)
        fields = self.panel.box

        def edit(title, hint, browse=None):
            row = frame(fields)
            label(row, title, 13, INK).setMinimumWidth(98)
            v = QLineEdit()
            v.setMaxLength(4096)
            v.setPlaceholderText(hint)
            row.addWidget(v, 1)
            if browse:
                button(row, "", browse, "icon", "folder", tr("浏览"))
            return v

        self.script = edit(
            tr("脚本文件"), "/home/user/train.py   ·   /home/user/run.sh", self.browse
        )
        self.cwd = edit(tr("工作目录"), tr("默认使用脚本所在目录"), self.directory)
        runtimes = frame(fields)
        label(runtimes, tr("运行环境")).setMinimumWidth(98)
        self.env = QComboBox()
        self.env.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        runtimes.addWidget(self.env, 1)

        self.managers = label(fields, "", 12, GRAY, wrap=True)
        self.interpreter = edit(tr("解释器"), tr("可填写远端 Python 解释器绝对路径"))
        self.interpreter.parentWidget().hide()
        self.env.currentIndexChanged.connect(self.runtime)
        self.args = edit(tr("脚本参数"), '--epochs 50 --output "run 1"')
        self.args.setMaxLength(16384)
        modes = frame(fields)
        label(modes, tr("后台方式")).setMinimumWidth(98)
        self.mode = QComboBox()
        self.mode.addItem(tr("正在检测远端环境…"), None)
        modes.addWidget(self.mode, 1)
        self.mode.currentIndexChanged.connect(self.update_hint)
        self.probe_btn = button(
            modes, "", self.probe, "icon", "refresh", tr("重新检测")
        )
        self.hint = label(fields, "", 12, GRAY, wrap=True)
        self.update_hint()
        self.watch = QCheckBox(tr("启动成功后自动监视此 PID"))
        fields.addWidget(self.watch)
        self.optin = QCheckBox(tr("允许已授权的规则请求本次任务正常退出"))
        self.authorized = (
            [
                (r["id"], r["version"])
                for r in self.w.ops.rules_for(self.n)
                if r["action"] == "stop"
            ]
            if hasattr(self.w, "ops")
            else []
        )
        self.optin.setEnabled(bool(self.authorized))
        fields.addWidget(self.optin)
        fields.addWidget(self.panel.message)
        fields.addStretch()
        actions = frame(fields)
        actions.addStretch()
        button(actions, tr("取消"), self.reject)
        self.start = button(actions, tr("启动脚本"), self.submit, "primary", "play")
        self.start.setEnabled(False)
        self.script.textChanged.connect(self.runtime)
        self.script.editingFinished.connect(self.check_dir)
        self.cwd.editingFinished.connect(self.check_dir)
        self.script.setFocus()
        self.probe()

    def target(self):
        return self.cwd.text().strip() or posixpath.dirname(self.script.text().strip())

    def check_dir(self):
        if not self.panel.timer.isActive() and self.target() != self.workspace:
            self.probe()

    def probe(self):
        if self.panel.timer.isActive() or not self.connected():
            return
        self.probing = True
        self.workspace = root = self.target()
        self.start.setEnabled(False)
        self.panel.message.setStyleSheet("color:" + tone(GRAY) + ";")
        self.panel.message.setText(tr("正在检测远端环境…"))
        self.probe_btn.setEnabled(False)
        transport = self.n.conn.transport
        self.panel.run(
            lambda: remote(transport, "capabilities", workspace=root),
            self.detected,
            quiet=True,
            operation=tr("远端环境检测"),
            on_error=self.probe_failed,
        )

    def probe_failed(self):
        self.probing = False
        self.tools = {}
        self.mode.clear()
        self.env.clear()
        self.probe_btn.setEnabled(True)
        self.start.setEnabled(False)
        self.hint.setText(tr("检测未完成，请点击刷新重试。"))

    def detected(self, data):
        self.probing = False
        self.probe_btn.setEnabled(True)
        self.panel.message.clear()
        self.tools = data["tools"]
        current = self.env.currentData()
        self.env.clear()
        for entry in data["envs"]:
            self.env.addItem(
                f"{entry['source']} · {entry['name']}     {entry['path']}",
                entry["path"],
            )
        self.env.addItem(tr("手动指定解释器"), "")
        self.env.setCurrentIndex(
            max(0, self.env.findData(current)) if current is not None else 0
        )
        preferred = self.mode.currentData()
        self.mode.clear()
        choices = []
        for key, title in (("tmux", tr("独立会话")), ("nohup", tr("脱离 SSH"))):
            available = key in self.tools
            self.mode.addItem(key + " · " + (title if available else tr("未安装")), key)
            self.mode.model().item(self.mode.count() - 1).setEnabled(available)
            if available:
                choices.append(key)
        self.mode.setCurrentIndex(
            self.mode.findData(preferred if preferred in choices else choices[0])
            if choices
            else -1
        )
        self.runtime()
        self.update_hint()
        if self.target() != self.workspace:
            self.probe()

    def runtime(self, *_):
        bash = self.script.text().strip().lower().endswith(".sh")
        self.env.parentWidget().setVisible(not bash)
        self.interpreter.parentWidget().setVisible(
            not bash and self.env.currentData() == ""
        )
        names = [
            k
            for k in self.tools
            if k not in ("tmux", "nohup", "python", "python3", "bash")
        ]
        self.managers.setText(
            ("Bash  ·  " + self.tools.get("bash", tr("未安装")))
            if bash
            else tr("远端包管理器") + "  ·  " + ("   ".join(names) or tr("未检测到"))
        )
        self.start.setEnabled(
            not self.probing
            and self.mode.currentData() in self.tools
            and (not bash or "bash" in self.tools)
        )

    def update_hint(self):
        if self.mode.currentIndex() < 0:
            self.hint.setText(tr("未检测到 tmux 或 nohup，请安装后重新检测。"))
            return
        self.hint.setText(
            tr("断开 SSH 后继续执行。可在启动记录中复制会话名。")
            if self.mode.currentIndex() == 0
            else tr("断开 SSH 后继续执行。标准输出和错误输出将被丢弃。")
        )

    def reject(self):
        if not self.panel.timer.isActive() or self.probing or self.w.closing:
            super().reject()

    def connected(self):
        return (
            self.n in self.w.nodes
            and self.n.active
            and self.generation == self.n.generation
        )

    def directory(self):
        if not self.connected():
            return
        from gitgraph.panel import Directory

        picker = Directory(
            self,
            self.n.conn.transport,
            self.cwd.text().strip() or posixpath.dirname(self.script.text()) or ".",
        )
        if picker.exec():
            self.cwd.setText(picker.chosen())
            self.check_dir()
        picker.deleteLater()

    def browse(self):
        if not self.connected():
            return
        dialog = QDialog(self)
        dialog.setWindowTitle(tr("选择脚本"))
        dialog.resize(640, 530)
        box = layout(dialog, True, 14, 10)
        pane = Pane(
            self.n.conn.transport,
            True,
            posixpath.dirname(self.script.text()) or self.cwd.text().strip() or ".",
        )
        box.addWidget(pane, 1)
        pane.tree.setSelectionMode(QAbstractItemView.SingleSelection)
        actions = frame(box)
        hint = label(actions, tr("选择 .py 或 .sh 文件"), 13, GRAY, 400, 1)

        def choose():
            item = pane.tree.currentItem()
            if (
                not item
                or not pane.tree.isEnabled()
                or item.data(0, Qt.UserRole)
                or not item.text(0).lower().endswith((".py", ".sh"))
            ):
                hint.setText(tr("请选择 Python 或 Shell 脚本"))
                return
            self.script.setText(posixpath.join(pane.path, item.text(0)))
            self.check_dir()
            dialog.accept()

        pane.openFile.connect(lambda s: choose())
        button(actions, tr("取消"), dialog.reject)
        button(actions, tr("选择"), choose, "primary")
        dialog.exec()
        pane.stop()
        dialog.deleteLater()

    def submit(self):
        if self.panel.timer.isActive():
            return
        try:
            if not self.connected():
                raise ValueError(tr("连接已变化，请重新操作"))
            path = self.script.text().strip()
            if not path.lower().endswith((".py", ".sh")):
                raise ValueError(tr("请选择 Python 或 Shell 脚本"))
            if self.watch.isChecked() and len(self.n.server.watches) >= 16:
                raise ValueError(tr("每台服务器最多监视 16 条规则"))
            if sum(bool(r["running"]) for r in self.n.launches) >= 64:
                raise ValueError(tr("启动记录已满，请刷新并检查运行中的任务。"))
            if not self.start.isEnabled():
                return
            program = (
                "bash"
                if path.lower().endswith(".sh")
                else self.env.currentData() or self.interpreter.text().strip()
            )
            if not program:
                raise ValueError(tr("请指定 Python 解释器"))
            options = dict(
                script=path,
                mode=self.mode.currentData(),
                cwd=self.cwd.text().strip(),
                interpreter=program,
                args=shlex.split(self.args.text()),
            )
        except ValueError as ex:
            self.panel.message.setStyleSheet("color:" + tone(RED) + ";")
            self.panel.message.setText(str(ex))
            return
        transport = self.n.conn.transport
        self.panel.run(
            lambda: remote(transport, "launch", **options),
            self.started,
            operation=tr("启动脚本"),
        )

    def started(self, row):
        n, w = self.n, self.w
        row["auto_allowed"] = self.optin.isChecked()
        row["allowed_rules"] = self.authorized[:] if row["auto_allowed"] else []
        row["since"] = time.time()
        if getattr(w, "ops", None):
            w.ops.record(
                n,
                "launch-" + str(row["pid"]) + "-" + str(row.get("start", int(row["since"]))),
                "启动脚本",
                row["mode"] + " · PID " + str(row["pid"]),
            )
        if len(n.launches) >= 64:
            n.launches.remove(next(v for v in reversed(n.launches) if not v["running"]))
        n.launches.insert(0, row)
        n.task_page = 3
        self.accept()
        w.log(
            tr("进程管理"),
            tr("启动脚本") + " · " + row["mode"] + " · PID " + str(row["pid"]),
            n,
        )
        if row["running"] and self.watch.isChecked():
            add_rule(w, n, "pid", str(row["pid"]))
        else:
            w.render()


def start_dialog(w, n):
    if n.active and n in w.nodes:
        dlg = Launcher(w, n)
        dlg.exec()
        dlg.deleteLater()


class Launches(RequestPanel):
    def __init__(self, w, n):
        super().__init__(w, n)
        top = frame(self.box)
        label(top, tr("本次会话 · 最近 64 条"), 13, GRAY, 400, 1)
        button(top, tr("刷新"), self.refresh, "", "refresh")
        self.grid = tree(
            self.box,
            [tr("脚本文件"), "PID", tr("后台方式"), tr("启动时间"), tr("状态")],
            0,
        )
        self.grid.setMinimumHeight(143)
        self.grid.setSelectionMode(QAbstractItemView.SingleSelection)
        for col, size in enumerate((245, 84, 108, 142, 105)):
            self.grid.setColumnWidth(col, size)
        self.grid.itemDoubleClicked.connect(self.show_info)
        self.grid.itemSelectionChanged.connect(self.select)
        self.preview = frame(self.box, "settingGroup", True, 12, 6)
        self.title = label(self.preview, "", 13, INK, 600, wrap=True)
        self.path = label(self.preview, "", 13, GRAY, wrap=True)
        for f in (self.title, self.path):
            f.setTextFormat(Qt.PlainText)
            f.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.box.addWidget(self.message)
        bottom = frame(self.box)
        self.info = button(bottom, tr("详情"), self.show_info)
        bottom.addStretch()
        self.watch = button(bottom, tr("添加监视"), self.add)
        self.stop = button(
            bottom, tr("结束进程"), lambda: self.terminate(False), "stop"
        )
        self.kill = button(bottom, tr("强制结束"), lambda: self.terminate(True), "stop")
        self.update_grid()
        if n.launches:
            r = n.launches[0]
            if r.get("failed"):
                self.message.setText(
                    tr("启动失败") + " · " + tr("脚本提前退出，请检查运行环境和参数。")
                )
                self.message.setStyleSheet("color:" + tone(RED) + ";")
            elif r["running"] and n.active and time.time() - r["since"] < 10:
                self.message.setText(tr("启动成功") + " · PID " + str(r["pid"]))
                self.message.setStyleSheet("color:" + tone(TEAL) + ";")
        self.clock = QTimer(self)
        self.clock.timeout.connect(self.refresh)
        self.clock.start(6000)
        QTimer.singleShot(0, self, self.refresh)

    def selected(self):
        item = self.grid.currentItem()
        if item and item.isSelected():
            return self.n.launches[item.data(0, Qt.UserRole)]

    def select(self):
        r = self.selected()
        self.info.setEnabled(bool(r))
        self.preview.parentWidget().setVisible(bool(r))
        if r:
            self.title.setText(
                "PID "
                + str(r["pid"])
                + "   ·   "
                + r["mode"]
                + ("  ·  " + r["session"] if r.get("session") else "")
            )
            self.path.setText(r["script"])
        for b in (self.watch, self.stop, self.kill):
            b.setEnabled(bool(r and r["running"] and self.n.active))

    def show_info(self, *_):
        r = self.selected()
        if not r:
            return
        fields = [
            (tr("脚本文件"), r["script"]),
            (tr("工作目录"), r["cwd"]),
            ("PID", str(r["pid"])),
            (tr("后台方式"), r["mode"]),
        ]
        if r["session"]:
            fields.append(("tmux", "tmux attach -t " + r["session"]))
        if r.get("code") is not None:
            fields.append((tr("退出码"), str(r["code"])))
        details(self, tr("启动详情"), fields=fields)

    def add(self):
        r = self.selected()
        if r and r["running"]:
            self.n.task_page = 2
            add_rule(self.w, self.n, "pid", str(r["pid"]))

    def update_grid(self):
        sel = (
            self.grid.indexOfTopLevelItem(self.grid.currentItem())
            if self.grid.currentItem()
            else 0
        )
        self.grid.clear()
        for i, r in enumerate(self.n.launches):
            item = QTreeWidgetItem(
                self.grid,
                [
                    posixpath.basename(r["script"]),
                    str(r["pid"]),
                    r["mode"],
                    time.strftime("%m-%d %H:%M:%S", time.localtime(r["since"])),
                    (
                        tr("离线")
                        if not self.n.active
                        else (
                            tr("失败")
                            if r.get("failed")
                            else tr("运行中")
                            if r["running"]
                            else tr("已退出")
                        )
                    ),
                ],
            )
            item.setData(0, Qt.UserRole, i)
            item.setForeground(
                4,
                QColor(
                    tone(
                        RED
                        if r.get("failed")
                        else TEAL
                        if r["running"] and self.n.active
                        else GRAY
                    )
                ),
            )
        if self.n.launches:
            self.grid.setCurrentItem(self.grid.topLevelItem(sel))
        else:
            self.message.setText(
                tr("暂无启动记录。点击「启动脚本」运行 Python 或 Shell 文件。")
            )
        self.select()

    def refresh(self):
        if not self.isVisible() or not self.n.active or self.timer.isActive():
            return
        active = [r for r in self.n.launches if r["running"]]
        if not active:
            return
        transport = self.n.conn.transport

        def update(states):
            if len(active) == len(states) and not all(states):
                for row, state in zip(active, states):
                    row["running"] = state
                if self.message.text().startswith(tr("启动成功")):
                    self.message.clear()
                self.update_grid()

        self.run(lambda: remote(transport, "status", items=active), update, quiet=True)

    def terminate(self, force):
        r = self.selected()
        if not r or not r["running"] or not self.n.active or self.timer.isActive():
            return
        gen = self.n.generation
        action = tr("强制结束") if force else tr("结束进程")
        if not confirm_action(
            self,
            action,
            f"{self.n.server.display}\n\n{r['script']}\nPID {r['pid']} · {r['mode']}\n\n"
            + tr("将停止该脚本所属的独立进程组，未保存的数据可能丢失。"),
            action,
        ):
            return
        if gen != self.n.generation or not self.n.active:
            return
        transport = self.n.conn.transport

        def done(lines):
            self.w.log(tr("进程管理"), " · ".join(lines), self.n)
            r["running"] = False
            self.update_grid()
            self.message.setText(
                action + " · " + tr("成功") + " · PID " + str(r["pid"])
            )

        self.run(
            lambda: remote(transport, "end", items=[r], force=force),
            done,
            operation=action,
        )
