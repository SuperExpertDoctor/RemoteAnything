"""Per-server Git Graph workspace. Each repository opens read-only."""

import posixpath
from collections import OrderedDict

from PySide6.QtCore import QEvent, QSignalBlocker, Qt, QTimer
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QDialog,
    QFrame,
    QLineEdit,
    QMessageBox,
    QSizePolicy,
)

from files import Pane, complete_folders
from i18n import tr
from notifications import operation_failed
from preferences import split_layout
from visual import BLUE, GRAY, INK, button, frame, icon, label, layout

from .client import ERRORS, Reader
from .detail import Details
from .graph import CommitTable, badges
from .reader import PAGE


class Directory(QDialog):
    def __init__(self, owner, transport, path):
        super().__init__(owner)
        self.setWindowTitle(tr("选择远端目录"))
        self.resize(630, 550)
        self.setMinimumSize(435, 360)
        outer = layout(self, True, 14, 10)
        self.pane = Pane(transport, compact=True, initial=path, folders_only=True)
        outer.addWidget(self.pane, 1)
        self.pane.tree.setSelectionMode(QAbstractItemView.SingleSelection)
        self.pane.tree.setColumnHidden(1, True)
        self.pane.tree.setObjectName("folderPicker")
        footer = frame(outer, "card", pad=(12, 9, 12, 9))
        label(footer, tr("已选目录"), 12, GRAY)
        self.selection = label(footer, "—", 13, INK, 550, stretch=1)
        self.selection.setAccessibleDescription("")
        self.selection.setTextInteractionFlags(Qt.TextSelectableByMouse)
        actions = frame(outer)
        actions.addStretch()
        button(actions, tr("取消"), self.reject)
        self.use = button(actions, tr("确定"), self.accept, "primary")
        self.use.setMinimumWidth(92)
        self.use.setEnabled(False)
        self.pane.loading.connect(self.loading)
        self.pane.directoryChanged.connect(self.listed)
        self.pane.address.textEdited.connect(self.editing)
        self.pane.tree.itemSelectionChanged.connect(self.update_choice)
        self.finished.connect(lambda _: self.pane.stop())
        self.pane.address.setFocus()

    def loading(self):
        self.selection.setText("—")
        self.use.setEnabled(False)

    def listed(self):
        path = self.pane.path
        if not self.pane.tree.isEnabled() or self.pane.address.text() not in (
            path,
            path.rstrip("/") + "/",
        ):
            self.loading()
            self.pane.status.setText(tr("请选择建议目录，或按回车读取输入的路径。"))
            return
        self.use.setEnabled(True)
        self.update_choice()

    def editing(self):
        self.pane.tree.clearSelection()
        self.listed()

    def update_choice(self):
        if self.pane.tree.selectedItems() and self.pane.tree.isEnabled():
            self.pane.address.setText(self.pane.path)
            self.use.setEnabled(True)
        if self.use.isEnabled():
            path = self.chosen()
            self.selection.setText(
                self.selection.fontMetrics().elidedText(
                    path, Qt.ElideMiddle, max(120, self.selection.width() - 4)
                )
            )
            self.pane.status.setText(
                tr("单击选中目录，双击进入。未选中时使用当前目录。")
            )

    def chosen(self):
        items = self.pane.tree.selectedItems()
        return (
            posixpath.join(self.pane.path, items[0].text(0))
            if items
            else self.pane.path
        )


