"""On-demand job tools. Results are consumed on the GUI thread only."""

from i18n import tr

import os
import queue
import time
from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QIntValidator, QColor
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QFrame,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QTreeWidget,
    QTreeWidgetItem,
    QAbstractItemView,
)
from session import background
from tasks.operations import local_info, remote, release_local
from visual import BLUE, INK, GRAY, TEAL, RED, button, layout, label, frame, tone


class RequestPanel(QFrame):
    def __init__(self, w, n):
        super().__init__()
        self.w, self.n = w, n
        self.box = layout(self, True, gap=9)
        self.results = queue.Queue(1)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.poll)
        self.message = QLabel()
        self.message.setTextFormat(Qt.PlainText)
        self.message.setWordWrap(True)

    def run(self, fn, callback):
        if self.timer.isActive():
            return
        generation = self.n.generation
        self.setEnabled(False)
        self.message.setText(tr("正在处理…"))
        output = self.results

        def worker():
            try:
                output.put((generation, callback, fn(), None))
            except Exception as exc:
                output.put(
                    (generation, callback, None, str(exc)[:250] or tr("请求失败"))
                )

        background(worker)
        self.timer.start(80)

    def poll(self):
        if self.results.empty():
            return
        self.timer.stop()
        self.setEnabled(True)
        generation, callback, result, error = self.results.get()
        if generation != self.n.generation:
            error = tr("连接已变化，请重新操作")
        self.message.setText(error or "")
        if not error:
            callback(result)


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
        self.grid.setFixedHeight(133)
        self.grid.setSelectionMode(QAbstractItemView.NoSelection)
        for i, size in enumerate((60, 92, 72, 138, 150, 96)):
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

    def check(self):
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
                            else remote(transport, "inspect", p)
                            if transport
                            else dict(name=tr("服务器离线"))
                        )
                    except Exception:
                        results[i] = dict(name=tr("检测失败"))
            return results

        self.run(query, self.fill)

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
        self.info = results
        for i, data in results.items():
            item, edit, release = self.rows[i]
            port = int(edit.text())
            owner = self.owner(i, port)
            if i and data.get("pid") != os.getpid():
                owner = None
            if owner:
                data["managed"] = owner
            name = data["name"] if data.get("pid") else tr(data["name"])
            if owner:
                name = tr("当前任务 · ") + owner[1].board.name
            elif data.get("board"):
                name = "TensorBoard · " + name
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
            release.setEnabled(
                bool(
                    owner or ("start" in data and (not i or data["pid"] != os.getpid()))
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

    def release(self, i):
        data = self.info.get(i)
        if not data:
            return
        port = self.values()[i]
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
        if not i and not self.n.active:
            return
        transport = self.n.conn.transport if self.n.active else None
        self.run(
            lambda: (
                release_local(port, data)
                if i
                else remote(transport, "end", port, [data])
            ),
            self.released,
        )

    def released(self, lines):
        self.w.log(tr("端口管理"), "；".join(lines), self.n)
        self.check()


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
            ],
            6,
        )
        self.grid.setFixedHeight(310)
        self.grid.setSelectionMode(QAbstractItemView.ExtendedSelection)
        for i, size in enumerate((76, 112, 82, 96, 86, 145)):
            self.grid.setColumnWidth(i, size)
        self.grid.setSortingEnabled(True)
        self.grid.sortItems(0, Qt.AscendingOrder)
        self.grid.itemDoubleClicked.connect(self.detail)
        self.find.textChanged.connect(self.filter)
        self.box.addWidget(self.message)
        foot = frame(self.box)
        self.count = label(foot, "", 12, GRAY, 400, 1)
        button(foot, tr("添加监视"), self.watch)
        button(foot, tr("结束进程"), lambda: self.end(False), "stop")
        button(foot, tr("强制结束"), lambda: self.end(True), "stop")
        self.grid.itemSelectionChanged.connect(self.stats)
        self.refresh()

    def refresh(self):
        if self.n.active:
            transport = self.n.conn.transport
            self.run(lambda: remote(transport, "list"), self.fill)

    def fill(self, rows):
        self.grid.setSortingEnabled(False)
        self.grid.clear()
        for row in rows:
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
                ],
            )
            item.setData(0, Qt.UserRole, row)
            for col, k in [(0, "pid"), (3, "cpu"), (4, "rss"), (5, "since")]:
                item.setData(col, Qt.UserRole + 1, row[k])
            item.setData(6, Qt.AccessibleDescriptionRole, row["cwd"])
        self.grid.setSortingEnabled(True)
        self.filter()
        if len(rows) == 4096:
            self.message.setText(tr("仅列出前 4096 个进程"))

    def detail(self, item, col):
        QMessageBox.information(
            self,
            tr("进程详情"),
            "\n".join(
                f"{self.grid.headerItem().text(c)}    {item.text(c)}" for c in range(7)
            ),
        )

    def selected(self):
        return [
            i.data(0, Qt.UserRole)
            for i in self.grid.selectedItems()
            if not i.isHidden()
        ]

    def stats(self):
        self.count.setText(
            tr("已选 {0} / {1} 个进程").format(
                len(self.selected()), self.grid.topLevelItemCount()
            )
        )

    def filter(self):
        query = self.find.text().strip().casefold()
        for i in range(self.grid.topLevelItemCount()):
            item = self.grid.topLevelItem(i)
            item.setHidden(not any(query in item.text(k).casefold() for k in (0, 1, 6)))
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
        change(self.w, self.n)
        self.w.activate(self.n, 2)

    def end(self, force):
        rows = self.selected()
        if not rows or len(rows) > 64:
            self.message.setText(tr("请选中 1 至 64 个进程"))
            return
        kind = tr("强制结束") if force else tr("结束")
        details = "\n".join(f"{p['pid']}    {p['name']}" for p in rows)
        if not self.w.ask(
            tr("确定在 {0} 上{1}这 {2} 个进程？未保存的数据可能丢失。\n{3}").format(
                self.n.server.name, kind, len(rows), details
            )
        ):
            return
        if not self.n.active:
            return
        transport = self.n.conn.transport
        self.run(
            lambda: remote(transport, "end", items=rows, force=force), self.finished
        )

    def finished(self, result):
        self.w.log(tr("进程管理"), "；".join(result), self.n)
        QMessageBox.information(self, tr("操作结果"), "\n".join(result))
        self.refresh()


def task_panel(w, n, card):
    row = frame(card, gap=6)

    def select(i):
        n.task_page = i
        w.render()

    for i, text in enumerate([tr("端口管理"), tr("进程管理")]):
        button(
            row, text, lambda i=i: select(i), "primary" if n.task_page == i else "link"
        )
    row.addStretch()
    if n.task_page == 0:
        panel = Ports(w, n, *n.port_values)
        for i, (_, field, _) in enumerate(panel.rows):
            field.textChanged.connect(
                lambda text, i=i: n.port_values.__setitem__(i, text)
            )
        card.addWidget(panel)
    elif n.active:
        card.addWidget(Processes(w, n))
    else:
        label(card, tr("请先连接 SSH"), 13, GRAY)
