"""Repository-scoped panel. Changing the repository revokes writes and closes its PTY."""

import queue
import threading
from pathlib import Path

from PySide6.QtCore import QSignalBlocker, Qt, QTimer
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import (
    QAbstractButton,
    QAbstractItemView,
    QApplication,
    QComboBox,
    QFrame,
    QHeaderView,
    QInputDialog,
    QLineEdit,
    QMenu,
    QPushButton,
    QSizePolicy,
    QSplitter,
    QTabWidget,
    QTreeWidget,
    QTreeWidgetItem,
)
from i18n import tr
from session import background
from ssh_request import run_request
from adaptive import confirm_action, details
from notifications import operation_failed
from visual import BLUE, GRAY, INK, TEAL, RED, button, frame, icon, label, layout, tone
from .detail import DiffView
from .worktree import READ, WRITE

PROGRAM = Path(__file__).with_name("worktree.py").read_text(encoding="utf-8")

NAMES = {
    "stage": "暂存",
    "unstage": "取消暂存",
    "restore": "还原修改",
    "commit": "提交",
    "branch": "新建分支",
    "switch": "切换分支",
    "merge": "合并到当前分支",
    "delete-branch": "删除已合并分支",
    "rename-branch": "重命名分支",
    "tag": "新建标签",
    "delete-tag": "删除标签",
    "stash": "储藏更改",
    "apply": "应用储藏",
    "pop": "弹出储藏",
    "drop": "删除储藏",
    "cherry-pick": "拣选提交",
    "revert": "还原本次提交",
    "fetch": "获取",
    "pull": "快进拉取",
    "push": "推送",
    "merge-abort": "取消合并",
    "pick-abort": "取消拣选",
    "revert-abort": "取消还原",
    "diff": "工作区差异",
    "staged-diff": "已暂存的差异",
    "status": "工作区状态",
}


class ReadSwitch(QAbstractButton):
    def __init__(self):
        super().__init__()
        self.setCheckable(True)
        self.setChecked(True)
        self.setFixedSize(40, 26)
        self.setAccessibleName(tr("只读"))
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.StrongFocus)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(tone(BLUE if self.isChecked() else GRAY)))
        if not self.isEnabled():
            p.setOpacity(0.45)
        p.drawRoundedRect(1, 2, 38, 22, 11, 11)
        p.setBrush(QColor("#ffffff"))
        p.drawEllipse(20 if self.isChecked() else 4, 5, 16, 16)
        if self.hasFocus():
            p.setPen(QColor(tone(BLUE)))
            p.setBrush(Qt.NoBrush)
            p.drawRoundedRect(0, 0, 39, 25, 12, 12)
        p.end()


def grid(parent, cols):
    t = QTreeWidget()
    t.setHeaderLabels(cols)
    t.setRootIsDecorated(False)
    t.setAlternatingRowColors(True)
    t.setUniformRowHeights(True)
    t.setSelectionMode(QAbstractItemView.ExtendedSelection)
    t.header().setStretchLastSection(True)
    t.header().setSectionResizeMode(0, QHeaderView.Fixed)
    t.setColumnWidth(0, 72)
    parent.addWidget(t)
    return t


