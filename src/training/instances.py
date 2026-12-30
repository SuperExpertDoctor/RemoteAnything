"""Multi-instance control surface. SSH work stays in the fleet worker."""

import hashlib
import json
import time

from PySide6.QtCore import Qt, QTimer, QSignalBlocker
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDialog,
    QFrame,
    QScrollArea,
    QHeaderView,
    QMessageBox,
    QLineEdit,
    QSizePolicy,
    QTableWidget,
    QTableWidgetItem,
)
from shiboken6 import isValid

from board_view import show_board
from feedback import BusyRing
from fleet import stop_instance
from i18n import tr
from session import background
from visual import (
    BLUE,
    GRAY,
    INK,
    RED,
    TEAL,
    FittedName,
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
from . import cache
from .filters import check_style
from .notebook import Notebook, native, ready, tab_strip
from .instance_detail import show_detail, mode_name, runtime_for


def key(n, j):
    if j.board.mode == "launch":
        return cache.key(n, j)
    return f"{cache.key(n, j)}-{j.board.remote}-{j.board.name}"


def scope(node):
    if not node:
        return "fleet"
    s = node.server
    return hashlib.sha256(
        json.dumps([s.host.lower(), s.ssh, s.user]).encode()
    ).hexdigest()


def stamp(ts):
    return time.strftime("%Y-%m-%d  %H:%M", time.localtime(ts)) if ts else "—"


def cell(row, width, vertical=True, gap=3):
    col = frame(row, vertical=vertical, gap=gap, stretch=0 if width else 1)
    if width:
        col.parentWidget().setFixedWidth(width)
    return col


def check(row, title):
    box = QCheckBox()
    box.setAccessibleName(title)
    box.setStyleSheet(check_style("QCheckBox"))
    box.setFixedWidth(19)
    row.addWidget(box)
    return box


class Instances:
    def __init__(self, studio):
        self.s = studio
        self.w = studio.w
        self.scope = None
        self.query = self.status = ""
        self.reset()

    def reset(self):
        self.rows = {}
        self.timers = {}
        self.jobs = []
        self.search = self.focus = self.detail = self.scroll = None
        self.book = self.total = self.all = self.empty = self.start_btn = (
            self.stop_btn
        ) = self.compare_btn = None
        self.lookup = {}
        self.buttons = {}

    def bind(self, jobs):
        self.jobs = jobs
        sid = scope(self.w.filter)
        if sid != self.scope:
            self.scope = sid
            self.query = self.status = ""
        self.lookup = {key(n, j): (n, j) for n, j in jobs}
        owner = self.w.filter or self.s
        if not hasattr(owner, "notebook"):
            owner.notebook = Notebook()
        self.book = owner.notebook
        self.book.prune(self.lookup)
        self.picked = (
            set(self.book.current[1])
            if self.book.current
            else self.read_selection(jobs)
        )
        self.prefix = "multi/" + sid + "/"
        return self.prefix

    def read_selection(self, jobs):
        try:
            saved = json.loads(
                self.s.prefs.value("multi/" + self.scope + "/selected", "null")
            )
        except (TypeError, ValueError):
            saved = None
        available = [key(n, j) for n, j in jobs]
        return (
            set(k for k in available if k in saved)
            if isinstance(saved, list)
            else set(available[:8])
        )

    def save(self):
        self.s.prefs.setValue(self.prefix + "selected", json.dumps(sorted(self.picked)))

    def selected(self):
        return [(n, j) for n, j in self.jobs if key(n, j) in self.picked]

    def locate(self, n, j, render=True):
        if self.w.filter is not n:
            self.w.activate(n, 1)
        self.s.selected[self.w.filter] = j
        base = "multi/" + scope(self.w.filter) + "/"
        owner = self.w.filter or self.s
        if hasattr(owner, "notebook"):
            owner.notebook.current = None
        self.s.prefs.setValue(base + "selected", json.dumps([key(n, j)]))
        self.query = self.status = ""
        if render:
            self.w.render(False)
            self.reveal(j)

    def reveal(self, j):
        if j in self.rows:
            widget = self.rows[j][0]
            QTimer.singleShot(
                0,
                widget,
                lambda scroll=self.scroll: scroll.ensureWidgetVisible(widget, 0, 0),
            )

    def toggle(self, n, j, on, board=False):
        k = key(n, j)
        if on and board and len(self.picked) >= 8:
            QMessageBox.information(
                self.w, "TensorBoard", tr("一次最多对比 8 个日志目录。")
            )
            QTimer.singleShot(0, self.w, self.w.render)
            return
        if on:
            self.picked.add(k)
        else:
            self.picked.discard(k)
        if board:
            if self.picked:
                self.open_board(self.selected())
            else:
                self.show_tab(None)
        else:
            self.save()
            self.sync()

    def compare(self):
        chosen = self.selected()
        if len(chosen) < 2 or not all(native(j) for n, j in chosen):
            return
        if len(chosen) > 8:
            QMessageBox.information(
                self.w, "TensorBoard", tr("一次最多对比 8 个日志目录。")
            )
            return
        self.open_board(chosen)

    def open_board(self, chosen):
        if (
            not chosen
            or not self.book
            or not all(native(j) and (n, j) in self.jobs for n, j in chosen)
        ):
            return
        prior = self.s.selected.get(self.w.filter)
        primary = next(((n, j) for n, j in chosen if j is prior), chosen[0])
        self.s.selected[self.w.filter] = primary[1]
        self.book.open([key(n, j) for n, j in chosen], primary=key(*primary))
        now = time.time()
        for n, j in chosen:
            j.board.last_open = now
        self.w.store_profiles()
        self.w.render(False)

    def show_tab(self, token):
        if (
            self.book
            and self.book.current != token
            and (token is None or token in self.book.entries)
        ):
            self.book.current = token
            self.w.render(False)

    def close_tab(self, token):
        if self.book and token in self.book.entries:
            self.book.close(token)
            self.w.render(False)

    def open_web(self, j):
        pair = next(((n, job) for n, job in self.jobs if job is j), None)
        if not pair or not ready(j):
            return
        self.book.open([key(*pair)], browser=True)
        self.w.render(False)

    def discover(self, n, force=False):
        if n.active and hasattr(n.conn, "discover"):
            n.conn.discover(
                [
                    j.board.logdir
                    for j in n.jobs
                    if j.board.mode == "launch"
                    and (j.recovery or j.board.runtime == "tmux")
                    and not j.worker
                    and j.state != "停止中"
                ],
                force,
            )

    def tick(self):
        for n in self.w.nodes:
            self.discover(n)
        for job, clock in self.timers.items():
            if isValid(clock):
                seconds = max(0, int(time.monotonic() - job.since))
                clock.setText(
                    f"{seconds // 3600:02d}:{seconds // 60 % 60:02d}:{seconds % 60:02d}"
                )

    def refresh(self):
        for n in self.w.visible():
            self.discover(n, True)

    def stop(self, n, j):
        if not j.recovery:
            self.w.toggle_job(n, j, render=False)
            return
        if not n.active:
            return
        trp, owner, generation, info, path = (
            n.conn.transport,
            self.w.tb_owner,
            n.generation,
            j.recovery,
            j.board.logdir,
        )
        j.state = "停止中"
        n.resume.discard(j)

        def run():
            try:
                error = (
                    ""
                    if stop_instance(trp, path, owner, info)
                    else tr("实例身份已变化，请重新检测。")
                )
            except Exception as exc:
                error = str(exc)[:250]
            self.w.q.put((n, generation, None, "remote_stopped", (j, error)))

        background(run)

    def batch(self, start, targets=None):
        targets = self.selected() if targets is None else targets
        if start:
            for n in dict.fromkeys(n for n, j in targets):
                pending = [
                    j for node, j in targets if node is n and self.can_start(n, j)
                ]
                if pending:
                    self.w.connect_node(n, pending, render=False)
        else:
            active = [(n, j) for n, j in targets if self.can_stop(n, j)]
            if not active or not self.w.ask(
                tr(
                    "停止所选的 {0} 个服务及转发？不会停止训练、删除日志或关闭外部进程。"
                ).format(len(active))
            ):
                return
            for n, j in active:
                if j in n.jobs and self.can_stop(n, j):
                    self.stop(n, j)
        self.w.render()

    @staticmethod
    def can_start(n, j):
        return (
            not j.worker
            and j not in n.waiting
            and j.state != "停止中"
            and j not in n.resume
        )

    @staticmethod
    def can_stop(n, j):
        return j.state != "停止中" and bool(
            j.worker or j.recovery or j in n.waiting or j in n.resume
        )

    def diagnose(self, n, j):
        if (
            self.w.closing
            or not self.w.isVisible()
            or self.w.isMinimized()
            or j not in n.jobs
            or not n.active
            or j.worker
            or j.recovery
            or not j.error
        ):
            return
        b = j.board
        if b.good_env and (b.env, b.conda) != (b.good_env, b.good_conda):
            if self.w.ask(
                tr(
                    "当前环境缺少 TensorBoard。切换到上次成功的环境 {0} 并重试？"
                ).format(b.good_env)
            ):
                b.env, b.conda = b.good_env, b.good_conda
                self.w.save()
                self.w.connect_node(n, [j])

    def tabs(self):
        return tab_strip(self)

    def display(self):
        w = self.w
        self.wide = not self.s.compact
        self.focus = None
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.scroll.setAccessibleName(tr("实例管理"))
        card = frame(w.stack, "card", True, 0, 0, 4)
        bar = frame(card, pad=(12, 10, 14, 10), gap=4)
        self.buttons = {}
        states = ["", "运行中", "待恢复", "待选择", "待核实", "已停止", "失败"]
        for state in states:
            count = sum(not state or j.state == state for n, j in self.jobs)
            if not count and state and state != self.status:
                continue
            text = tr(state or "全部实例") + "  " + str(count)
            b = button(bar, text, lambda k=state: self.filter(k), "link")
            b.setCheckable(True)
            b.setStyleSheet(
                "QPushButton#link{padding:0 8px;min-height:30px;color:"
                + tone(GRAY)
                + ";}"
                "QPushButton#link:hover{background:rgba(75,116,255,0.08);}"
                "QPushButton#link:checked{color:" + tone(BLUE) + ";font-weight:600;"
                "background:rgba(75,116,255,0.12);border-radius:7px;}"
            )
            self.buttons[state] = b
        bar.addStretch()
        self.search = QLineEdit(self.query)
        self.search.setClearButtonEnabled(True)
        self.search.setMinimumWidth(88)
        self.search.setMaximumWidth(255)
        self.search.setPlaceholderText(tr("搜索任务、目录或端口"))
        self.search.setAccessibleName(self.search.placeholderText())
        self.search.addAction(icon("search", GRAY), QLineEdit.LeadingPosition)
        self.search.textChanged.connect(self.search_for)
        bar.addWidget(self.search, 1)
        button(bar, "", self.refresh, "icon", "refresh", tr("重新检测"))
        head = frame(card, "instanceHead", pad=(16, 9, 16, 9), gap=9)
        head.parentWidget().setStyleSheet(
            "QFrame#instanceHead{background:rgba(107,143,201,0.09);}"
        )
        self.all = check(head, tr("全选"))
        self.all.clicked.connect(self.pick_visible)
        # Reserve three compact icon buttons and one full action. "Stop
        # tunnel" is longer than "Stop" and must stay distinguishable.
        action_width = max(
            self.search.fontMetrics().horizontalAdvance(tr(name))
            for name in ("停止转发", "恢复连接", "重新检测", "启动", "取消")
        )
        self.actions = max(200, 152 + action_width) if self.wide else 128
        self.ports = 158 if self.wide else 115
        self.states = 110 if self.wide else 82
        self.modes = 145 if self.wide else 0
        label(head, tr("实验名称"), 12, GRAY, 600, 1)
        if self.modes:
            label(cell(head, self.modes), tr("启动方式"), 12, GRAY, 600)
        label(cell(head, self.ports), tr("远端 → 本地"), 12, GRAY, 600)
        label(cell(head, self.states), tr("服务状态"), 12, GRAY, 600)
        label(cell(head, self.actions), tr("操作"), 12, GRAY, 600).setAlignment(
            Qt.AlignRight | Qt.AlignVCenter
        )
        body = QFrame()
        rows = layout(body, True, gap=0)
        self.scroll.setWidget(body)
        body.setAutoFillBackground(False)
        card.addWidget(self.scroll, 1)
        for i, (n, j) in enumerate(self.jobs):
            self.row(rows, i, n, j)
        self.empty = label(rows, tr("没有匹配的实例"), 14, GRAY)
        self.empty.setAlignment(Qt.AlignCenter)
        line(card)
        foot = frame(card, pad=(16, 10, 14, 10), gap=6)
        self.total = label(foot, "", 13, INK, 500, 1)
        button(
            foot,
            "" if not self.wide else tr("清除选择"),
            self.clear,
            "link",
            "closeNotice",
            tr("清除选择"),
        )
        self.start_btn = button(
            foot,
            tr("批量启动") if not self.s.narrow else "",
            lambda: self.batch(True),
            "",
            "play",
            tr("批量启动"),
        )
        self.stop_btn = button(
            foot,
            tr("批量停止") if not self.s.narrow else "",
            lambda: self.batch(False),
            "",
            "pause",
            tr("批量停止"),
        )
        self.compare_btn = button(
            foot, tr("对比选中实验"), self.compare, "primary", "chart"
        )
        self.archive_btn = button(foot, tr("批量归档") if self.wide else "",
            lambda: w.archive_experiments(self.selected()), "", "archive", tr("批量归档"))
        self.detail = frame(w.stack, "card", True, (18, 12, 18, 16), 10, 3)
        self.filter(self.status)
        if self.focus:
            self.reveal(self.focus)
        self.tick()
        w.hint.setText(tr("点击实验名称查看详情，勾选多个实验可批量操作。"))

    def search_for(self, text):
        self.query = text
        self.sync()

    def filter(self, state):
        self.status = state
        for k, b in self.buttons.items():
            b.setChecked(k == state)
        self.sync()

    def clear(self):
        self.picked.clear()
        self.save()
        self.sync()

    def pick_visible(self):
        if self.visible_keys <= self.picked:
            self.picked -= self.visible_keys
        else:
            self.picked |= self.visible_keys
        self.save()
        self.sync()

    def sync(self):
        self.visible_keys = set()
        visible = []
        query = self.query.strip().casefold()
        for j, (container, box, k, search) in self.rows.items():
            shown = (not self.status or j.state == self.status) and query in search
            container.setVisible(shown)
            if shown:
                self.visible_keys.add(k)
                visible.append(j)
            with QSignalBlocker(box):
                box.setChecked(k in self.picked)
        self.all.setEnabled(bool(visible))
        self.all.setChecked(bool(visible) and self.visible_keys <= self.picked)
        self.empty.setVisible(not visible)
        self.scroll.setMinimumHeight(max(1, min(2, len(visible))) * 68)
        self.scroll.setMaximumHeight(max(1, len(visible)) * 78 if visible else 16777215)
        self.scroll.parentWidget().setMaximumHeight(
            150 + len(visible) * 78 if visible else 16777215
        )
        self.detail.parentWidget().setVisible(bool(visible))
        chosen = self.selected()
        self.total.setText(tr("已选 {0} 个实验").format(len(chosen)))
        self.archive_btn.setEnabled(bool(chosen) and all(n.active and j.board.mode=="launch" for n,j in chosen))
        self.start_btn.setEnabled(any(self.can_start(n, j) for n, j in chosen))
        self.stop_btn.setEnabled(any(self.can_stop(n, j) for n, j in chosen))
        self.compare_btn.setEnabled(
            len(chosen) >= 2 and all(native(j) for n, j in chosen)
        )
        self.total.parentWidget().setVisible(len(self.jobs) > 1)
        if not visible:
            return
        preferred = self.s.selected.get(self.w.filter)
        if preferred not in visible:
            preferred = next((j for j in visible if j.error), None) or next(
                (j for j in visible if self.rows[j][2] in self.picked), visible[0]
            )
        if self.focus is not preferred:
            self.focus_row(preferred, remember=False)

    def focus_row(self, j, remember=True):
        if j not in self.rows:
            return
        if remember:
            self.s.selected[self.w.filter] = j
        if self.focus is j:
            return
        if self.focus in self.rows:
            self.rows[self.focus][0].setStyleSheet(
                "QFrame#instanceRow{border-left:3px solid transparent;}"
            )
        self.focus = j
        self.rows[j][0].setStyleSheet(
            "QFrame#instanceRow {background:rgba(74,114,245,0.075);border-left:3px solid "
            + tone(BLUE)
            + ";}"
        )
        self.rows[j][0].layout().setContentsMargins(0, 0, 0, 0)
        clear(self.detail)
        node = next(n for n, job in self.jobs if job is j)
        show_detail(self, node, j)

    def switchable(self, n, j):
        return (
            j in n.jobs
            and j.board.mode == "launch"
            and runtime_for(j) != "forward"
            and not j.changing
            and not j.restart
            and (
                (self.can_start(n, j) and (not j.recovery or n.active))
                or (n.active and j.worker and j.state == "运行中")
            )
        )

    def change_runtime(self, n, j, mode):
        from dataclasses import replace

        if (
            mode not in ("direct", "tmux")
            or runtime_for(j) == mode
            or not self.switchable(n, j)
        ):
            return
        if j.recovery or j.worker:
            # A modal dialog pumps events. Recheck identity even if the user
            # answered yes: a reconnect or tmux recovery can replace the worker.
            def identity():
                return (
                    n.generation,
                    j.worker,
                    j.recovery,
                    getattr(j.worker, "managed", None),
                    getattr(j.worker, "pid", None),
                    j.state,
                )

            before = identity()
            if (
                not self.w.ask(
                    tr("切换启动方式并重启 TensorBoard？")
                    + "\n"
                    + n.server.display
                    + "\n"
                    + j.board.logdir
                    + "\n\n"
                    + mode_name(runtime_for(j))
                    + "  →  "
                    + mode_name(mode)
                    + "\n"
                    + tr("当前服务和本地访问将短暂中断。训练和日志文件不受影响。")
                )
                or not self.switchable(n, j)
                or identity() != before
            ):
                if not self.w.closing:
                    self.w.render()
                return
            j.restart = replace(j.board, runtime=mode)
            self.stop(n, j)
        else:
            j.board.runtime = mode
            j.error = ""
            j.state = "已停止"
            self.w.store_profiles()
        self.s.selected[self.w.filter] = j
        self.status = ""
        self.w.render()

    def runtime_picker(self, box, n, j):
        mode = runtime_for(j)
        if mode == "forward":
            return label(box, mode_name(mode), 13, INK, 500)
        control = QComboBox()
        control.setObjectName("instanceRuntime")
        control.setAccessibleName(tr("启动方式") + " · " + j.board.name)
        control.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        for value in ("tmux", "direct"):
            control.addItem(mode_name(value), value)
        control.setCurrentIndex(control.findData(mode))
        control.setEnabled(bool(self.switchable(n, j)))

        def choose(i):
            # Keep showing the actual runtime until the change is confirmed.
            target = control.itemData(i)
            control.setCurrentIndex(control.findData(runtime_for(j)))
            self.change_runtime(n, j, target)

        control.activated.connect(choose)
        box.addWidget(control)

    def run_action(self, n, j, start):
        self.s.selected[self.w.filter] = j
        if self.status:
            self.status = ""
        if start:
            if self.can_start(n, j):
                self.batch(True, [(n, j)])
        elif self.can_stop(n, j):
            self.w.toggle_job(n, j)

    def row(self, card, i, n, j):
        b = j.board
        ready = j.state == "运行中" and j.worker
        cfg = j.worker.cfg if ready else b
        remote = (j.recovery or {}).get("port") or cfg.remote
        local = cfg.local
        section = frame(card, "instanceRow", True, gap=0, stretch=1)
        widget = section.parentWidget()
        widget.setStyleSheet("QFrame#instanceRow{border-left:3px solid transparent;}")
        widget.setMinimumHeight(68)
        row = frame(section, pad=(16, 7, 14, 7), gap=9, stretch=1)
        box = check(row, b.name)
        box.toggled.connect(lambda on: self.toggle(n, j, on))
        mode = mode_name(runtime_for(j))
        self.rows[j] = (
            widget,
            box,
            key(n, j),
            " ".join(
                [
                    b.name,
                    n.server.name,
                    b.logdir if b.mode == "launch" else "",
                    b.env or "",
                    str(remote or ""),
                    str(local or ""),
                    str(b.last_remote or ""),
                    str(b.last_local or ""),
                    mode,
                ]
            ).casefold(),
        )
        main = cell(row, 0, True, 1)
        main.parentWidget().setMaximumHeight(50)
        title = button(
            main,
            b.name.replace("&", "&&"),
            lambda: self.focus_row(j),
            "link",
            "folder",
            b.name,
            self.s.palette(i),
        )
        title.setStyleSheet(
            "QPushButton#link{font-size:15px;font-weight:650;color:"
            + tone(INK)
            + ";min-height:24px;text-align:left;padding:0 2px;}"
            "QPushButton#link:hover{color:" + tone(BLUE) + ";}"
        )
        title.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        FittedName(title, b.name)
        caption = []
        if not self.w.filter:
            caption.append(n.server.name)
        if b.mode == "launch":
            caption.append(("Conda · " if self.wide else "") + (b.env or "base"))
        if not self.wide or not caption:
            caption.append(mode)
        sub = label(main, "  ·  ".join(caption), 12, GRAY, stretch=1)
        sub.setIndent(3)
        FittedName(sub, sub.text())
        if self.modes:
            self.runtime_picker(cell(row, self.modes), n, j)
        ports = cell(row, self.ports)
        ports.parentWidget().setMaximumHeight(48)
        auto = tr("自动")
        port_text = (
            tr("远端 {0}").format(remote)
            if j.recovery
            else (
                f"{remote or auto}  →  {local or auto}"
                if remote or local
                else tr("自动分配")
            )
        )
        label(ports, port_text, 13, INK, 550)
        if (
            not ready
            and not j.recovery
            and b.last_local
            and b.last_remote
            and (not b.remote or not b.local)
        ):
            label(
                ports,
                tr("上次 {0} → {1}").format(b.last_remote, b.last_local),
                12,
                GRAY,
            )
        state = cell(row, self.states)
        state.parentWidget().setMaximumHeight(49)
        group = frame(state, gap=5)
        pending = j.state in ("启动中", "停止中", "等待连接", "等待重连", "重启中")
        if pending:
            group.addWidget(BusyRing(15))
            label(group, tr(j.state), 12, BLUE, 600)
        else:
            pill = badge(
                group, j.state, 1 if ready else 3 if j.error else 2 if j.recovery else 0
            )
            if j.recovery:
                pill.setStyleSheet(
                    "color:#925000;background:#FFF1D8;font-size:12px;font-weight:600;border-radius:6px;padding:4px 9px"
                )
        group.addStretch()
        if ready and j.since:
            self.timers[j] = label(state, "", 12, GRAY)
        actions = cell(row, self.actions, False, 4)
        actions.addStretch()

        def action(name, fn, kind, glyph, c):
            btn = button(
                actions, tr(name) if self.wide else "", fn, kind, glyph, tr(name), c
            )
            btn.setStyleSheet("QPushButton{padding:0 7px;min-height:30px;}")
            return btn

        if ready:
            if b.mode == "launch":
                action(
                    "", lambda: self.s.select(n, j), "link", "chart", BLUE
                ).setAccessibleName(tr("打开内置看板"))
            action("", lambda: self.open(j), "link", "open", BLUE).setAccessibleName(
                tr("打开 TensorBoard")
            )
        if self.can_start(n, j):
            action(
                "恢复连接" if j.recovery else "重试" if j.error else "重新检测" if j.candidates else "启动",
                lambda: self.run_action(n, j, True),
                "",
                "refresh" if j.recovery or j.error or j.candidates else "play",
                BLUE if j.error else TEAL,
            )
        elif j.state != "停止中":
            action(
                "停止转发" if ready and getattr(j.worker, "reused", None) else "停止" if ready else "取消",
                lambda: self.run_action(n, j, False),
                "stop",
                "pause",
                RED,
            )
        menu = button(
            actions,
            "",
            lambda: self.w.board_menu(n, j, menu),
            "icon",
            "more",
            tr("管理监视任务"),
        )
        line(section)

    def open(self, j):
        if not ready(j):
            return
        j.board.last_open = time.time()
        self.w.store_profiles()
        show_board(self.w, j)

    def history(self):
        w = self.w
        d = QDialog(w)
        d.resize(880, 475)
        d.setWindowTitle(tr("最近使用"))
        outer = layout(d, True, 16, 12)
        search = QLineEdit()
        search.setClearButtonEnabled(True)
        search.setPlaceholderText(tr("搜索任务、目录或端口"))
        outer.addWidget(search)
        table = QTableWidget(0, 5)
        table.setHorizontalHeaderLabels(
            [tr(x) for x in ("实验", "服务器", "日志目录", "远端 → 本地", "最近使用")]
        )
        table.setSelectionBehavior(QAbstractItemView.SelectRows)
        table.setSelectionMode(QAbstractItemView.SingleSelection)
        table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        table.verticalHeader().hide()
        table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        table.horizontalHeader().setSectionResizeMode(2, QHeaderView.Stretch)
        table.horizontalHeader().setMaximumSectionSize(225)
        table.setShowGrid(False)
        table.setAlternatingRowColors(True)
        outer.addWidget(table, 1)
        foot = frame(outer)
        jobs = sorted(
            (
                (n, j)
                for n in w.visible()
                for j in n.jobs
                if j.board.last_open or j.board.last_local
            ),
            key=lambda pair: pair[1].board.last_open,
            reverse=True,
        )
        label(foot, tr("最近使用") + "  ·  " + str(len(jobs)), 13, GRAY, stretch=1)
        button(foot, tr("关闭"), d.reject)
        go = button(foot, tr("定位任务"), d.accept, "primary", "folder")
        for i, (node, job) in enumerate(jobs):
            b = job.board
            table.insertRow(i)
            for col, val in enumerate(
                [
                    b.name,
                    node.server.name,
                    b.logdir if b.mode == "launch" else tr("仅转发"),
                    f"{b.last_remote} → {b.last_local}" if b.last_local else "—",
                    stamp(b.last_open),
                ]
            ):
                table.setItem(i, col, QTableWidgetItem(val))

        def match(text):
            first = -1
            for i in range(len(jobs)):
                found = any(
                    text.casefold() in table.item(i, c).text().casefold()
                    for c in range(5)
                )
                table.setRowHidden(i, not found)
                if found and first < 0:
                    first = i
            go.setEnabled(first >= 0)
            table.selectRow(first)

        search.textChanged.connect(match)
        match("")
        table.doubleClicked.connect(d.accept)
        if d.exec() and go.isEnabled() and table.currentRow() >= 0:
            n, j = jobs[table.currentRow()]
            if n in w.nodes and j in n.jobs:
                self.locate(n, j)
        d.deleteLater()
