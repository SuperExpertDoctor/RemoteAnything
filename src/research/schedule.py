"""Single-server, opt-in, in-memory training queue. Never replay a sent request."""

import json
import math
import queue
import shlex
import threading
import time

from PySide6.QtCore import QDateTime, QObject, Qt, QTimer
from PySide6.QtWidgets import (
    QBoxLayout,
    QDateTimeEdit,
    QDialog,
    QLineEdit,
    QPlainTextEdit,
    QSpinBox,
    QTreeWidgetItem,
)

from i18n import tr
from session import background, read_available
from visual import GRAY, button, frame, label, layout

from .client import SOURCE, t
from .widgets import card, heading, marker, table


def candidate(node, task, after, now):
    """Only use a healthy, fresh sample taken after arming or the previous exit."""
    if (
        node.issue
        or node.last <= after
        or now < task["when"]
        or not 0 <= now - node.last <= max(8, 2 * node.server.interval)
    ):
        return None
    available = []
    for index, device in node.devices.items():
        if task["gpu"] and index != task["gpu"]:
            continue
        if not str(index).isdecimal() or not device.row:
            continue
        try:
            util, used, total = map(float, device.row[2:5])
        except (TypeError, ValueError):
            continue
        if (
            all(math.isfinite(x) for x in (util, used, total))
            and 0 <= util <= task["util"]
            and 0 <= used <= total
            and total - used >= task["free"]
        ):
            available.append((total - used, -util, str(index)))
    return max(available)[-1] if available else None


def job_spec(fields, conda, gpu, free, util, when, extras):
    if (
        not fields["workdir"].startswith(("/", "~/")) and fields["workdir"] != "~"
    ) or not fields["script"].endswith((".py", ".sh")):
        raise ValueError(
            t(
                "请先在实验记录中填写绝对工作目录和 .py 或 .sh 脚本。",
                "Enter an absolute work folder and .py or .sh script in Experiments.",
            )
        )
    if gpu and (not gpu.isascii() or not gpu.isdecimal()):
        raise ValueError(
            t("请输入一个 GPU 序号或留空。", "Enter one GPU index or leave blank.")
        )
    args = shlex.split(extras)
    values = [fields[k] for k in ("workdir", "script", "config", "env")] + [
        conda,
        *args,
    ]
    if any(any(ord(c) < 32 for c in s) for s in values) or fields["env"].startswith(
        "-"
    ):
        raise ValueError(t("参数无效。", "Invalid argument."))
    return {
        "op": "launch",
        "workdir": fields["workdir"],
        "script": fields["script"],
        "config": fields["config"],
        "env": fields["env"],
        "conda": conda,
        "gpu": gpu,
        "free": free,
        "util": util,
        "when": when,
        "args": args,
    }


def description(task):
    lines = [task["workdir"]]
    if task["env"]:
        lines.append((task["conda"] or "conda") + "  ·  " + task["env"])
    args = [task["script"]]
    if task["config"]:
        args.extend(["--config", task["config"]])
    args.extend(task["args"])
    lines.extend([shlex.join(args), conditions(task)])
    return "\n".join(lines)


def conditions(task):
    return (
        time.strftime("%Y-%m-%d %H:%M", time.localtime(task["when"]))
        + f"   GPU {task['gpu'] or '*'}   ≥ {task['free']} MiB   ≤ {task['util']}%"
    )


def execute(transport, request, messages, stop, gate):
    """The GUI can veto launch after SSH setup. Never retry an ambiguous response."""
    try:
        command = shlex.join(["python3", "-I", "-c", SOURCE, json.dumps(request)])
        with transport.open_session(timeout=8) as channel:
            channel.settimeout(20)
            channel.set_combine_stderr(True)
            if stop.is_set():
                return
            channel.exec_command(command)
            started = sent = False
            buf = b""
            deadline = time.monotonic() + 25
            while not stop.is_set():
                buf += read_available(channel)
                if len(buf) > 65536 or (not started and time.monotonic() > deadline):
                    raise TimeoutError()
                while b"\n" in buf:
                    line, _, buf = buf.partition(b"\n")
                    if line == b"RA_READY" and not sent:
                        messages.put(("ready", None))
                        if not gate.wait(8) or stop.is_set():
                            raise InterruptedError()
                        channel.sendall(b"GO\n")
                        sent = True
                    elif line.startswith(b"RA_STARTED ") and sent and not started:
                        messages.put(("started", json.loads(line[11:])))
                        started = True
                    elif line.startswith(b"RA_RESEARCH "):
                        result = json.loads(line[12:])
                        if started and isinstance(result.get("data"), int):
                            messages.put(("exit", result["data"]))
                        else:
                            messages.put(("unknown", None))
                        return
                if channel.exit_status_ready() and not channel.recv_ready():
                    raise EOFError()
                stop.wait(0.15)
    except Exception:  # noqa: BLE001 - fail closed on any ambiguous transport result
        messages.put(("unknown", None))


