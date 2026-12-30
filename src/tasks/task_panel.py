"""On-demand job tools. Results are consumed on the GUI thread only."""

import os
import queue
import time

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QColor, QIntValidator
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QCheckBox,
    QDialog,
    QFrame,
    QHeaderView,
    QLabel,
    QLineEdit,
    QSizePolicy,
    QTreeWidget,
    QTreeWidgetItem,
)
from shiboken6 import isValid

from adaptive import authorize, details
from i18n import tr
from notifications import operation_failed
from session import background
from tasks.operations import local_info, release_local, remote
from visual import BLUE, GRAY, INK, RED, TEAL, button, frame, label, layout, tone


class RequestPanel(QFrame):
    def __init__(self, w, n):
        super().__init__()
        self.w, self.n = w, n
        self.box = layout(self, True, gap=9)
        self.results = queue.Queue(1)
        self.timer = self.idle = QTimer(self)
        self.message = QLabel()
        self.message.setTextFormat(Qt.PlainText)
        self.message.setWordWrap(True)

    def run(self, fn, callback, quiet=False, operation="", on_error=None):
        if self.timer.isActive():
            return
        generation = self.n.generation
        self._callback = callback
        self._on_error = on_error
        self.operation = operation
        self.timer = QTimer(self.w if operation else self)
        self.timer.timeout.connect(lambda obj=self: obj.poll())
        self.quiet = quiet
        if not quiet:
            self.setEnabled(False)
            self.message.setText(tr("正在处理…"))
        output = self.results

        def worker():
            try:
                output.put((generation, fn(), None))
            except Exception as exc:
                output.put((generation, None, str(exc)[:250] or tr("请求失败")))

        background(worker)
        self.timer.start(80)

    def poll(self):
        if self.results.empty():
            return
        self.timer.stop()
        self.timer.deleteLater()
        if isValid(self):
            self.timer = self.idle
            self.setEnabled(True)
        callback, self._callback = self._callback, None
        on_error, self._on_error = self._on_error, None
        generation, result, error = self.results.get()
        if generation != self.n.generation:
            error = tr("连接已变化，请重新操作")
        if (
            not error
            and isinstance(result, list)
            and result
            and isinstance(result[0], str)
        ):
            failed = [
                x
                for x in result
                if any(t in x for t in ("跳过", "无法", "受保护", "仍在运行", "未释放"))
            ]
            if failed:
                error = " · ".join(failed[:3])
        if (
            not error
            and self.operation
            and isinstance(result, dict)
            and "running" in result
            and not result["running"]
            and result.get("code") != 0
        ):
            error = tr("脚本提前退出，请检查运行环境和参数。")
        if (
            error
            and (self.operation or not self.quiet)
            and self.n in self.w.nodes
            and generation == self.n.generation
        ):
            operation_failed(
                self.w, self.n, self.operation or tr("进程管理"), tr(error)
            )
        if not isValid(self):
            return
        if error or not self.quiet or self.operation:
            self.message.setStyleSheet("color:" + tone(RED if error else TEAL) + ";")
            self.message.setText(
                (tr("失败") + " · " + tr(error))
                if error
                else (self.operation + " · " + tr("成功") if self.operation else "")
            )
        if (
            error
            and isinstance(result, dict)
            and "running" in result
            and generation == self.n.generation
        ):
            result["failed"] = True
            callback(result)
        if not error:
            callback(result)
        elif on_error:
            on_error()


def tree(box, columns, stretch):
    grid = QTreeWidget()
    grid.setRootIsDecorated(False)
    grid.setAlternatingRowColors(True)
    grid.setHeaderLabels(columns)
    grid.header().setStretchLastSection(False)
    grid.header().setSectionResizeMode(stretch, QHeaderView.Stretch)
    box.addWidget(grid)
    return grid