class GitGraph(QFrame):
    def __init__(self, window, node):
        super().__init__()
        self.owner, self.node = window, node
        self.reader = Reader(self, node.conn.transport)
        self.cache = OrderedDict()
        self.boundaries = OrderedDict()
        self.info = None
        self.directory = None
        self.warning = None
        self.loading = False
        self.skip = 0
        self.branch = ""
        self.more = False
        self.matches = []
        self.selected = -1
        box = layout(self, True, (0, 0, 6, 6), 10)
        pathbar = frame(box, "card", pad=(12, 10, 12, 10), gap=8)
        self.pathbar = pathbar.parentWidget()
        self.caption = label(pathbar, tr("远端路径"), 13, INK, 550)
        self.path = QComboBox()
        self.path.setEditable(True)
        self.path.setInsertPolicy(QComboBox.NoInsert)
        self.path.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.path.addItems(node.server.git_paths[:10])
        self.path.setCompleter(None)
        self.folders = complete_folders(self.path.lineEdit(), self.reader.transport)
        self.path.lineEdit().setPlaceholderText(tr("输入远端 Git 仓库路径"))
        self.path.lineEdit().addAction(icon("folder", BLUE), QLineEdit.LeadingPosition)
        self.path.lineEdit().setClearButtonEnabled(True)
        self.path.currentTextChanged.connect(self.edited)
        pathbar.addWidget(self.path, 1)
        self.browse_button = button(pathbar, tr("浏览"), self.browse)
        self.open_button = button(
            pathbar, tr("打开仓库"), self.open_path, "primary", "git"
        )
        self.refresh = button(pathbar, tr("刷新"), self.reload, "", "refresh")
        self.message = label(box, "", 12, GRAY, wrap=True)
        self.message.setTextFormat(Qt.PlainText)
        self.panels = frame(box, vertical=True, gap=0, stretch=1)
        upper = frame(self.panels, "card", True, (12, 10, 12, 10), 9)
        tools = frame(upper, gap=6)
        self.upper_box = upper
        self.repo_icon = label(tools, "")
        self.repo_icon.setPixmap(icon("git", BLUE, 19).pixmap(19, 19))
        self.name = label(tools, "Git", 15, INK, 650, stretch=1)
        self.name.setProperty("verbatim", True)
        self.name.setTextFormat(Qt.PlainText)
        self.head = label(tools, "", 12, BLUE, 600)
        self.head.setTextFormat(Qt.PlainText)
        self.head.setProperty("verbatim", True)
        self.head.setStyleSheet(
            "background:#E9EFFF;color:#2949AB;border-radius:6px;padding:5px 9px;"
        )
        self.before = button(
            tools, "", lambda: self.move(-1), "icon", "left", tr("上一页")
        )
        self.range = label(tools, "", 12, GRAY)
        self.after = button(
            tools, "", lambda: self.move(1), "icon", "right", tr("下一页")
        )
        self.branches = QComboBox()
        self.branches.setProperty("verbatim", True)
        self.branches.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.branches.setMinimumWidth(130)
        self.branches.setMaximumWidth(210)
        self.branches.activated.connect(self.change_branch)
        tools.addWidget(self.branches, 2)
        self.find = QLineEdit()
        self.find.addAction(icon("search"), QLineEdit.LeadingPosition)
        self.find.setClearButtonEnabled(True)
        self.find.setMaxLength(256)
        self.find.setAccessibleDescription(
            tr("输入时定位本页匹配项，按回车或上下箭头跨页查找。")
        )
        self.find.setPlaceholderText(tr("搜索提交、作者或哈希"))
        self.find.setMinimumWidth(70)
        self.find.setMaximumWidth(320)
        self.find.textChanged.connect(self.search)
        self.find.returnPressed.connect(lambda: self.step(1))
        tools.addWidget(self.find, 3)
        self.count = label(tools, "", 12, GRAY)
        self.prev = button(
            tools, "", lambda: self.step(-1), "icon", "up", tr("上一条匹配")
        )
        self.next = button(
            tools, "", lambda: self.step(1), "icon", "down", tr("下一条匹配")
        )
        self.table = CommitTable()
        self.table.older.connect(lambda: self.move(1))
        self.table.selectionModel().currentRowChanged.connect(self.select)
        upper.addWidget(self.table, 1)
        self.detail = Details(
            window, self.request, self.reader.discard, self.toggle_details
        )
        from .workbench import Workbench

        self.dock = Workbench(self, pathbar)
        self.panels.addWidget(self.dock)
        self.split = split_layout(
            window, "gitHistory", self.panels, [390, 325], vertical=True
        )
        self.expanded = None
        self.delay = QTimer(self)
        self.delay.setSingleShot(True)
        self.delay.timeout.connect(self.read_selected)
        self.empty = frame(box, "card", True, 24, 12, stretch=1)
        self.empty.addStretch()
        symbol = label(self.empty, "")
        symbol.setAlignment(Qt.AlignCenter)
        symbol.setPixmap(icon("git", BLUE, 50).pixmap(50, 50))
        title = label(self.empty, tr("查看远端 Git 历史"), 19, INK, 650)
        title.setAlignment(Qt.AlignCenter)
        desc = label(
            self.empty,
            tr("输入项目路径或浏览远端目录，查看分支、合并记录与代码差异。"),
            13,
            GRAY,
            wrap=True,
        )
        desc.setAlignment(Qt.AlignCenter)
        note = label(
            self.empty, tr("默认只读 · 关闭只读可管理仓库和使用终端"), 12, GRAY
        )
        note.setAlignment(Qt.AlignCenter)
        self.empty.addStretch()
        self.panels.parentWidget().hide()
        self.refresh.setEnabled(False)
        self.refresh.hide()
        from .network import Controls

        self.controls = Controls(self)
        self.message.hide()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        short = self.height() < 570
        self.layout().setSpacing(5 if short else 10)
        pad = 4 if short else 10
        for box in (self.pathbar.layout(), self.upper_box):
            box.setContentsMargins(10, pad, 10, pad)
        self.upper_box.setSpacing(3 if short else 9)
        self.table.verticalHeader().setDefaultSectionSize(30 if short else 38)
        self.dock.tighten(short)
        self.caption.setVisible(self.width() > 730)
        self.repo_icon.setVisible(self.width() > 680)
        self.name.setVisible(self.width() > 690)
        self.head.setVisible(self.width() > 890 and bool(self.head.text()))
        self.detail.title.setVisible(self.width() > 680)
        self.detail.compare.setVisible(
            self.width() > 680
            and bool(self.detail.parents.count())
            and self.detail.commit is not None
        )

    def toggle_details(self):
        self.dock.maximize.setChecked(False)
        if self.expanded is None:
            self.expanded = self.split.sizes()
            self.detail.split.parentWidget().hide()
            self.detail.setMaximumHeight(58)
            self.detail.fold.setIcon(icon("up"))
            self.split.setSizes([self.height(), 58])
        else:
            self.detail.setMaximumHeight(16777215)
            self.detail.split.parentWidget().show()
            self.detail.fold.setIcon(icon("down"))
            self.split.setSizes(self.expanded)
            self.expanded = None

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.PaletteChange and hasattr(self, "detail"):
            self.detail.highlight()

    def browse(self):
        if self.directory:
            return
        self.folders.cancel()
        start = self.path.currentText().strip() or "."
        dlg = Directory(self, self.reader.transport, start)
        self.directory = dlg

        def done(result):
            self.directory = None
            if result and not self.reader.stopped:
                self.path.setEditText(dlg.chosen())
                self.open_button.setFocus()
            dlg.deleteLater()

        dlg.finished.connect(done)
        dlg.open()

    def notice(self, text=""):
        self.message.setText(tr(text))
        self.message.setVisible(bool(text))

    def edited(self, path):
        if self.loading:
            return
        changed = self.info and path != self.info["root"]
        self.refresh.setEnabled(bool(self.info and not changed))
        if self.info:
            self.dock.bind(None if changed else self.info["root"])
        self.controls.sync()
        self.notice("当前路径尚未打开，点击「打开仓库」查看。" if changed else "")

    def show_error(self, reason, path, parent=""):
        message = tr(ERRORS.get(reason, ERRORS["read"]))
        self.notice(tr("失败") + " · " + message)
        operation_failed(self.owner, self.node, "Git Graph", message)
        title = {
            "directory": "路径不存在",
            "repository": "未找到 Git 仓库",
            "subfolder": "未找到 Git 仓库",
        }.get(reason, "无法打开仓库")
        dlg = QMessageBox(
            QMessageBox.Warning,
            tr(title),
            tr(ERRORS.get(reason, ERRORS["read"])),
            parent=self,
        )
        dlg.setTextFormat(Qt.PlainText)
        if path:
            dlg.setInformativeText(
                path + ("\n\n" + tr("上级仓库") + "  " + parent if parent else "")
            )
        dismiss = dlg.addButton(
            tr("取消") if parent else tr("确定"), QMessageBox.RejectRole
        )
        dlg.setDefaultButton(dismiss)
        accept = (
            dlg.addButton(tr("打开上级仓库"), QMessageBox.AcceptRole)
            if parent
            else None
        )
        self.warning = dlg

        def done():
            self.warning = None
            if not self.reader.stopped:
                if accept and dlg.clickedButton() == accept:
                    self.open_path(parent)
                else:
                    self.path.setFocus()
            dlg.deleteLater()

        dlg.finished.connect(done)
        dlg.open()

    def open_path(self, path=None):
        self.folders.cancel()
        if path is None:
            path = self.path.currentText().strip()
        if not path or len(path) > 4096 or any(c in path for c in "\r\n\0"):
            self.show_error("invalid", "")
            return
        self.path.setEditText(path)
        self.load(path, "", 0, reset=True)

    def reload(self):
        if self.info:
            self.load(self.info["root"], self.branch, 0, reset=True, refresh=True)

    def change_branch(self):
        if self.info and not self.loading:
            self.load(self.info["root"], self.branches.currentData(), 0)

    def move(self, direction):
        if (
            self.loading
            or not self.info
            or (direction > 0 and not self.more)
            or (direction < 0 and not self.skip)
        ):
            return
        self.load(self.info["root"], self.branch, self.skip + direction * PAGE)

    def load(self, path, branch, skip, reset=False, refresh=False, lookup=None):
        if self.dock.busy and self.dock.busy not in ("status", "diff", "staged-diff"):
            return
        self.delay.stop()
        self.loading = True
        self.pathbar.setEnabled(False)
        self.panels.parentWidget().setEnabled(False)
        self.notice("正在读取 Git 历史…")
        request = {
            "path": path,
            "action": "page",
            "branch": branch,
            "skip": skip,
            "exact": True,
        }
        if lookup:
            request["lookup"] = lookup
        if not reset:
            request["stamp"] = self.info["stamp"]

        def received(result):
            self.loading = False
            self.pathbar.setEnabled(True)
            self.panels.parentWidget().setEnabled(True)
            if "error" in result:
                if reset:
                    self.edited(self.path.currentText())
                    self.show_error(result["error"], path, result.get("parent", ""))
                else:
                    message = tr(ERRORS.get(result["error"], ERRORS["read"]))
                    self.notice(tr("失败") + " · " + message)
                    operation_failed(self.owner, self.node, "Git Graph", message)
                if self.info:
                    self.branches.setCurrentIndex(self.branches.findData(self.branch))
                    self.read_selected()
                return
            if reset:
                self.cache.clear()
                self.info = {
                    k: v for k, v in result.items() if k not in ("rows", "more")
                }
                self.labels = badges(self.info)
                self.branch_list()
                self.remember(self.info["root"])
            if reset or self.branch != branch:
                self.boundaries.clear()
                if not refresh:
                    with QSignalBlocker(self.find):
                        self.find.clear()
            self.skip, self.branch, self.more = (
                result.get("skip", skip),
                result.get("branch", branch),
                result["more"],
            )
            self.branches.setCurrentIndex(self.branches.findData(self.branch))
            self.branches.setAccessibleDescription(
                self.branches.currentText().replace("<", "‹")
            )
            self.present(result["rows"])
            self.dock.bind(self.info["root"], refresh=refresh)
            self.controls.sync()
            if refresh:
                self.controls.refreshed()
            if self.branch != branch:
                self.notice("被移除的分支已重置为全部分支。")
            if lookup:
                self.focus_row(result["selected"])
                self.find.setFocus()

        self.reader.request(request, received)

    def branch_list(self):
        with QSignalBlocker(self.branches):
            self.branches.clear()
            self.branches.addItem(tr("全部分支"), "")
            for ref in self.info["refs"]:
                if ref.startswith(("refs/heads/", "refs/remotes/")):
                    self.branches.addItem(ref.split("/", 2)[-1], ref)

    def remember(self, root):
        self.name.setText(posixpath.basename(root.replace("\\", "/")) or root)
        self.name.setAccessibleDescription(root.replace("<", "‹"))
        branch = self.info.get("current", "").removeprefix("refs/heads/")
        short = self.info.get("head", "")[:8]
        if len(branch) > 18:
            branch = branch[:15] + "…"
        self.head.setText((branch + "  ·  " if branch else "") + short if short else "")
        self.head.setVisible(self.width() > 890 and bool(short))
        paths = self.node.server.git_paths
        previous = list(paths)
        paths[:] = [root] + [p for p in paths if p != root][:9]
        with QSignalBlocker(self.path):
            self.path.clear()
            self.path.addItems(paths)
        if paths != previous and self.node.archived:
            self.owner.save()

    def present(self, rows):
        self.notice("" if rows else "此仓库还没有提交。")
        self.panels.parentWidget().show()
        self.empty.parentWidget().hide()
        self.refresh.setEnabled(True)
        self.before.setEnabled(bool(self.skip))
        self.after.setEnabled(self.more)
        self.range.setText(f"{self.skip + 1}–{self.skip + len(rows)}" if rows else "0")
        self.detail.clear()
        self.selected = -1
        self.table.populate(rows, self.labels, self.boundaries.get(self.skip, ()))
        if self.more:
            self.boundaries[self.skip + PAGE] = self.table.history.frontier[:512]
            if len(self.boundaries) > 32:
                self.boundaries.popitem(last=False)
        self.search()
        if rows and self.selected < 0:
            self.table.setCurrentIndex(self.table.history.index(0, 1))

    def search(self):
        q = self.find.text().strip().casefold()
        self.matches = []
        if q:
            for i, (sha, _, author, _, title) in enumerate(self.table.history.rows):
                if any(q in value.casefold() for value in (sha, author, title)):
                    self.matches.append(i)
        across = bool(q and (self.skip or self.more))
        self.prev.setEnabled(bool(self.matches) or across)
        self.next.setEnabled(bool(self.matches) or across)
        self.count.setText(("0" if across else tr("无匹配")) if q else "")
        if self.matches:
            self.focus_row(self.matches[0])

    def focus_row(self, row):
        self.table.setCurrentIndex(self.table.history.index(row, 1))
        self.update_count()

    def step(self, direction):
        if self.loading or not self.find.text().strip():
            return
        i = (
            self.matches.index(self.selected) + direction
            if self.selected in self.matches
            else 0
        )
        if self.matches and (
            0 <= i < len(self.matches) or not (self.skip or self.more)
        ):
            self.focus_row(self.matches[i % len(self.matches)])
        elif self.skip or self.more:
            lookup = [self.find.text().strip(), self.skip + self.selected, direction]
            self.load(self.info["root"], self.branch, self.skip, lookup=lookup)

    def update_count(self):
        if self.matches:
            index = (
                self.matches.index(self.selected) + 1
                if self.selected in self.matches
                else "–"
            )
            self.count.setText(f"{index}/{len(self.matches)}")

    def select(self, index):
        if index.isValid():
            self.reader.discard()
            self.selected = index.row()
            self.update_count()
            self.detail.clear()
            self.delay.start(125)

    def read_selected(self):
        if self.selected >= 0 and not self.reader.stopped:
            self.detail.select(self.table.history.rows[self.selected])

    def request(self, request, callback):
        self.reader.discard()
        key = tuple(request.values())
        if key in self.cache:
            self.cache.move_to_end(key)
            callback(self.cache[key])
            return

        def received(result):
            if "error" in result:
                callback({"error": ERRORS.get(result["error"], ERRORS["read"])})
                return
            self.cache[key] = result
            if len(self.cache) > 8:
                self.cache.popitem(last=False)
            callback(result)

        self.reader.request(dict(request, path=self.info["root"]), received)

    def retranslate(self):
        self.find.setAccessibleDescription(
            tr("输入时定位本页匹配项，按回车或上下箭头跨页查找。")
        )
        if self.branches.count():
            self.branches.setItemText(0, tr("全部分支"))
        self.table.history.headerDataChanged.emit(Qt.Horizontal, 0, 4)
        self.detail.retranslate()
        self.dock.retranslate()

    def reset_layout(self):
        if self.expanded is not None:
            self.toggle_details()
        self.dock.maximize.setChecked(False)
        self.split.setSizes([390, 325])
        self.detail.split.setSizes([260, 690])

    def stop(self):
        self.delay.stop()
        self.folders.stop()
        self.reader.stop()
        self.controls.stop()
        self.dock.stop()
        self.cache.clear()
        if self.directory:
            self.directory.reject()
        if self.warning:
            self.warning.reject()
