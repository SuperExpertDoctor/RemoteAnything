"""Directory-scoped TensorBoard service reuse and explicit process management."""

import queue
import threading
import time

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QCheckBox, QDialog, QLineEdit, QScrollArea, QWidget

from adaptive import details
from boards.related import request
from feedback import BusyRing
from i18n import tr
from notifications import operation_failed
from session import background
from visual import (
    BLUE,
    GRAY,
    INK,
    RED,
    TEAL,
    badge,
    button,
    clear,
    frame,
    icon,
    label,
    layout,
    line,
    tone,
)

from .filters import check_style


def identity(row):
    return row["boot"], row["pid"], row["start"], row["uid"], row["kind"]


def attached(worker, row):
    return bool(
        worker
        and row["kind"] == "board"
        and worker.pid == row["pid"]
        and worker.birth == str(row["start"])
    )


def name(row):
    return "tensorboard" if row["kind"] == "board" else row.get("script") or row["name"]


def stamp(value):
    try:
        return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(value))
    except (OSError, ValueError, OverflowError):
        return "-"


def gpu(node, row):
    sample = node.processes.get(row["pid"])
    if not sample or sample.start != row["start"]:
        return "-", "-"
    cells = sample.cells()
    return "GPU " + cells[2], cells[3] + " MiB"


def origin(job, row):
    if attached(job.worker, row) and job.worker.direct:
        return tr("SSH 直连"), tr("本软件启动")
    method = row.get("origin")
    method = method if method and method != "unknown" else "-"
    return method, tr("本软件启动" if row.get("managed") else "外部发现")


def show_related(window, node, job, event=None):
    """Queue batch launch prompts instead of stacking modal windows."""
    if (
        window.closing
        or not node.active
        or job not in node.jobs
        or (event and (not job.worker or job.worker.stop.is_set()))
    ):
        if event:
            event.set()
        return
    active = getattr(window, "related_dialog", None)
    if active:
        active.finished.connect(lambda *_: show_related(window, node, job, event))
        return
    dialog = RelatedDialog(window, node, job, event)
    window.related_dialog = dialog
    dialog.finished.connect(lambda *_: setattr(window, "related_dialog", None))
    dialog.open()
    dialog.scan()