class Ports(RequestPanel):
    def __init__(self, w, n, remote_port=0, local_port=0, apply=None):
        super().__init__(w, n)
        self.apply = apply
        self.grid = tree(
            self.box,
            [
                tr("位置"),
                tr("端口号"),
                "PID",
                tr("进程名称"),
                tr("进程所在目录"),
                tr("操作"),
            ],
            4,
        )
        self.grid.setFixedHeight(115)
        self.grid.setSelectionMode(QAbstractItemView.NoSelection)
        place = max(
            64, self.grid.header().fontMetrics().horizontalAdvance(tr("位置")) + 26
        )
        for i, size in enumerate((place, 92, 72, 164, 150, 114)):
            self.grid.setColumnWidth(i, size)
        self.rows = []
        self.info = {}
        for i, (scope, port) in enumerate(
            [(tr("远端"), remote_port), (tr("本地"), local_port)]
        ):
            item = QTreeWidgetItem(self.grid, [scope, "", "—", "—", "—", ""])
            field = QLineEdit(str(port or ""))
            field.setValidator(QIntValidator(1, 65535, field))
            field.setPlaceholderText(tr("端口"))
            field.textChanged.connect(lambda _, i=i: self.reset(i))
            field.returnPressed.connect(self.check)
            self.grid.setItemWidget(item, 1, field)
            cell = QFrame()
            release = button(
                layout(cell), tr("释放端口"), lambda i=i: self.release(i), "link"
            )
            release.setEnabled(False)
            self.grid.setItemWidget(item, 5, cell)
            self.rows.append((item, field, release))
        self.grid.itemDoubleClicked.connect(self.open_folder)
        self.grid.setContextMenuPolicy(Qt.CustomContextMenu)
        self.grid.customContextMenuRequested.connect(self.copy_path)
        self.box.addWidget(self.message)
        self.suggestions = frame(self.box)
        row = frame(self.box)
        label(row, tr("双击目录打开，右键复制路径"), 12, GRAY, 400, 1)
        if apply:
            button(row, tr("应用端口"), lambda: self.use(False))
        button(row, tr("开始检测"), self.check, "primary", "refresh")

    def recent(self, box):
        head = frame(box)
        label(head, tr("最近检测"), 15, INK, 650)
        label(head, tr("本次连接 · 双击重新检测"), 12, GRAY, stretch=1)
        self.clear_recent = button(head, tr("清空"), self.forget, "link", "trash")
        self.records = tree(
            box, [tr("时间"), tr("远端"), tr("远端进程"), tr("本地"), tr("本地进程")], 2
        )
        self.records.setColumnWidth(0, 100)
        self.records.setColumnWidth(1, 90)
        self.records.setColumnWidth(3, 90)
        self.records.setColumnWidth(4, 174)
        self.records.setMinimumHeight(118)
        box.setStretch(box.indexOf(self.records), 1)
        self.records.itemDoubleClicked.connect(self.repeat)
        self.no_records = label(
            box, tr("检测后，这里会保留最近 12 组端口结果。"), 13, GRAY, wrap=True
        )
        self.no_records.setAlignment(Qt.AlignCenter)
        self.suggest_ports = frame(box)
        self.redraw()

    def repeat(self, item, *_):
        if self.timer.isActive():
            return
        self.recheck(item.data(0, Qt.UserRole))

    def recheck(self, ports):
        for (_, edit, _), port in zip(self.rows, ports):
            edit.setText(port)
        self.check()

    def forget(self):
        self.n.recent_ports = []
        self.redraw()

    def redraw(self):
        from visual import clear

        clear(self.suggest_ports)
        self.records.clear()
        items = getattr(self.n, "recent_ports", [])
        self.clear_recent.setVisible(bool(items))
        self.records.setVisible(bool(items))
        self.no_records.setVisible(not items)
        for stamp, ports, names in items:
            row = QTreeWidgetItem(
                self.records,
                [stamp, ports[0] or "—", names[0], ports[1] or "—", names[1]],
            )
            row.setData(0, Qt.UserRole, ports)
            for i in (1, 3):
                row.setForeground(i, QColor(tone(BLUE)))
        choices = []
        for job in self.n.jobs:
            b = job.board
            ports = (
                str(b.remote or getattr(b, "last_remote", 0) or ""),
                str(b.local or getattr(b, "last_local", 0) or ""),
            )
            if any(ports) and ports not in choices:
                choices.append(ports)
        if choices:
            label(self.suggest_ports, tr("实验端口"), 12, GRAY, 550)
            for ports in choices[:3]:
                button(
                    self.suggest_ports,
                    (ports[0] or "—") + " → " + (ports[1] or "—"),
                    lambda p=ports: self.recheck(p),
                    "link",
                )
            self.suggest_ports.addStretch()
        self.suggest_ports.parentWidget().setVisible(bool(choices))

    def remember(self):
        if not hasattr(self, "records"):
            return
        ports = [edit.text() for _, edit, _ in self.rows]
        names = [
            item.text(3) + ("  ·  " + item.text(2) if item.text(2) != "—" else "")
            for item, _, _ in self.rows
        ]
        entries = [e for e in getattr(self.n, "recent_ports", []) if ports != e[1]]
        self.n.recent_ports = [(time.strftime("%H:%M:%S"), ports, names), *entries[:11]]
        self.redraw()

    def copy_path(self, pos):
        item = self.grid.itemAt(pos)
        if item and item.text(4) != "—":
            QApplication.clipboard().setText(item.text(4))
            self.message.setText(tr("已复制目录"))

    def open_folder(self, item, col):
        if col != 4 or item.text(4) == "—":
            return
        i = self.grid.indexOfTopLevelItem(item)
        if not self.n.active:
            return
        if isinstance(self.window(), QDialog):
            self.window().reject()
            if isinstance(self.parentWidget().parentWidget(), QDialog):
                self.parentWidget().parentWidget().reject()
        self.w.activate(self.n, 4)
        tool = self.n.tools.get(4)
        if tool:
            (tool.remote if i == 0 else tool.local).load(item.text(4))

    def reset(self, i):
        from visual import clear

        self.info.pop(i, None)
        self.message.clear()
        clear(self.suggestions)
        item, _, release = self.rows[i]
        release.setEnabled(False)
        release.setText(tr("释放端口"))
        for col in [2, 3, 4]:
            item.setText(col, "—")
            item.setData(col, Qt.AccessibleDescriptionRole, "")
        item.setForeground(3, QColor(tone(INK)))

    def values(self):
        values = [field.text().strip() for _, field, _ in self.rows]
        if any(
            s and not (s.isascii() and s.isdigit() and 1 <= int(s) <= 65535)
            for s in values
        ):
            raise ValueError(tr("端口范围为 1 至 65535"))
        return [int(s or 0) for s in values]

    def use(self, existing):
        try:
            ports = self.values()
        except ValueError as exc:
            self.message.setText(str(exc))
            return
        self.apply(*ports, existing)
        self.window().accept()

    def check(self, *, released=""):
        if self.timer.isActive():
            return
        for i in range(2):
            self.reset(i)
        try:
            ports = self.values()
        except ValueError as exc:
            self.message.setText(str(exc))
            return
        if not any(ports):
            self.message.setText(tr("请至少填写一个端口"))
            return
        transport = self.n.conn.transport if self.n.active else None

        def query():
            results = {}
            for i, p in enumerate(ports):
                if p:
                    try:
                        results[i] = (
                            local_info(p)
                            if i
                            else (
                                remote(transport, "inspect", p)
                                if transport
                                else dict(name=tr("服务器离线"))
                            )
                        )
                    except Exception:
                        results[i] = dict(name=tr("检测失败"))
            return results

        self.run(query, self.fill, operation=released or tr("端口检测"))

    def owner(self, i, port):
        for node in self.w.nodes if i else [self.n]:
            for job in node.jobs:
                if job.worker and job.state == "运行中":
                    cfg = job.worker.cfg
                    if (cfg.local if i else cfg.remote) == port and (
                        i or cfg.mode == "launch"
                    ):
                        return node, job

    def fill(self, results):
        self.info.update(results)
        if any(
            d.get("name") in (tr("检测失败"), tr("服务器离线"))
            for d in results.values()
        ):
            self.message.setText(tr("端口检测失败"))
            self.message.setStyleSheet("color:" + tone(RED) + ";")
            operation_failed(self.w, self.n, tr("端口管理"), tr("端口检测失败"))
        for i, data in results.items():
            item, edit, release = self.rows[i]
            port = int(edit.text())
            owner = self.owner(i, port)
            if (i and data.get("pid") != os.getpid()) or (
                not i and not data.get("board")
            ):
                owner = None
            if owner:
                data["managed"] = owner
            name = data["name"] if data.get("pid") else tr(data["name"])
            if owner:
                name = tr("当前任务 · ") + owner[1].board.name
            elif data.get("board"):
                name = (
                    "TensorBoard"
                    if name.casefold() == "tensorboard"
                    else "TensorBoard · " + name
                )
            for col, text in [
                (2, str(data.get("pid", "—"))),
                (3, name),
                (4, data.get("cwd", "—")),
            ]:
                item.setText(col, text)
                item.setData(col, Qt.AccessibleDescriptionRole, text)
            item.setForeground(
                3, QColor(tone(TEAL if data.get("free") else BLUE if owner else RED))
            )
            release.setText(
                tr("授权检测") if data.get("permission") else tr("释放端口")
            )
            release.setEnabled(
                bool(
                    owner
                    or data.get("permission")
                    or ("start" in data and (not i or data["pid"] != os.getpid()))
                )
            )
            if data.get("suggest"):
                action = tr("本地") if i else tr("远端")
                button(
                    self.suggestions,
                    action + tr("建议 ") + str(data["suggest"]),
                    lambda edit=edit, p=data["suggest"]: edit.setText(str(p)),
                    "link",
                )
            if not i and data.get("board") and self.apply:
                button(
                    self.suggestions, tr("转发已有实例"), lambda: self.use(True), "link"
                )
                self.message.setText(tr("日志目录  ") + data.get("logdir", tr("未知")))
        self.suggestions.addStretch()
        self.remember()

    def release(self, i):
        data = self.info.get(i)
        if not data:
            return
        port = self.values()[i]
        if not i and not self.n.active:
            return
        generation = self.n.generation
        if data.get("permission") and not i:
            secret = authorize(
                self,
                self.n,
                tr("查找远端 TCP 端口 {0} 的占用者，仅读取进程信息。").format(port),
            )
            if secret is None:
                return
            transport = self.n.conn.transport

            def found(row):
                self.reset(0)
                row["privileged"] = True
                self.fill({0: row})

            self.run(
                lambda: remote(transport, "inspect", port, password=secret),
                found,
                operation=tr("授权检测"),
            )
            return
        managed = data.get("managed")
        if managed:
            node, job = managed
            if self.w.ask(
                tr("停止 {0} 的任务 {1} 及对应隧道？").format(
                    node.server.name, job.board.name
                )
            ) and managed == self.owner(i, port):
                self.w.toggle_job(node, job)
                QTimer.singleShot(1500, self, self.check)
            return
        if not self.w.ask(
            tr(
                "释放{0}端口 {1} 将结束进程 {2}（PID {3}）。\n工作目录  {4}\n未保存的数据可能丢失，确定继续？"
            ).format(
                tr("本地") if i else tr("远端"),
                port,
                data["name"],
                data["pid"],
                data.get("cwd", "—"),
            )
        ):
            return
        if not i and (not self.n.active or self.n.generation != generation):
            return
        secret = None
        if not i and data.get("privileged"):
            secret = authorize(
                self,
                self.n,
                tr("停止 TCP 端口 {0} 的占用者").format(port)
                + f"\n{data['user']} · PID {data['pid']} · {data['name']}",
            )
            if secret is None:
                return
        transport = self.n.conn.transport if self.n.active else None
        self.run(
            lambda: (
                release_local(port, data)
                if i
                else remote(transport, "end", port, [data], password=secret)
            ),
            self.released,
            operation=tr("释放端口") + " " + str(port),
        )

    def released(self, lines):
        self.w.log(tr("端口管理"), "；".join(lines), self.n)
        if not all(
            "已发送退出请求" in x and "仍在运行" not in x or "已请求结束" in x
            for x in lines
        ):
            details(self, tr("操作结果"), "\n".join(lines))
        self.check(released=self.operation)


