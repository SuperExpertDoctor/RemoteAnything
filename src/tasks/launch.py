"""Start one remote job, with no commands or credentials saved in the archive."""

import posixpath
import shlex
import time

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDialog,
    QLineEdit,
)

from adaptive import confirm_action, details
from files import Pane
from i18n import tr
from tasks.operations import remote
from tasks.process_watch import add_rule
from tasks.task_panel import RequestPanel
from visual import BLUE, GRAY, INK, RED, TEAL, button, frame, label, layout, tone


class Launcher(QDialog):
    def __init__(self, w, n):
        super().__init__(w)
        self.w, self.n = w, n
        self.generation = n.generation
        self.previous = None
        if hasattr(w, "ops"):
            from tasks.history import restore

            restore(w.ops, n)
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
        if self.previous and not getattr(self, "prefilled", False):
            self.prefilled = True
            if self.previous["mode"] in choices:
                self.mode.setCurrentIndex(self.mode.findData(self.previous["mode"]))
            exe = self.previous.get("interpreter", "")
            if exe and self.previous["script"].lower().endswith(".py"):
                index = self.env.findData(exe)
                self.env.setCurrentIndex(index if index >= 0 else self.env.count() - 1)
                self.interpreter.setText(exe)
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
            tr("断开 SSH 后继续执行。可在任务管理中打开会话。")
            if self.mode.currentIndex() == 0
            else tr("断开 SSH 后继续执行。保留最近的标准输出与错误输出。")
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
        previous = self.previous.copy() if self.previous else None
        if previous and previous.get("has_args") and not options["args"]:
            self.panel.message.setText(tr("请重新填写脚本参数"))
            return
        if previous and previous["running"]:
            if not confirm_action(
                self,
                tr("重启任务"),
                previous["script"]
                + " · PID "
                + str(previous["pid"])
                + "\n"
                + tr("先结束原进程组，再启动新任务。未保存的进度可能丢失。"),
                tr("重启任务"),
            ):
                return
            if not self.connected():
                return

        def launch_job():
            if previous and previous["running"]:
                lines = remote(
                    transport, "end", items=[previous], boot=previous.get("boot")
                )
                if len(lines) != 1 or not lines[0].endswith("已发送退出请求"):
                    raise ValueError(" · ".join(lines))
            return remote(transport, "launch", **options)

        self.options = options
        self.panel.run(
            launch_job,
            self.started,
            operation=tr("启动脚本"),
        )

    def started(self, row):
        n, w = self.n, self.w
        row["auto_allowed"] = self.optin.isChecked()
        row["allowed_rules"] = self.authorized[:] if row["auto_allowed"] else []
        row["since"] = time.time()
        row["args"] = self.options["args"]
        if not row["running"]:
            row["ended"] = row["since"]
        if self.previous and self.previous["running"]:
            self.previous.update(running=False, ended=row["since"])
        if getattr(w, "ops", None):
            w.ops.record(
                n,
                "launch-"
                + str(row["pid"])
                + "-"
                + str(row.get("start", int(row["since"]))),
                "启动脚本",
                row["mode"] + " · PID " + str(row["pid"]),
            )
        if len(n.launches) >= 64:
            n.launches.remove(next(v for v in reversed(n.launches) if not v["running"]))
        n.launches.insert(0, row)
        n.task_page = 4
        if hasattr(w, "ops"):
            from tasks.history import persist

            persist(w.ops, n)
            w.ops.collect(n, True)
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


def start_dialog(w, n, previous=None):
    if n.active and n in w.nodes:
        dlg = Launcher(w, n)
        if previous:
            dlg.previous = previous
            dlg.script.setText(previous["script"])
            dlg.cwd.setText(previous["cwd"])
            dlg.args.setText(shlex.join(previous.get("args", [])))
            if previous.get("has_args"):
                dlg.args.setPlaceholderText(tr("请重新填写脚本参数"))
            dlg.setWindowTitle(tr("重启任务" if previous["running"] else "重新运行"))
            dlg.start.setText(dlg.windowTitle())
        dlg.exec()
        dlg.deleteLater()


