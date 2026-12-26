"""A shared, selectable SSH archive and snapshot table for both entry points."""

import time

from PySide6.QtCore import Qt, QSignalBlocker, QTimer
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QFrame,
    QHeaderView,
    QLineEdit,
    QMenu,
    QMessageBox,
    QTreeWidget,
    QTreeWidgetItem,
)

import cleanup
from i18n import language, tr
from records import detail, load_record
from visual import BLUE, GRAY, TEAL, button, frame, icon, label, layout, tone


class ArchiveView(QFrame):
    def __init__(self, w, dialog=None):
        super().__init__()
        self.w, self.dialog = w, dialog
        self.language = language()
        self.signature = None
        self.page = 0
        self.picked = set()
        self.rows = {}
        self.setObjectName("card" if dialog is None else "embedded")
        box = layout(self, True, 14 if dialog is None else 0, 12)
        head = frame(box)
        self.kind = QComboBox()
        self.kind.addItems([tr("SSH 存档"), tr("监控快照")])
        self.kind.setItemIcon(0, icon("server", BLUE))
        self.kind.setItemIcon(1, icon("chart", BLUE))
        self.kind.setMinimumContentsLength(10)
        head.addWidget(self.kind)
        self.search = QLineEdit()
        self.search.setClearButtonEnabled(True)
        self.search.setPlaceholderText(tr("搜索名称、地址、用户或端口"))
        head.addWidget(self.search, 1)
        self.pager = QFrame()
        controls = layout(self.pager)
        self.prev = button(controls, tr("上一页"), lambda: self.turn(-1))
        self.page_label = label(controls, "", 12, GRAY)
        self.next = button(controls, tr("下一页"), lambda: self.turn(1))
        head.addStretch()
        head.addWidget(self.pager)
        self.add = button(head, tr("新增存档"), self.create, "primary", "add")
        self.table = t = QTreeWidget()
        t.setObjectName("profileTable")
        t.setRootIsDecorated(False)
        t.setIndentation(0)
        t.setAlternatingRowColors(True)
        t.setUniformRowHeights(True)
        t.setSelectionMode(QAbstractItemView.SingleSelection)
        t.setEditTriggers(QAbstractItemView.NoEditTriggers)
        t.setContextMenuPolicy(Qt.CustomContextMenu)
        t.setTextElideMode(Qt.ElideMiddle)
        t.setColumnCount(6)
        t.header().setStretchLastSection(False)
        t.header().setSectionsMovable(False)
        t.header().setMinimumSectionSize(34)
        box.addWidget(t, 1)
        self.empty = label(box, "", 13, GRAY, stretch=1)
        self.empty.setAlignment(Qt.AlignCenter)
        bar = frame(box)
        self.all = QCheckBox(tr("全选"))
        bar.addWidget(self.all)
        self.count = label(bar, "", 12, GRAY)
        bar.addStretch()
        self.remove = button(bar, tr("清理所选"), self.clear_selected, "stop", "trash")
        self.all.clicked.connect(self.toggle_all)
        self.search.textChanged.connect(self.filter)
        self.kind.currentIndexChanged.connect(self.change_kind)
        t.itemChanged.connect(self.check)
        t.itemClicked.connect(self.click)
        t.itemDoubleClicked.connect(self.open)
        t.customContextMenuRequested.connect(self.menu)
        self.timer = QTimer(self)
        self.timer.setInterval(1200)
        self.timer.timeout.connect(self.sync)
        self.change_kind()

    @property
    def snapshots(self):
        return self.kind.currentIndex() == 1

    def showEvent(self, event):
        super().showEvent(event)
        self.sync()
        if self.dialog and not self.snapshots:
            self.timer.start()

    def hideEvent(self, event):
        self.timer.stop()
        super().hideEvent(event)

    def change_kind(self):
        self.picked.clear()
        self.search.clear()
        self.page = 0
        self.signature = None
        self.search.setVisible(not self.snapshots)
        self.pager.setVisible(self.snapshots)
        self.add.setVisible(not self.snapshots)
        t = self.table
        titles = (
            ["", "快照名称", "记录时间", "服务器", "进程", "操作"]
            if self.snapshots
            else ["", "服务器名称", "用户名@IP", "Port", "在线状态", "操作"]
        )
        t.setHeaderLabels([tr(k) for k in titles])
        for i in range(6):
            t.header().setSectionResizeMode(
                i, QHeaderView.Stretch if i in (1, 2) else QHeaderView.ResizeToContents
            )
        if self.isVisible():
            if self.dialog and not self.snapshots:
                self.timer.start()
            else:
                self.timer.stop()
            self.sync()

    def sync(self):
        if self.snapshots:
            paths = sorted(cleanup.snapshot_paths(self.w), reverse=True)
            pages = max(1, (len(paths) + 11) // 12)
            self.page = min(pages - 1, self.page)
            current = paths[self.page * 12 : self.page * 12 + 12]
            signature = (self.page, len(paths), *current)
            if self.signature == signature:
                return
            self.page_label.setText(f"{self.page + 1} / {pages}")
            self.prev.setEnabled(self.page > 0)
            self.next.setEnabled(self.page + 1 < pages)
        else:
            current = list(self.w.nodes)
            signature = tuple(
                (
                    n,
                    n.archived,
                    n.state,
                    n.server.name,
                    n.server.user,
                    n.server.host,
                    n.server.ssh,
                    n.server.auth,
                    n.server.credential_id,
                )
                for n in current
            )
            if self.signature == signature:
                return
        self.signature = signature
        self.picked.intersection_update(
            ref for ref in current if self.snapshots or ref.archived
        )
        with QSignalBlocker(self.table):
            self.table.clear()
            self.rows.clear()
            for ref in current:
                if self.snapshots:
                    self.snapshot_row(ref)
                else:
                    self.profile_row(ref)
        self.filter()

    def add_row(self, ref, columns, selectable=True):
        row = QTreeWidgetItem(self.table, ["", *columns, ""])
        self.rows[ref] = row
        row.setData(0, Qt.UserRole, ref)
        for i, value in enumerate(columns, 1):
            row.setData(i, Qt.AccessibleDescriptionRole, value)
        if selectable:
            row.setCheckState(0, Qt.Checked if ref in self.picked else Qt.Unchecked)
        else:
            row.setIcon(0, icon("clock"))
            row.setData(0, Qt.AccessibleDescriptionRole, tr("临时连接"))
        row.setIcon(5, icon("more", BLUE))
        row.setData(5, Qt.AccessibleDescriptionRole, tr("操作"))
        return row

    def profile_row(self, n):
        s = n.server
        row = self.add_row(
            n,
            [s.name or s.default_name, f"{s.user}@{s.host}", str(s.ssh), tr(n.state)],
            n.archived,
        )
        row.setIcon(1, icon("server", GRAY, 15))
        if s.credential_id:
            row.setIcon(1, icon("key", BLUE, 15))
            row.setData(
                1, Qt.AccessibleDescriptionRole, s.name + " · " + tr("已保存凭据")
            )
        color = TEAL if n.active else GRAY
        row.setIcon(4, icon("dot", color, 14))
        row.setForeground(4, QColor(tone(color)))
        if not n.archived:
            row.setText(5, tr("保存存档"))
            row.setIcon(5, icon("save", BLUE, 15))
            row.setForeground(5, QColor(tone(BLUE)))

    def snapshot_row(self, path):
        try:
            data = load_record(path)
            servers = data["servers"]
            info = [
                str(data["title"]),
                time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(data["time"])),
                str(len(servers)),
                str(sum(len(s["processes"]) for s in servers)),
            ]
        except Exception:
            info = [path.name, tr("记录无法读取"), "—", "—"]
        row = self.add_row(path, info)
        row.setIcon(5, icon("open", BLUE))
        row.setData(5, Qt.AccessibleDescriptionRole, tr("查看"))

    def turn(self, step):
        self.picked.clear()
        self.page += step
        self.sync()

    def filter(self):
        text = self.search.text().strip().casefold()
        for ref, row in self.rows.items():
            hide = bool(
                text
                and text not in " ".join(row.text(i) for i in range(1, 5)).casefold()
            )
            row.setHidden(hide)
            if hide and ref in self.picked:
                self.picked.discard(ref)
                with QSignalBlocker(self.table):
                    row.setCheckState(0, Qt.Unchecked)
        any_rows = any(not row.isHidden() for row in self.rows.values())
        self.table.setVisible(any_rows)
        self.empty.setVisible(not any_rows)
        self.empty.setText(
            tr("没有匹配的存档")
            if text
            else tr("暂无监控快照")
            if self.snapshots
            else tr("暂无 SSH 存档，点击「新增存档」添加服务器。")
        )
        self.update_count()

    def check(self, row, column):
        if column != 0:
            return
        ref = row.data(0, Qt.UserRole)
        if row.checkState(0) == Qt.Checked:
            self.picked.add(ref)
        else:
            self.picked.discard(ref)
        self.update_count()

    def update_count(self):
        total = sum(
            not r.isHidden() and (self.snapshots or n.archived)
            for n, r in self.rows.items()
        )
        self.count.setText(tr("已选 {0} / {1} 条").format(len(self.picked), total))
        self.remove.setEnabled(bool(self.picked))
        self.all.setEnabled(bool(total))
        self.all.setTristate(0 < len(self.picked) < total)
        self.all.setCheckState(
            Qt.Unchecked
            if not self.picked
            else Qt.Checked
            if len(self.picked) == total
            else Qt.PartiallyChecked
        )

    def toggle_all(self):
        with QSignalBlocker(self.table):
            for ref, row in self.rows.items():
                if row.isHidden() or not (self.snapshots or ref.archived):
                    continue
                if self.all.isChecked():
                    self.picked.add(ref)
                    row.setCheckState(0, Qt.Checked)
                else:
                    self.picked.discard(ref)
                    row.setCheckState(0, Qt.Unchecked)
        self.update_count()

    def clear_selected(self):
        selected = [ref for ref in self.rows if ref in self.picked]
        if not selected:
            return
        names = [
            self.rows[ref].text(1) if self.snapshots else ref.server.display
            for ref in selected[:5]
        ]
        if len(selected) > 5:
            names.append("…")
        note = (
            tr("删除选中的 {0} 条本地监控快照？")
            if self.snapshots
            else tr(
                "删除选中的 {0} 条 SSH 存档和关联凭据、任务配置？已连接的会话会转为临时连接，远端文件不受影响。"
            )
        )
        if not cleanup.confirm(
            self,
            tr("清理所选"),
            note.format(len(selected)) + "\n\n" + "\n".join(names),
            tr("确认清空"),
        ):
            return
        try:
            if self.snapshots:
                failed = cleanup.remove_snapshots(self.w, selected)
                self.w.render()
            else:
                failed = cleanup.remove_profiles(self.w, selected)
        except OSError:
            failed = 1
        self.sync()
        if failed:
            QMessageBox.warning(
                self,
                tr("清理所选"),
                tr("部分内容未能清理。请检查目录权限和系统密钥环后重试。"),
            )

    def create(self):
        self.search.clear()
        self.edit(None)

    def edit(self, node):
        if node:
            if self.dialog:
                self.dialog.accept()
            self.w.manage()
            self.w.manager.choose([node], True)
            self.w.manager.table.scrollToItem(self.w.manager.rows[node][0])
            return
        edited = self.w.edit_server(node, archive=True)
        if self.dialog and edited and edited.conn:
            self.dialog.accept()
        self.sync()

    def click(self, row, col):
        if col != 5:
            return
        ref = row.data(0, Qt.UserRole)
        if self.snapshots:
            detail(self.w, ref)
        elif not ref.archived:
            self.w.store_profile(ref)
            self.sync()
        else:
            pos = self.table.visualItemRect(row).center()
            pos.setX(self.table.columnViewportPosition(5) + 8)
            self.menu(pos, row)

    def open(self, row, col):
        if col in (0, 5):
            return
        ref = row.data(0, Qt.UserRole)
        if self.snapshots:
            detail(self.w, ref)
        elif not ref.conn and not ref.retry_at and ref.archived:
            self.edit(ref)
        else:
            self.enter(ref)

    def enter(self, n):
        if self.dialog:
            self.dialog.accept()
        self.w.enter(n)

    def menu(self, pos, row=None):
        row = row or self.table.itemAt(pos)
        if not row or self.snapshots:
            return
        n = row.data(0, Qt.UserRole)
        actions = QMenu(self)
        actions.addAction(tr("进入") if n.active else tr("连接"), lambda: self.enter(n))
        if n.archived:
            edit = actions.addAction(tr("服务器管理"), lambda: self.edit(n))
            edit.setEnabled(not n.conn and not n.retry_at)
            if n.server.credential_id:
                actions.addAction(tr("忘记凭据"), lambda: self.w.forget_login(n))
        else:
            actions.addAction(tr("保存存档"), lambda: self.w.store_profile(n))
        actions.exec(self.table.viewport().mapToGlobal(pos))
        actions.deleteLater()
        self.sync()