def port_dialog(parent, w, n, remote_port=0, local_port=0, apply=None):
    dialog = QDialog(parent)
    dialog.setWindowTitle(tr("端口检测"))
    dialog.resize(810, 320)
    box = layout(dialog, True, 18, 12)
    label(box, n.server.display, 15, INK, 650)
    panel = Ports(w, n, remote_port, local_port, apply)
    box.addWidget(panel)
    box.addStretch()
    if remote_port or local_port:
        panel.check()
    dialog.exec()
    dialog.deleteLater()


class ProcessItem(QTreeWidgetItem):
    def __lt__(self, other):
        col = self.treeWidget().sortColumn()
        if col in (0, 3, 4, 5):
            return self.data(col, Qt.UserRole + 1) < other.data(col, Qt.UserRole + 1)
        return super().__lt__(other)


class Processes(RequestPanel):
    def __init__(self, w, n):
        super().__init__(w, n)
        top = frame(self.box)
        self.find = QLineEdit()
        self.find.setPlaceholderText(tr("搜索 PID、进程名或目录"))
        top.addWidget(self.find, 1)
        self.rows = []
        self.items = []
        self.hierarchical = QCheckBox(tr("进程树"))
        top.addWidget(self.hierarchical)
        self.hierarchical.toggled.connect(lambda: self.fill(self.rows))
        self.others = QCheckBox(tr("所有用户"))
        top.addWidget(self.others)
        self.others.toggled.connect(self.refresh)
        button(top, tr("刷新"), self.refresh, "", "refresh")
        self.grid = tree(
            self.box,
            [
                "PID",
                tr("进程名称"),
                tr("用户"),
                tr("CPU 均值 %"),
                "RSS MiB",
                tr("启动时间"),
                tr("工作目录"),
                tr("启动方式"),
                "PPID",
            ],
            6,
        )
        self.grid.setMinimumHeight(220)
        self.grid.setColumnWidth(7, 106)
        self.grid.setColumnWidth(8, 76)
        self.grid.setUniformRowHeights(True)
        self.chunk = QTimer(self)
        self.chunk.timeout.connect(self.fill_page)
        self.debounce = QTimer(self)
        self.debounce.setSingleShot(True)
        self.debounce.timeout.connect(self.filter)
        self.grid.setSelectionMode(QAbstractItemView.ExtendedSelection)
        for i, size in enumerate((76, 112, 82, 96, 86, 145)):
            self.grid.setColumnWidth(i, size)
        self.grid.setSortingEnabled(True)
        self.grid.sortItems(0, Qt.AscendingOrder)
        self.grid.itemDoubleClicked.connect(self.detail)
        self.find.textChanged.connect(
            lambda: (
                self.debounce.start(130)
                if self.grid.topLevelItemCount() > 500
                else self.filter()
            )
        )
        self.box.addWidget(self.message)
        foot = frame(self.box)
        self.count = label(foot, "", 12, GRAY, 400, 1)
        self.watch_btn = button(foot, tr("添加监视"), self.watch)
        self.end_btn = button(foot, tr("结束进程"), lambda: self.end(False), "stop")
        self.force_btn = button(foot, tr("强制结束"), lambda: self.end(True), "stop")
        self.stats()
        self.grid.itemSelectionChanged.connect(self.stats)
        self.refresh()

    def refresh(self):
        if self.n.active:
            transport = self.n.conn.transport
            others = self.others.isChecked()
            self.run(
                lambda: remote(
                    transport, "list", others=others, items=list(self.n.launches)
                ),
                self.fill,
                operation=tr("进程列表"),
            )

    def fill(self, rows):
        self.rows = rows
        self.items = []
        self.grid.setSortingEnabled(False)
        self.grid.clear()
        self.grid.setRootIsDecorated(self.hierarchical.isChecked())
        self.grid.setColumnWidth(0, 134 if self.hierarchical.isChecked() else 76)
        self.chunk.stop()
        self.pending = rows
        self.next = 0
        self.fill_page()

    def fill_page(self):
        rows = self.pending
        self.grid.setUpdatesEnabled(False)
        for row in rows[self.next : self.next + 128]:
            from ops.views import origin

            item = ProcessItem(
                self.grid,
                [
                    str(row["pid"]),
                    row["name"],
                    row["user"],
                    str(row["cpu"]),
                    str(row["rss"]),
                    time.strftime("%m-%d %H:%M:%S", time.localtime(row["since"])),
                    row["cwd"],
                    origin(row),
                    str(row.get("ppid", "-")),
                ],
            )
            self.items.append(item)
            item.setData(0, Qt.UserRole, row)
            for col, k in [(0, "pid"), (3, "cpu"), (4, "rss"), (5, "since")]:
                item.setData(col, Qt.UserRole + 1, row[k])
            item.setData(6, Qt.AccessibleDescriptionRole, row["cwd"])
            item.setForeground(
                7, QColor(tone(TEAL if row.get("origin") == "tmux" else BLUE))
            )
        self.grid.setUpdatesEnabled(True)
        self.next += 128
        if self.next < len(rows):
            if not self.chunk.isActive():
                self.chunk.start(5)
            return
        self.chunk.stop()
        if getattr(self, "_success", ""):
            self.message.setText(self._success)
            self._success = ""
        self.pending = []
        if self.hierarchical.isChecked():
            self.grid.setUpdatesEnabled(False)
            self.grid.invisibleRootItem().takeChildren()
            mapping = {r["pid"]: (r, item) for r, item in zip(rows, self.items)}
            for r, item in zip(rows, self.items):
                p = mapping.get(r.get("ppid"))
                if p and p[0].get("start", 0) <= r.get("start", 0):
                    cur = p
                    for _ in range(48):
                        if not cur:
                            p[1].addChild(item)
                            break
                        if cur[1] is item:
                            break
                        cur = mapping.get(cur[0].get("ppid"))
                if not item.parent():
                    self.grid.addTopLevelItem(item)
            self.grid.expandToDepth(1)
            self.grid.setUpdatesEnabled(True)
        self.grid.setSortingEnabled(True)
        self.filter()
        if len(rows) == 4096:
            self.message.setText(tr("仅列出前 4096 个进程"))

    def detail(self, item, col):
        from ops.views import live_detail

        live_detail(self.w, self.n, item.data(0, Qt.UserRole))

    def selected(self):
        return [
            i.data(0, Qt.UserRole)
            for i in self.grid.selectedItems()
            if not i.isHidden()
        ]

    def stats(self):
        rows = self.selected()
        self.watch_btn.setEnabled(
            bool(rows) and not any(r.get("foreign") for r in rows)
        )
        self.end_btn.setEnabled(0 < len(rows) <= 64)
        self.force_btn.setEnabled(0 < len(rows) <= 64)
        self.count.setText(
            tr("已选 {0} / {1} 个进程").format(len(rows), len(self.items))
        )

    def filter(self):
        query = self.find.text().strip().casefold()
        self.grid.setUpdatesEnabled(False)
        matches = [
            i
            for i in self.items
            if not query
            or any(query in i.text(k).casefold() for k in (0, 1, 2, 6, 7, 8))
        ]
        shown = {id(i) for i in matches}
        if query and self.hierarchical.isChecked():
            for item in matches:
                parent = item.parent()
                while parent:
                    parent.setExpanded(True)
                    shown.add(id(parent))
                    parent = parent.parent()
        for item in self.items:
            item.setHidden(id(item) not in shown)
            if item.isHidden() and item.isSelected():
                item.setSelected(False)
        self.grid.setUpdatesEnabled(True)
        self.stats()

    def watch(self):
        rows = self.selected()
        if not rows:
            return
        from tasks.process_watch import change

        rules = self.n.server.watches
        new = [
            ["pid", str(p["pid"])] for p in rows if ["pid", str(p["pid"])] not in rules
        ]
        if len(new) + len(rules) > 16:
            self.message.setText(tr("每台服务器最多监视 16 条规则"))
            return
        rules.extend(new)
        self.n.history.selected = rules.index(["pid", str(rows[0]["pid"])])
        self.n.task_page = 2
        change(self.w, self.n)

    def end(self, force):
        rows = self.selected()
        if not rows or len(rows) > 64:
            self.message.setText(tr("请选中 1 至 64 个进程"))
            return
        kind = tr("强制结束") if force else tr("结束")
        generation = self.n.generation
        details = "\n".join(f"{p['pid']}    {p['user']}    {p['name']}" for p in rows)
        if not self.w.ask(
            tr("确定在 {0} 上{1}这 {2} 个进程？未保存的数据可能丢失。\n{3}").format(
                self.n.server.name, kind, len(rows), details
            )
        ):
            return
        if not self.n.active or generation != self.n.generation:
            return
        secret = None
        if any(r.get("foreign") for r in rows):
            secret = authorize(self, self.n, kind + "\n" + details)
            if secret is None:
                return
        transport = self.n.conn.transport
        self.run(
            lambda: remote(transport, "end", items=rows, force=force, password=secret),
            self.finished,
            operation=kind,
        )

    def finished(self, result):
        self.w.log(tr("进程管理"), "；".join(result), self.n)
        details(self, tr("操作结果"), "\n".join(result))
        if isValid(self):
            self._success = self.operation + " · " + tr("成功")
            self.refresh()