class RelatedDialog(QDialog):
    def __init__(self, window, node, job, event=None):
        super().__init__(window)
        self.w, self.node, self.job = window, node, job
        self.worker, self.choice_event = job.worker, event
        self.generation, self.folder = node.generation, job.board.logdir
        self.transport = node.conn.transport
        self.cancel = threading.Event()
        self.results = queue.Queue(1)
        self.rows, self.checks, self.links = [], [], []
        self.pending = set()
        self.inflight = ""
        self.scanned = False
        self.setWindowTitle(tr("日志目录关联进程"))
        self.setAttribute(Qt.WA_DeleteOnClose)
        self.setSizeGripEnabled(True)
        self.resize(
            min(890, int(self.screen().availableGeometry().width() * 0.94)), 305
        )
        outer = layout(self, True, 12, 0)
        body = frame(outer, "card", True, (20, 16, 20, 16), 12, 1)
        header = frame(body, gap=12)
        label(header, "").setPixmap(icon("chart", BLUE, 26).pixmap(26, 26))
        title = frame(header, vertical=True, gap=2, stretch=1)
        label(title, tr("日志目录关联进程"), 18, INK, 650)
        label(title, job.board.name + "   ·   " + node.server.display, 12, GRAY, 1)
        self.ring = BusyRing(18)
        header.addWidget(self.ring)
        self.refresh = button(header, tr("重新检测"), self.scan, "link", "refresh")
        path = frame(body, "settingGroup", pad=(12, 10, 12, 10))
        label(path, "").setPixmap(icon("folder", BLUE).pixmap(16, 16))
        self.path = QLineEdit(self.folder)
        self.path.setReadOnly(True)
        self.path.setAccessibleName(tr("日志目录"))
        self.path.setStyleSheet(
            "QLineEdit{background:transparent;border:none;min-height:17px;padding:0}"
        )
        path.addWidget(self.path, 1)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setMinimumHeight(66)
        self.scroll.setWidget(QWidget())
        self.scroll.widget().setAutoFillBackground(False)
        self.content = layout(self.scroll.widget(), True, gap=10)
        body.addWidget(self.scroll, 1)
        self.report = frame(body, "settingGroup", pad=(10, 4, 6, 4))
        self.summary = label(self.report, "", 12, TEAL, 500, 1)
        button(self.report, tr("查看详情"), self.report_detail, "link")
        self.report.parentWidget().hide()
        self.message = label(body, "", 12, GRAY, wrap=True)
        line(body)
        footer = frame(body)
        self.total = label(footer, "", 13, GRAY, 500, 1)
        self.back = button(footer, tr("取消"), self.reject)
        self.retry = button(
            footer, tr("按原配置启动"), lambda: self.choose("retry"), "primary", "play"
        )
        self.retry.hide()
        self.stop = button(
            footer, tr("结束所选进程…"), lambda: self.confirm(False), "stop"
        )
        self.stop.setEnabled(False)
        self.force = button(footer, tr("强制结束…"), lambda: self.confirm(True), "stop")
        self.force.hide()
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.poll)
        self.timer.start(100)
        self.finished.connect(self.finish)

    def valid(self):
        return (
            not self.w.closing
            and self.node.active
            and self.node.generation == self.generation
            and self.job in self.node.jobs
            and self.job.board.logdir == self.folder
            and (
                not self.choice_event
                or self.job.worker is self.worker
                and not self.worker.stop.is_set()
            )
        )

    def finish(self, *_):
        self.timer.stop()
        self.cancel.set()
        if self.choice_event:
            self.choice_event.set()

    def reject(self):
        if self.inflight != "stop" or not self.valid():
            super().reject()

    def choose(self, row):
        if not self.valid() or self.inflight or self.selected():
            return
        if self.choice_event:
            self.choice_event.choice = row
        elif not self.job.worker and row != "retry":
            self.w.start_job(self.node, self.job, reuse=row)
            self.w.dirty = True
        else:
            return
        self.accept()

    def scan(self):
        self.run("scan")

    def run(self, action, items=(), force=False):
        if self.inflight or not self.valid():
            return
        self.inflight = action
        self.refresh.setEnabled(False)
        self.back.setEnabled(action != "stop")
        self.scroll.setEnabled(False)
        self.stop.setEnabled(False)
        self.retry.hide()
        self.force.hide()
        self.ring.show()
        self.message.setStyleSheet("color:" + tone(BLUE))
        self.message.setText(
            tr(
                "正在检查日志目录…"
                if action == "scan"
                else "正在复核进程身份并等待退出…"
            )
        )
        owner, folder, transport = self.w.tb_owner, self.folder, self.transport
        results, cancel = self.results, self.cancel
        # Pause recovery only for the exact service being stopped, including aliases.
        workers = [
            (job.worker, item["pid"])
            for job in self.node.jobs
            for item in items
            if attached(job.worker, item)
        ]
        for worker, _ in workers:
            worker.related_stop.set()

        def work():
            reply, error = None, ""
            try:
                reply = request(
                    transport,
                    folder,
                    action,
                    owner=owner,
                    items=items,
                    force=force,
                    cancel=cancel,
                )
            except Exception as exc:
                error = str(exc)[:300] or "请求失败"
            finally:
                for worker, pid in workers:
                    state = next(
                        (r["state"] for r in reply or [] if r["pid"] == pid), None
                    )
                    if state == "已退出":
                        worker.stop.set()
                    elif state == "仍在运行" or error:
                        worker.no_restart = True
                    worker.related_stop.clear()
                results.put((reply, error, items))

        background(work)

    def poll(self):
        if not self.valid():
            self.reject()
            return
        if not self.inflight or self.results.empty():
            return
        result, error, items = self.results.get_nowait()
        action, self.inflight = self.inflight, ""
        self.ring.hide()
        self.refresh.setEnabled(True)
        self.back.setEnabled(True)
        self.scroll.setEnabled(True)
        if error:
            self.scroll.setEnabled(False)
            self.message.setStyleSheet("color:" + tone(RED))
            self.message.setText(tr(error))
            operation_failed(self.w, self.node, "TensorBoard", tr(error))
        elif action == "scan":
            self.populate(result)
        else:
            self.stopped(items, result)

    def stopped(self, items, results):
        states = {r["pid"]: r["state"] for r in results}
        self.pending = {identity(r) for r in items if states[r["pid"]] == "仍在运行"}
        self.report_rows = [
            (f"{name(r)}  ·  PID {r['pid']}", tr(states[r["pid"]])) for r in items
        ]
        failed = sum(s != "已退出" for s in states.values())
        msg = tr("已退出 {0} 个，未退出或跳过 {1} 个").format(
            len(items) - failed, failed
        )
        self.summary.setStyleSheet("color:" + tone(RED if failed else TEAL))
        self.summary.setText(msg)
        self.report.parentWidget().show()
        self.w.log(
            "TensorBoard",
            msg + " · " + ", ".join(f"{p} {tr(s)}" for p, s in states.items()),
            self.node,
        )
        if failed:
            operation_failed(self.w, self.node, "TensorBoard", msg)
        for job in self.node.jobs:
            if job.recovery and any(
                r["kind"] == "board"
                and r["pid"] == job.recovery["pid"]
                and str(r["start"]) == job.recovery["birth"]
                and states[r["pid"]] == "已退出"
                for r in items
            ):
                job.recovery = None
                job.state = "已停止"
        self.w.dirty = True
        self.scan()

    def report_detail(self):
        details(self, tr("操作结果"), fields=self.report_rows)

    def populate(self, data):
        clear(self.content)
        self.checks, self.links = [], []
        self.partial, self.now = data["partial"], data["now"]
        self.path.setText(data["path"])
        self.path.setCursorPosition(len(data["path"]))
        self.rows = sorted(data["rows"], key=lambda row: row["pid"])
        boards = [r for r in self.rows if r["kind"] == "board"]
        writers = [r for r in self.rows if r["kind"] == "writer"]
        if boards:
            self.group(boards, True)
        if writers:
            self.group(writers, False)
        if not self.rows:
            label(self.content, tr("未检测到关联进程"), 15, GRAY, 500).setAlignment(
                Qt.AlignCenter
            )
        self.content.addStretch()
        self.retry.setVisible(bool(self.choice_event and not boards))
        self.sync()
        QTimer.singleShot(0, self, self.fit)

    def fit(self):
        self.content.invalidate()
        self.content.activate()
        height = (
            self.content.sizeHint().height()
            + self.height()
            - self.scroll.viewport().height()
            + 4
        )
        room = int(self.screen().availableGeometry().height() * 0.85)
        if (
            not self.scanned
            or self.height() == self.auto_height
            or height > self.height()
        ):
            old_center = self.geometry().center()
            self.resize(self.width(), min(room, max(308, height)))
            self.auto_height = self.height()
            area = self.screen().availableGeometry()
            self.move(
                self.x(),
                min(
                    area.bottom() - self.height() - 12,
                    max(area.top() + 30, old_center.y() - self.height() // 2),
                ),
            )
        self.scanned = True

    def group(self, rows, board):
        heading = frame(self.content)
        label(
            heading,
            tr("TensorBoard 服务" if board else "训练与日志写入进程"),
            15,
            INK,
            650,
        )
        badge(heading, str(len(rows)), 2)
        heading.addStretch()
        if not board:
            label(
                heading,
                tr("最近修改") + "  " + stamp(max(r["modified"] for r in rows)),
                12,
                GRAY,
            )
        group = frame(self.content, "card", True, pad=1, gap=0)
        titles = [
            "进程 / PID",
            "端口 / 关联方式" if board else "GPU / 关联方式",
            "启动方式 / 来源" if board else "启动方式 / 用户",
            "状态 / 时长",
        ]

        def grid():
            row = frame(group, pad=(14, 8, 14, 8), gap=12)
            for width in (0, 6, 5, 5, 5, 0):
                col = frame(row, vertical=True, gap=2, stretch=width)
                if not width:
                    col.parentWidget().setFixedWidth(23 if row.count() == 1 else 95)
                yield col

        first, *cols, last = grid()
        head = first.parentWidget().parentWidget()
        head.setObjectName("relatedHead")
        head.setStyleSheet(
            "QFrame#relatedHead{background:rgba(106,136,196,0.09);border-radius:7px;}"
        )
        for col, title in zip(cols, titles):
            label(col, tr(title), 12, GRAY, 500, 1)
        label(last, tr("操作"), 12, GRAY).setAlignment(Qt.AlignCenter)
        for r in rows:
            line(group)
            first, proc, target, method, state, control = grid()
            box = QCheckBox()
            box.setAccessibleName(
                tr("选择结束") + " " + name(r) + " PID " + str(r["pid"])
            )
            box.setStyleSheet(check_style("QCheckBox"))
            first.addWidget(box)
            first.parentWidget().parentWidget().setObjectName("relatedRow")
            self.checks.append((box, r, first.parentWidget().parentWidget()))
            box.toggled.connect(self.sync)
            label(proc, name(r), 14, INK, 600, 1)
            label(proc, "PID  " + str(r["pid"]), 12, GRAY, 400, 1)
            label(
                target,
                (tr("端口") + " " + str(r["port"] or r["configured"] or "-"))
                if board
                else gpu(self.node, r)[0],
                13,
                INK,
                500,
                1,
            )
            label(target, tr("读取日志" if board else "可写事件文件"), 12, GRAY, 400, 1)
            mode, source = origin(self.job, r)
            label(method, mode, 13, INK, 500, 1)
            label(method, source if board else r["user"], 12, GRAY, 400, 1)
            connected = attached(self.job.worker, r)
            status = (
                ("已连接" if connected else "监听中" if r["port"] else "未确认监听")
                if board
                else "文件已打开"
            )
            label(
                state,
                "●  " + tr(status),
                12,
                (TEAL if r["port"] else GRAY) if board else BLUE,
                500,
                1,
            )
            elapsed = max(0, int(self.now - r["since"]))
            label(
                state,
                f"{elapsed // 3600:02d}:{elapsed // 60 % 60:02d}:{elapsed % 60:02d}",
                12,
                GRAY,
                400,
                1,
            )
            if board and r["port"] and (self.choice_event or not self.job.worker):
                b = button(
                    control,
                    tr("复用"),
                    lambda item=r: self.choose(item),
                    "",
                    "linkState",
                    color=BLUE,
                )
                self.links.append(b)
            else:
                button(
                    control, tr("查看详情"), lambda item=r: self.detail(item), "link"
                )

    def selected(self):
        return [row for check, row, _ in self.checks if check.isChecked()]

    def sync(self):
        items = self.selected()
        for check, _, widget in self.checks:
            widget.setStyleSheet(
                "QFrame#relatedRow{background:rgba(239,78,82,0.09);}"
                if check.isChecked()
                else ""
            )
        for link in self.links:
            link.setEnabled(not items)
        self.retry.setEnabled(not items)
        self.total.setText(tr("已选 {0} 个进程").format(len(items)))
        self.stop.setEnabled(0 < len(items) <= 64)
        self.force.setVisible(
            bool(items) and all(identity(r) in self.pending for r in items)
        )
        message = "勾选仅用于结束进程。复用只建立 SSH 转发，停止转发会保留远端服务。"
        if not any(r["kind"] == "board" for r in self.rows):
            message = "仅显示当前 SSH 用户打开的可写事件文件。文件修改时间不代表进程仍在写入。"
        elif self.job.worker and not self.choice_event:
            message = "当前实例已连接。勾选仅用于结束远端进程。"
        if items:
            message = (
                "结束服务会断开其他访问者的连接。"
                if all(r["kind"] == "board" for r in items)
                else "选中项包含日志写入进程，中断训练可能丢失未保存的进度。"
            )
        if len(items) > 64:
            message = "一次最多操作 64 个进程"
        self.message.setStyleSheet("color:" + tone(RED if items else GRAY))
        self.message.setText(
            (
                tr("部分进程无法检查，当前仅显示已核实的结果。") + "  "
                if self.partial
                else ""
            )
            + tr(message)
        )

    def detail(self, row):
        mode, source = origin(self.job, row)
        devices, memory = gpu(self.node, row)
        fields = [
            (tr("进程名称"), name(row)),
            ("PID", str(row["pid"])),
            (tr("用户"), row["user"]),
            (tr("启动时间"), stamp(row["since"])),
            (tr("启动方式"), mode + "  ·  " + source),
            (tr("工作目录"), row["cwd"]),
            (tr("日志目录"), self.path.text()),
        ]
        if row["kind"] == "writer":
            fields.extend(
                [
                    (tr("事件文件"), "\n".join(row["files"])),
                    (tr("最近修改"), stamp(row["modified"])),
                    ("GPU", devices),
                    (tr("显存占用"), memory),
                ]
            )
        else:
            fields.append((tr("端口"), str(row["port"] or "-")))
        fields.extend(
            [("CPU", str(row["cpu"]) + " %"), ("RSS", str(row["rss"]) + " MiB")]
        )
        details(self, tr("进程详情"), fields=fields)

    def confirm(self, force):
        items = self.selected()
        if not self.valid() or self.inflight or not 0 < len(items) <= 64:
            return
        if force and not all(identity(row) in self.pending for row in items):
            return
        dialog = QDialog(self)
        dialog.setAttribute(Qt.WA_DeleteOnClose)
        title = (
            tr("强制结束" if force else "确认结束")
            + " "
            + tr("{0} 个远端进程").format(len(items))
        )
        dialog.setWindowTitle(title)
        box = layout(dialog, True, 18, 12)
        label(box, title, 17, INK, 650)
        label(
            box,
            self.node.server.display + "   ·   " + self.job.board.name,
            13,
            GRAY,
            wrap=True,
        )
        path = QLineEdit(self.path.text())
        path.setReadOnly(True)
        path.setAccessibleName(tr("日志目录"))
        box.addWidget(path)
        warnings = []
        if any(r["kind"] == "board" for r in items):
            warnings.append(tr("结束服务会断开其他访问者的连接。"))
        writer = any(r["kind"] == "writer" for r in items)
        if writer:
            warnings.append(
                tr("选中项包含日志写入进程，中断训练可能丢失未保存的进度。")
            )
        if force:
            warnings.append(tr("强制结束不会等待进程保存数据。"))
        label(box, " ".join(warnings), 13, RED, 500, wrap=True)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(QWidget())
        names = layout(scroll.widget(), True, 0, 6)
        for r in items:
            row = frame(names, "settingGroup", pad=10)
            label(row, name(r) + "    PID " + str(r["pid"]), 13, INK, 600, 1)
            label(
                row,
                tr("端口") + " " + str(r["port"] or "-")
                if r["kind"] == "board"
                else gpu(self.node, r)[0],
                12,
                GRAY,
            )
        scroll.setFixedHeight(min(206, names.sizeHint().height() + 6))
        box.addWidget(scroll)
        ack = QCheckBox(tr("我确认要中断所选训练或写入任务"))
        ack.setStyleSheet(check_style("QCheckBox"))
        if writer:
            box.addWidget(ack)
        else:
            ack.deleteLater()
        controls = frame(box)
        controls.addStretch()
        button(controls, tr("返回"), dialog.reject).setFocus()
        yes = button(
            controls, tr("强制结束" if force else "确认结束"), dialog.accept, "stop"
        )
        if writer:
            yes.setEnabled(False)
            ack.toggled.connect(yes.setEnabled)
        dialog.accepted.connect(lambda: self.run("stop", items, force))
        dialog.resize(
            min(650, int(dialog.screen().availableGeometry().width() * 0.87)),
            dialog.sizeHint().height(),
        )
        dialog.open()