class Launches(RequestPanel):
    """Inspector for the selected task. Never signal an inferred process group."""

    def __init__(self, w, n):
        super().__init__(w, n)
        from visual import Plot

        self.box.setSpacing(5)
        self.job = None
        self.trends = frame(self.box, gap=16)
        self.charts = []
        for text, color in (("显存 GiB", BLUE), ("RSS GiB", TEAL)):
            lane = frame(self.trends, vertical=True, gap=1, stretch=1)
            legend = label(lane, tr(text), 12, color, 550)
            plot = Plot(color)
            plot.setFixedHeight(86)
            lane.addWidget(plot)
            self.charts.append((legend, plot, text))
        bar = frame(self.box, gap=5)
        self.message.setMinimumWidth(0)
        bar.addWidget(self.message, 1)
        self.attach = button(bar, tr("进入 tmux"), self.enter)
        self.logs = button(bar, tr("运行日志"), self.output)
        self.watch = button(bar, tr("添加监视"), self.monitor)
        self.restart = button(bar, tr("重新运行"), self.rerun)
        self.stop = button(bar, tr("停止"), self.end, "stop")
        self.remove = button(bar, tr("移除记录"), self.forget, "stop")
        self.show_job(None)
        if n.launches and n.launches[0].get("failed"):
            self.message.setText(tr("启动失败"))

    def show_job(self, row):
        old = self.job
        self.job = row
        x = row or {}
        record = x.get("record")
        live = bool(x.get("children") or x.get("stamp")) and self.n.active
        managed = bool(record and record.get("running") and x.get("managed") and live)
        pane = bool(live and x.get("tmux"))
        self.attach.setVisible(pane)
        self.logs.setEnabled(
            bool(self.n.active and (pane or (record and record.get("mode") == "nohup")))
        )
        self.watch.setEnabled(live and not x.get("foreign"))
        self.restart.setEnabled(
            bool(self.n.active and record and (managed or not record["running"]))
        )
        self.restart.setText(tr("重启任务" if managed else "重新运行"))
        ended = bool(record and not record["running"])
        self.remove.setVisible(ended)
        self.stop.setVisible(not ended)
        self.stop.setEnabled(managed)
        if not row or not old or old["key"] != x["key"]:
            self.message.setText(
                tr("启动失败")
                if x.get("failed")
                else ("PID " + str(x["pid"]))
                if row
                else ""
            )
        series = (
            self.w.ops.state(self.n).job_traces.get(x.get("key"), ()) if live else ()
        )
        self.can_plot = bool(
            series and any(v is not None for p in series for v in p[1:])
        )
        self.fit()
        if series:
            for i, (legend, plot, text) in enumerate(self.charts, 1):
                value = series[-1][i]
                legend.setText(
                    tr(text) + "    " + (f"{value:.2f}" if value is not None else "-")
                )
                plot.series(
                    series,
                    i,
                    2.5 * self.w.ops.config["interval"],
                    300,
                    max((p[i] or 0) for p in series) * 1.12,
                    "GiB",
                    end=series[-1][0],
                )

    def fit(self):
        self.trends.parentWidget().setVisible(
            self.can_plot and self.w.scroll.viewport().height() >= 500
        )

    def enter(self):
        from ops.views import show_attach

        if self.job and self.job.get("tmux"):
            show_attach(self.w, self.n, self.job, self.attach)

    def monitor(self):
        if self.job and self.n.active:
            self.n.task_page = 2
            add_rule(self.w, self.n, "pid", str(self.job["pid"]))

    def rerun(self):
        if self.job and self.restart.isEnabled():
            start_dialog(self.w, self.n, self.job["record"])

    def output(self):
        if not self.job or not self.n.active:
            return
        row = self.job
        t = row.get("tmux") or {}
        target = (
            {k: row[k] for k in ("pid", "start", "uid", "name", "boot")}
            if t
            else row["record"]
        )
        transport = self.n.conn.transport
        title = tr("运行日志") + " · PID " + str(row["pid"])
        self.run(
            lambda: remote(
                transport,
                "output",
                items=[target],
                pane_id=t.get("pane_id"),
                session_id=t.get("session_id"),
            ),
            lambda result: details(self.w, title, result["text"] or tr("暂无输出")),
        )

    def forget(self):
        from tasks.history import persist

        item = (self.job or {}).get("record")
        if not item or item["running"]:
            return
        if (
            confirm_action(
                self,
                tr("移除记录"),
                item["script"] + "\n" + tr("只移除此设备上的记录，操作无法撤销。"),
                tr("移除记录"),
            )
            and item in self.n.launches
        ):
            self.n.launches.remove(item)
            persist(self.w.ops, self.n)
            self.w.ops.refresh(self.n)

    def end(self):
        if not self.job or not self.stop.isEnabled() or not self.n.active:
            return
        w, n = self.w, self.n
        item = self.job["record"]
        title = tr("停止任务")
        generation = n.generation
        if not confirm_action(
            self,
            title,
            item["script"]
            + " · PID "
            + str(item["pid"])
            + "\n"
            + tr("将请求结束此任务的进程组。未保存的进度可能丢失。"),
            title,
        ):
            return
        if generation != n.generation or not n.active or not item["running"]:
            return
        transport = n.conn.transport

        def done(lines):
            from tasks.history import persist

            if len(lines) == 1 and lines[0].endswith("已发送退出请求"):
                item.update(running=False, ended=time.time())
                persist(w.ops, n)
            w.ops.collect(n, True)

        self.run(
            lambda: remote(transport, "end", items=[item], boot=item["boot"]),
            done,
            operation=title,
        )