class TrainingQueue(QObject):
    def __init__(self, owner):
        super().__init__(owner)
        self.owner = owner
        self.pending = []
        self.active = None
        self.armed = False
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.tick)
        self.messages = queue.SimpleQueue()
        box = owner.tabs.page("训练队列", "tasks")
        form = card(box)
        bar = heading(form, tr("启动条件"), "controls")
        self.source = label(bar, "", 12, GRAY, stretch=1)
        self.source.setProperty("verbatim", True)
        button(
            bar, tr("编辑实验"), lambda: owner.tabs.setCurrentIndex(0), "link", "edit"
        )
        self.options = frame(form, gap=12)
        self.gpu = QLineEdit()
        self.gpu.setPlaceholderText(tr("自动"))
        self.free = QSpinBox()
        self.free.setRange(1, 1048576)
        self.free.setValue(4096)
        self.free.setSuffix(" MiB")
        self.util = QSpinBox()
        self.util.setRange(0, 100)
        self.util.setValue(10)
        self.util.setSuffix("%")
        self.when = QDateTimeEdit(QDateTime.currentDateTime())
        self.when.setObjectName("researchTime")
        self.when.setDisplayFormat("yyyy-MM-dd HH:mm")
        self.when.setCalendarPopup(True)
        for group in (
            [("GPU", self.gpu, 2), ("空闲显存 ≥", self.free, 3)],
            [("利用率 ≤", self.util, 2), ("最早启动（本机）", self.when, 4)],
        ):
            half = frame(self.options, stretch=1)
            for caption, field, ratio in group:
                column = frame(half, vertical=True, gap=5, stretch=ratio)
                label(column, tr(caption), 12, GRAY)
                field.setAccessibleName(tr(caption))
                column.addWidget(field)
        row = frame(form)
        self.args = QLineEdit()
        self.args.setMaxLength(2048)
        self.args.setPlaceholderText(tr("附加参数（可选，请勿填写密钥）"))
        row.addWidget(self.args, 1)
        self.add_button = button(row, tr("加入队列"), self.add, "", "add")
        body = card(box, stretch=1)
        title = heading(body, tr("执行顺序"), "tasks")
        self.count = marker(title, "0")
        self.hint = label(title, tr("调度未开启"), 12, GRAY, stretch=1, wrap=True)
        self.clear_button = button(title, tr("清空队列"), self.clear, "link", "trash")
        self.jobs = table(
            body,
            [tr("脚本"), tr("资源条件"), tr("状态")],
            "tasks",
            tr("没有待执行的训练任务"),
            tr("在实验记录中填写工作目录和脚本，设置启动条件后加入队列"),
        )
        self.jobs.setColumnWidth(1, 315)
        self.jobs.setColumnWidth(2, 112)
        self.jobs.currentItemChanged.connect(self.inspect)
        self.detail = QPlainTextEdit()
        self.detail.setReadOnly(True)
        self.detail.setFixedHeight(87)
        self.detail.setObjectName("journal")
        self.detail.hide()
        body.addWidget(self.detail)
        actions = frame(body)
        label(
            actions,
            tr("按顺序启动。断开 SSH 或退出客户端会停止后续调度。"),
            12,
            GRAY,
            stretch=1,
            wrap=True,
        )
        self.stop_button = button(actions, tr("暂停调度"), self.pause, "", "pause")
        self.arm_button = button(actions, tr("确认并启用"), self.arm, "primary", "play")
        self.update()

    def fit(self, width):
        self.options.setDirection(
            QBoxLayout.TopToBottom if width < 700 else QBoxLayout.LeftToRight
        )
        self.jobs.setColumnWidth(1, 265 if width < 700 else 330)

    def source_summary(self):
        fields = self.owner.values()
        parts = [fields["name"], fields["env"], fields["script"].split("/")[-1]]
        self.source.setText("  ·  ".join(part for part in parts if part))

    def retranslate(self):
        self.source_summary()
        for i in range(self.jobs.topLevelItemCount()):
            item = self.jobs.topLevelItem(i)
            if state := item.data(2, Qt.UserRole):
                item.setText(2, tr(state))

    @staticmethod
    def state(item, text):
        item.setData(2, Qt.UserRole, text)
        item.setText(2, tr(text))

    def update(self):
        self.count.setText(str(self.jobs.topLevelItemCount()))
        self.add_button.setEnabled(
            not self.armed and self.jobs.topLevelItemCount() < 100
        )
        self.clear_button.setEnabled(
            bool(self.jobs.topLevelItemCount()) and not self.armed and not self.active
        )
        self.arm_button.setEnabled(
            bool(self.pending) and not self.armed and not self.active
        )
        self.stop_button.setEnabled(self.armed)

    def inspect(self, item):
        self.detail.setPlainText(item.data(0, Qt.UserRole) if item else "")
        self.detail.setVisible(item is not None)

    def clear(self):
        self.jobs.clear()
        self.inspect(None)
        self.hint.setText(tr("调度未开启"))
        self.pending.clear()
        self.update()

    def add(self):
        try:
            task = job_spec(
                self.owner.values(),
                self.owner.conda.text().strip(),
                self.gpu.text().strip(),
                self.free.value(),
                self.util.value(),
                self.when.dateTime().toSecsSinceEpoch(),
                self.args.text(),
            )
        except ValueError as exc:
            self.hint.setText(str(exc))
            return
        item = QTreeWidgetItem([task["script"], conditions(task), ""])
        self.state(item, "等待")
        item.setData(0, Qt.UserRole, description(task))
        self.pending.append((task, item))
        self.jobs.addTopLevelItem(item)
        self.jobs.setCurrentItem(item)
        self.hint.setText(t("待确认", "Review required"))
        self.update()

    def confirm(self):
        popup = QDialog(self.owner)
        popup.resize(720, 480)
        popup.setWindowTitle(t("启用自动训练", "Enable automatic training"))
        box = layout(popup, True, 14, 10)
        label(box, self.owner.node.server.display, 15, weight=600, wrap=True)
        label(
            box,
            t(
                "满足条件时以当前 SSH 用户身份依次执行脚本，日志写入工作目录。切换页面后仍会调度。暂停、断开连接或退出程序会停止后续调度，已启动的进程会继续运行。",
                "Jobs run as this SSH user and log to the work folder. Scheduling continues across pages. Pausing, disconnecting or exiting stops future launches. Running jobs continue.",
            ),
            wrap=True,
        )
        view = QPlainTextEdit(
            "\n\n".join(description(task) for task, item in self.pending)
        )
        view.setReadOnly(True)
        box.addWidget(view, 1)
        actions = frame(box)
        actions.addStretch()
        cancel = button(actions, t("取消", "Cancel"), popup.reject)
        cancel.setDefault(True)
        button(actions, t("允许自动启动", "Allow launches"), popup.accept, "primary")
        answer = popup.exec()
        popup.deleteLater()
        return bool(answer)

    def arm(self):
        if not self.pending or self.active or self.armed or not self.owner.connected():
            self.hint.setText(
                t("请检查连接和队列。", "Check the connection and queue.")
            )
            return
        if not self.confirm() or not self.owner.connected():
            return
        node = self.owner.node
        if getattr(node, "research_scheduler", None) is not None:
            self.hint.setText(
                t("此连接已有活动队列。", "Another queue is active on this connection.")
            )
            return
        node.research_scheduler = self
        self.armed = True
        self.after = time.time()
        self.hint.setText(
            t("已启用，等待时间和资源条件", "Enabled. Waiting for time and GPU.")
        )
        self.timer.start(350)
        self.update()

    def release(self):
        self.timer.stop()
        if getattr(self.owner.node, "research_scheduler", None) is self:
            self.owner.node.research_scheduler = None

    def pause(self):
        self.armed = False
        if not self.active:
            self.release()
        self.hint.setText(t("已暂停后续调度", "Future launches paused"))
        self.update()

    def shutdown(self):
        self.armed = False
        if self.active:
            self.stop.set()
            self.gate.set()
        self.release()

    def tick(self):
        if not self.owner.connected():
            self.shutdown()
            if self.active:
                self.state(self.active, "已断线，请核实")
            self.hint.setText(t("已断线，调度停止", "Disconnected. Queue stopped."))
            self.update()
            return
        if self.active:
            while not self.messages.empty():
                kind, value = self.messages.get()
                if kind == "ready":
                    if (
                        not self.armed
                        or candidate(
                            self.owner.node, self.request, self.after, time.time()
                        )
                        is None
                    ):
                        self.stop.set()
                    self.gate.set()
                elif kind == "started":
                    self.state(self.active, "PID " + str(value["pid"]))
                    self.active.setData(
                        0,
                        Qt.UserRole,
                        self.active.data(0, Qt.UserRole) + "\n" + str(value["log"]),
                    )
                    self.inspect(self.jobs.currentItem())
                else:
                    ok = kind == "exit" and value == 0
                    self.state(
                        self.active, f"Exit {value}" if kind == "exit" else "请核实状态"
                    )
                    self.active = None
                    self.after = time.time()
                    if not ok or not self.pending or not self.armed:
                        self.pause()
                        self.hint.setText(
                            t("队列完成", "Queue completed")
                            if ok and not self.pending
                            else t(
                                "调度停止，请检查状态。", "Queue stopped. Check status."
                            )
                        )
                    else:
                        self.hint.setText(
                            t("等待下一次 GPU 采样", "Waiting for fresh GPU data")
                        )
                    self.update()
                    return
            return
        if not self.armed or not self.pending or self.owner.running:
            return
        task, item = self.pending[0]
        index = candidate(self.owner.node, task, self.after, time.time())
        if index is None:
            return
        self.pending.pop(0)
        self.active = item
        self.request = {**task, "gpu": index}
        self.stop = threading.Event()
        self.gate = threading.Event()
        self.hint.setText("GPU " + index)
        self.state(item, "正在启动")
        self.update()
        background(
            execute,
            self.owner.transport,
            self.request,
            self.messages,
            self.stop,
            self.gate,
        )