class Workbench(QFrame):
    def __init__(self, graph, pathbar):
        super().__init__()
        self.graph = graph
        self.root = self.permission_root = None
        self.shell = None
        self.snapshot = {}
        self.busy = None
        self.pending = None
        self.invalid = False
        self.generation = graph.node.generation
        self.cancel = None
        self.thread_results = queue.Queue(1)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.poll)
        self.switch = ReadSwitch()
        label(pathbar, tr("只读"), 13, INK, 550)
        pathbar.addWidget(self.switch)
        self.switch.clicked.connect(self.toggle)
        self.switch.setEnabled(False)
        box = layout(self, True, gap=4)
        self.tabs = QTabWidget()
        self.tabs.setDocumentMode(True)
        self.maximize = QPushButton()
        self.maximize.setObjectName("icon")
        self.maximize.setCheckable(True)
        self.maximize.setAccessibleName(tr("切换面板大小"))
        self.maximize.setIcon(icon("up"))
        self.maximize.setFixedWidth(36)
        self.maximize.toggled.connect(self.expand)
        self.tabs.setCornerWidget(self.maximize, Qt.TopRightCorner)
        self.tabs.setObjectName("gitDock")
        self.tabs.setStyleSheet(
            "QTabWidget#gitDock::pane{border:0;} QTabBar::tab{padding:7px 12px;border-bottom:2px solid transparent;} QTabBar::tab:selected{color:"
            + tone(BLUE)
            + ";border-color:"
            + tone(BLUE)
            + ";font-weight:600;}"
        )
        box.addWidget(self.tabs, 1)
        self.tabs.addTab(graph.detail, tr("提交详情"))
        work = self.tab(tr("工作区"))
        line = frame(work, gap=4)
        self.stage = button(line, tr("暂存"), lambda: self.change("stage"))
        self.unstage = button(line, tr("取消暂存"), lambda: self.change("unstage"))
        self.message = QLineEdit()
        self.message.setPlaceholderText(tr("提交说明"))
        self.message.setMaxLength(4096)
        line.addWidget(self.message, 1)
        self.commit = button(
            line, tr("提交"), lambda: self.change("commit"), "primary", "git"
        )
        self.file_more = button(
            line, "", self.file_menu, "icon", "more", tr("更多操作")
        )
        button(line, "", self.refresh, "icon", "refresh", tr("刷新"))
        split = QSplitter(Qt.Horizontal)
        self.files = grid(split, [tr("状态"), tr("文件")])
        self.files.setColumnWidth(0, 88)
        self.patch = DiffView()
        split.addWidget(self.patch)
        split.setSizes([255, 605])
        work.addWidget(split, 1)
        self.files.itemSelectionChanged.connect(self.preview)
        refs = self.tab(tr("分支与标签"))
        left = frame(refs, gap=4)
        self.remote = QComboBox()
        self.remote.setProperty("verbatim", True)
        self.remote.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.remote.setMinimumWidth(80)
        left.addWidget(self.remote, 1)
        self.net = [
            button(left, tr(NAMES[k]), lambda k=k: self.change(k))
            for k in ("fetch", "pull", "push")
        ]
        self.create = button(left, tr("新建"), self.create_menu, "", "add")
        self.more = button(left, tr("操作"), self.ref_menu, "", "more")
        button(left, "", self.refresh, "icon", "refresh", tr("刷新"))
        self.refs = grid(refs, [tr("类型"), tr("分支与标签")])
        self.refs.setSelectionMode(QAbstractItemView.SingleSelection)
        self.refs.setColumnWidth(0, 108)
        self.refs.itemSelectionChanged.connect(self.enable)
        self.console = self.tab(tr("终端"), card=False)
        self.tabs.currentChanged.connect(self.tab_changed)
        self.tabs.setTabEnabled(3, False)
        notice = frame(box)
        self.note = label(notice, "", 12, GRAY, 400, 1)
        self.explain = button(notice, tr("详情"), self.show_error, "link")
        self.explain.hide()
        self.notice = ""
        self.message.textChanged.connect(self.enable)
        self.graph.table.setContextMenuPolicy(Qt.CustomContextMenu)
        self.graph.table.customContextMenuRequested.connect(self.context)
        self.enable()

    def tighten(self, short):
        if getattr(self, "short", None) == short:
            return
        self.short = short
        for i in (1, 2):
            inner = self.tabs.widget(i).layout()
            inner.setContentsMargins(9, 4 if short else 10, 9, 4 if short else 10)
        for table in (
            self.graph.detail.tree,
            self.graph.detail.diff,
            self.files,
            self.patch,
            self.refs,
        ):
            table.setMinimumHeight(50 if short else 69)
        self.graph.detail.layout().setContentsMargins(
            10, 3 if short else 6, 10, 4 if short else 9
        )
        self.tabs.tabBar().setMaximumHeight(31 if short else 16777215)
        self.layout().setSpacing(2 if short else 4)

    def expand(self, expanded):
        if expanded and self.graph.expanded is not None:
            self.graph.toggle_details()
        self.graph.split.widget(0).setVisible(not expanded)
        self.maximize.setIcon(icon("down" if expanded else "up"))

    def retranslate(self):
        self.switch.setAccessibleName(tr("只读"))
        self.maximize.setAccessibleName(tr("切换面板大小"))
        for i, name in enumerate(("提交详情", "工作区", "分支与标签", "终端")):
            suffix = (
                "  " + str(self.snapshot["total"]) if i == 1 and self.snapshot else ""
            )
            self.tabs.setTabText(i, tr(name) + suffix)
        for i in range(self.files.topLevelItemCount()):
            item = self.files.topLevelItem(i)
            kind, _, flag = item.data(0, Qt.UserRole)
            item.setText(0, self.file_status(kind, flag))
        for i in range(self.refs.topLevelItemCount()):
            item = self.refs.topLevelItem(i)
            row = item.data(0, Qt.UserRole)
            item.setText(0, self.ref_type(row.get("ref", "")))

    @staticmethod
    def file_status(kind, flag):
        text = (
            tr("已暂存")
            if kind == "unstage"
            else tr("未跟踪")
            if flag == "?"
            else tr("未暂存")
        )
        return flag + "  " + text

    @staticmethod
    def ref_type(ref):
        if not ref:
            return tr("储藏")
        return (
            tr("本地")
            if ref.startswith("refs/heads/")
            else tr("标签")
            if ref.startswith("refs/tags/")
            else tr("远端")
        )

    def tab(self, caption, card=True):
        f = QFrame()
        if card:
            f.setObjectName("card")
        self.tabs.addTab(f, caption)
        return layout(f, True, 10 if card else 0, 6)

    @property
    def writable(self):
        return (
            not self.invalid
            and self.root is not None
            and self.permission_root == self.root
            and not self.switch.isChecked()
            and self.graph.node.active
            and self.generation == self.graph.node.generation
            and self.graph.info
            and self.graph.info["root"] == self.root
            and self.graph.refresh.isEnabled()
        )

    def feedback(self, text="", bad=False, info=""):
        self.notice = info
        self.note.setText(
            text
            or (
                tr("只读 · 关闭只读后可操作仓库并使用终端")
                if not self.writable
                else tr("可写 · 仅当前仓库")
            )
        )
        self.note.setStyleSheet(
            "font-size:12px;color:" + tone(RED if bad else TEAL if text else GRAY) + ";"
        )
        self.explain.setVisible(bool(info))

    def show_error(self):
        details(self, "Git", self.notice)

    def bind(self, root, refresh=False):
        if root != self.root:
            self.lock()
            self.maximize.setChecked(False)
            self.root = root
            self.message.clear()
            self.files.clear()
            self.patch.clear()
            self.refs.clear()
            self.snapshot = {}
            self.tabs.setCurrentIndex(0)
            self.feedback()
        self.enable()
        if (
            root
            and (self.tabs.currentIndex() in (1, 2) or self.writable)
            and (refresh or not self.snapshot)
        ):
            self.refresh()

    def toggle(self):
        requested = self.root
        if self.switch.isChecked():
            self.lock()
        elif not self.root or not confirm_action(
            self,
            tr("允许更改仓库？"),
            self.graph.node.server.display
            + "\n"
            + self.root
            + "\n\n"
            + tr(
                "仅对当前仓库开启写操作。Git 可能运行仓库配置的钩子，终端拥有当前 SSH 用户的权限。请先确认仓库可信。"
            ),
            tr("允许更改"),
        ):
            self.lock()
        elif (
            not self.graph.refresh.isEnabled()
            or not requested
            or self.root != requested
            or self.switch.isChecked()
            or self.graph.node.generation != self.generation
        ):
            self.lock()
        else:
            self.permission_root = requested
        self.enable()
        self.feedback()
        if self.writable and not self.snapshot:
            self.refresh()

    def close_terminal(self):
        if self.shell:
            shell, self.shell = self.shell, None
            shell.stop()
            self.console.removeWidget(shell)
            shell.hide()
            shell.deleteLater()

    def lock(self):
        self.permission_root = None
        self.switch.setChecked(True)
        self.tabs.setTabEnabled(3, False)
        self.close_terminal()
        if self.cancel and self.busy not in WRITE:
            self.cancel.set()
        self.pending = None
        self.enable()

    def enable(self):
        ready = bool(self.writable and not self.busy and self.snapshot)
        self.switch.setEnabled(
            bool(self.root and self.busy not in WRITE and not self.invalid)
        )
        self.tabs.setTabEnabled(3, bool(self.writable))
        rows = self.files.selectedItems()
        which = [x.data(0, Qt.UserRole)[0] for x in rows]
        self.stage.setEnabled(ready and bool(rows) and all(k == "stage" for k in which))
        self.unstage.setEnabled(
            ready and bool(rows) and all(k == "unstage" for k in which)
        )
        self.message.setReadOnly(not self.writable)
        self.commit.setEnabled(
            ready
            and bool(self.message.text().strip())
            and any(c[0] not in "? " for c, p in self.snapshot["files"])
        )
        self.file_more.setEnabled(ready)
        self.create.setEnabled(ready)
        self.more.setEnabled(ready and bool(self.refs.currentItem()))
        for b in self.net:
            b.setEnabled(ready and self.remote.count() > 0)

    def tab_changed(self, index):
        if index == 3 and self.writable and not self.shell:
            from shell_view import ShellView

            self.shell = ShellView(self.graph.reader.transport, git_directory=self.root)
            self.console.addWidget(self.shell, 1)
        if index in (1, 2) and self.root:
            self.refresh()

    def refresh(self):
        self.run("status", {})

    def run(self, action, params):
        if (
            self.invalid
            or not self.root
            or not self.graph.node.active
            or self.graph.node.generation != self.generation
            or not self.graph.refresh.isEnabled()
        ):
            return
        if action not in READ and (action not in WRITE or not self.writable):
            return
        if self.busy:
            if action in READ and self.busy not in WRITE:
                self.pending = (action, params)
                if self.busy != "status":
                    self.cancel.set()
            return
        self.busy = action
        self.cancel = cancel = threading.Event()
        req = dict(
            path=self.root, action=action, writable=bool(self.writable), **params
        )
        output = self.thread_results
        transport = self.graph.reader.transport
        if action in WRITE:
            self.graph.pathbar.setEnabled(False)
            self.feedback(tr(NAMES[action]) + " · " + tr("正在处理…"))
        self.enable()

        def execute():
            try:
                value = run_request(
                    transport, PROGRAM, req, cancelled=cancel, timeout=55
                )
                output.put((req["path"], value, None))
            except Exception as exc:
                output.put((req["path"], None, str(exc)[:2000] or tr("请求失败")))

        background(execute)
        self.timer.start(50)

    def poll(self):
        if self.thread_results.empty():
            return
        root, result, error = self.thread_results.get()
        self.timer.stop()
        action, self.busy = self.busy, None
        pending, self.pending = self.pending, None
        aborted = self.cancel.is_set()
        self.cancel = None
        if action in WRITE:
            self.graph.pathbar.setEnabled(True)
        if self.invalid:
            return
        if (
            root == self.root
            and not aborted
            and self.generation == self.graph.node.generation
        ):
            if error:
                text = tr(NAMES[action]) + " · " + tr("失败")
                self.feedback(
                    text + " · " + tr(error.splitlines()[0])[:95], True, tr(error)
                )
                operation_failed(
                    self.graph.owner,
                    self.graph.node,
                    "Git · " + tr(NAMES[action]),
                    tr("请在操作页面查看详情"),
                )
                if action in WRITE:
                    self.snapshot = {}
                    self.graph.reload()
            elif action == "status":
                self.populate(result)
            elif action in READ:
                self.patch.set_rows(result["diff"].splitlines()[:3500])
            else:
                if action == "commit":
                    self.message.clear()
                self.snapshot = {}
                self.feedback(
                    tr(NAMES[action]) + " · " + tr("成功"),
                    info=result.get("message", ""),
                )
                self.graph.reload()
        self.enable()
        if pending and self.root:
            self.run(*pending)

    def populate(self, result):
        self.snapshot = result
        remote = self.remote.currentText()
        self.remote.clear()
        self.remote.addItems(result["remotes"])
        if remote or "origin" in result["remotes"]:
            self.remote.setCurrentText(remote or "origin")
        count = 0
        with QSignalBlocker(self.files):
            self.files.clear()
            for code, path in result["files"]:
                for kind, flag in (("unstage", code[0]), ("stage", code[1])):
                    if flag == " " or flag == "?" and kind == "unstage":
                        continue
                    item = QTreeWidgetItem(
                        self.files, [self.file_status(kind, flag), path]
                    )
                    item.setData(0, Qt.UserRole, (kind, path, flag))
                    item.setForeground(
                        0, QColor(tone(TEAL if kind == "unstage" else BLUE))
                    )
                    count += 1
        self.tabs.setTabText(1, tr("工作区") + "  " + str(result["total"]))
        self.patch.set_rows([tr("选择文件查看差异") if count else tr("工作区干净")])
        with QSignalBlocker(self.refs):
            self.refs.clear()
            for sha, ref in result["refs"]:
                typ = self.ref_type(ref)
                name = ref.split("/", 2)[2]
                current = ref == "refs/heads/" + result["branch"]
                item = QTreeWidgetItem(
                    self.refs,
                    [typ, ("●  " if current else "") + name + "     " + sha[:9]],
                )
                item.setData(0, Qt.UserRole, dict(ref=ref, name=name, sha=sha))
                if current:
                    item.setForeground(1, QColor(tone(TEAL)))
            for i, stash in enumerate(result["stashes"]):
                item = QTreeWidgetItem(
                    self.refs, [tr("储藏"), "stash@{%d}    " % i + stash[41:]]
                )
                item.setData(0, Qt.UserRole, dict(stash=i))
        if len(result["files"]) < result["total"]:
            self.feedback(tr("仅显示前 2000 个更改文件"))
        self.enable()

    def preview(self):
        self.enable()
        items = self.files.selectedItems()
        self.patch.set_rows([])
        if len(items) == 1:
            method, path, flag = items[0].data(0, Qt.UserRole)
            self.run(
                "diff" if method == "stage" else "staged-diff",
                dict(paths=[path], untracked=flag == "?"),
            )

    def context(self, point):
        idx = self.graph.table.indexAt(point)
        if not idx.isValid():
            return
        self.graph.table.setCurrentIndex(idx)
        oid = self.graph.table.history.rows[idx.row()][0]
        menu = QMenu(self)
        menu.addAction(
            tr("复制完整哈希"), lambda: QApplication.clipboard().setText(oid)
        )
        menu.addAction(tr("提交详情"), lambda: self.tabs.setCurrentIndex(0))
        menu.addSeparator()
        for key in ("branch", "tag", "cherry-pick", "revert"):
            menu.addAction(
                tr(NAMES[key]), lambda checked=False, k=key: self.change(k, oid=oid)
            ).setEnabled(bool(self.writable and not self.busy and self.snapshot))
        menu.exec(self.graph.table.viewport().mapToGlobal(point))
        menu.deleteLater()

    def options(self, anchor, keys, params):
        menu = QMenu(self)
        for key in keys:
            menu.addAction(
                tr(NAMES[key]), lambda checked=False, k=key: self.change(k, **params)
            )
        menu.exec(anchor.mapToGlobal(anchor.rect().bottomLeft()))
        menu.deleteLater()

    def file_menu(self):
        self.options(
            self.file_more,
            ["restore", "stash", "merge-abort", "pick-abort", "revert-abort"],
            {},
        )

    def create_menu(self):
        self.options(self.create, ["branch", "tag", "stash"], {})

    def ref_menu(self):
        row = self.refs.currentItem()
        if not row:
            return
        data = row.data(0, Qt.UserRole)
        if "stash" in data:
            self.options(self.more, ["apply", "pop", "drop"], data)
        elif data["ref"].startswith("refs/heads/"):
            self.options(
                self.more,
                ["switch", "merge", "rename-branch", "delete-branch"],
                dict(name=data["name"]),
            )
        elif data["ref"].startswith("refs/tags/"):
            self.options(self.more, ["delete-tag"], dict(name=data["name"]))
        else:
            self.options(self.more, ["branch", "tag"], dict(oid=data["sha"]))

    def change(self, action, **params):
        if not self.writable or not self.snapshot or self.busy or action not in WRITE:
            return
        root = self.root
        params["stamp"] = self.snapshot["stamp"]
        title = tr(NAMES[action])
        if action in ("stage", "unstage", "restore"):
            rows = [it.data(0, Qt.UserRole) for it in self.files.selectedItems()]
            if (
                not rows
                or len(rows) > 256
                or (
                    action == "restore"
                    and any(k != "stage" or f not in "MD" for k, p, f in rows)
                )
            ):
                self.feedback(tr("请选中 1 到 256 个匹配的文件"), True)
                return
            params["paths"] = [p for k, p, f in rows]
        if action == "commit":
            params["message"] = self.message.text()
        if action in ("tag", "branch", "rename-branch", "stash"):
            text, ok = QInputDialog.getText(
                self, title, tr("说明") if action == "stash" else tr("名称")
            )
            if not ok or (not text.strip() and action != "stash"):
                return
            params[{"rename-branch": "new", "stash": "message"}.get(action, "name")] = (
                text.strip()
            )
        if action in ("fetch", "pull", "push"):
            params["remote"] = self.remote.currentText()
        if action not in ("stage", "unstage"):
            context = (
                self.graph.node.server.display
                + "\n"
                + root
                + "\n"
                + (self.snapshot.get("branch") or "HEAD")
            )
            context += (
                "\n\n"
                + title
                + "   "
                + "  ".join(
                    str(v) for k, v in params.items() if k not in ("stamp", "paths")
                )
            )
            if action == "commit":
                context += (
                    "\n\n"
                    + "\n".join(
                        p for c, p in self.snapshot["files"] if c[0] not in " ?"
                    )[:6000]
                )
            if "paths" in params:
                context += "\n" + "\n".join(params["paths"])[:6000]
            if action in (
                "restore",
                "drop",
                "delete-tag",
                "merge-abort",
                "pick-abort",
                "revert-abort",
            ):
                context += "\n\n" + tr("此操作可能丢失更改，确认继续？")
            if action in ("push", "pull"):
                context += "\n" + tr("目标为同名分支")
            if not confirm_action(self, title, context, title):
                return
        if root == self.root and self.writable:
            self.run(action, params)

    def stop(self):
        self.invalid = True
        self.lock()
        self.timer.stop()
        self.snapshot.clear()
        self.message.clear()