def task_panel(w, n, card):
    row = frame(card, gap=6)

    def select(i):
        n.task_page = i
        w.render()

    for i, text in [
        (4, tr("任务管理")),
        (1, tr("进程列表")),
        (2, tr("进程监视")),
        (0, tr("端口管理")),
    ]:
        button(
            row, text, lambda i=i: select(i), "primary" if n.task_page == i else "link"
        )
    if n.active:
        from i18n import language

        compact = (language() == "en" and w.width() < 1210) or w.width() < 920
        for idx, name, glyph in [
            (2, "训练队列", "clock"),
            (3, "分布式训练", "network"),
        ]:
            button(
                row,
                "" if compact else tr(name),
                lambda idx=idx: w.show_training_task(n, idx),
                "icon" if compact else "link",
                glyph if compact else None,
                tr(name),
            )
    row.addStretch()
    if not w.filter and n.active:
        from tasks.launch import start_dialog

        button(row, tr("启动脚本"), lambda: start_dialog(w, n), "link", "play")
    if n.task_page == 4:
        from ops.views import View
        import weakref

        panel = View(w, n, 2, header=row)
        n.task_view = weakref.ref(panel)
        card.addWidget(panel, 1)
    elif n.task_page == 2:
        from dashboard import monitoring

        monitoring(w, n, card)
    elif n.task_page == 0:
        panel = Ports(w, n, *n.port_values)
        for i, (_, field, _) in enumerate(panel.rows):
            field.textChanged.connect(
                lambda text, i=i: n.port_values.__setitem__(i, text)
            )
        panel.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Maximum)
        card.addWidget(panel)
        panel.recent(card)
        panel.no_records.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Expanding)
        card.setStretch(card.indexOf(panel.no_records), 1)
    elif n.active:
        card.addWidget(Processes(w, n))
    else:
        label(card, tr("请先连接 SSH"), 13, GRAY)
