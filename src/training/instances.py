"""Multi-instance control surface. SSH work stays in the fleet worker."""

import hashlib
import json
import time

from PySide6.QtCore import Qt, QTimer, QSignalBlocker
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QCheckBox,
    QDialog,
    QHeaderView,
    QMessageBox,
    QLineEdit,
    QSizePolicy,
    QTableWidget,
    QTableWidgetItem,
)
from shiboken6 import isValid

from board_view import show_board
from fleet import stop_instance
from i18n import tr
from session import background
from visual import (
    BLUE,
    GRAY,
    INK,
    RED,
    TEAL,
    badge,
    button,
    frame,
    icon,
    label,
    layout,
    line,
    tone,
)
from . import cache
from .filters import check_style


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
        self.expanded = set()
        self.reset()

    def reset(self):
        self.rows = {}
        self.timers = {}
        self.jobs = []
        self.search = None

    def bind(self, jobs):
        self.jobs = jobs
        sid = scope(self.w.filter)
        if sid != self.scope:
            self.scope = sid
            self.query = self.status = ""
            self.expanded.clear()
        self.expanded.intersection_update(j for n, j in jobs)
        self.picked = self.read_selection(jobs)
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
        if self.w.filter and self.w.filter is not n:
            self.w.activate(n, 1)
        self.s.selected[self.w.filter] = j
        base = "multi/" + scope(self.w.filter) + "/"
        self.s.prefs.setValue(base + "list", True)
        self.s.prefs.setValue(base + "selected", json.dumps([key(n, j)]))
        self.expanded = {j}
        self.query = self.status = ""
        if render:
            self.w.render(False)
            self.reveal(j)

    def reveal(self, j):
        if j in self.rows:
            widget = self.rows[j][0]
            QTimer.singleShot(
                0, widget, lambda: self.w.scroll.ensureWidgetVisible(widget)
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
        self.save()
        if board:
            QTimer.singleShot(0, self.w, lambda: self.s.switch(not self.picked))
        else:
            self.sync()

    def compare(self):
        chosen = [(n, j) for n, j in self.selected() if j.board.mode == "launch"]
        if not chosen:
            chosen = [(n, j) for n, j in self.jobs if j.board.mode == "launch"][:1]
        if not chosen:
            return
        if len(chosen) > 8:
            QMessageBox.information(
                self.w, "TensorBoard", tr("一次最多对比 8 个日志目录。")
            )
            return
        self.open_board(chosen)

    def open_board(self, chosen):
        self.picked = {key(n, j) for n, j in chosen}
        self.save()
        now = time.time()
        for n, j in chosen:
            j.board.last_open = now
        self.s.prefs.setValue(self.s.mode_key + "list", False)
        self.w.save()

    def discover(self, n, force=False):
        if n.active and hasattr(n.conn, "discover"):
            n.conn.discover(
                [
                    j.board.logdir
                    for j in n.jobs
                    if j.board.mode == "launch" and not j.worker and j.state != "停止中"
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

    def tabs(self, links):
        row = frame(self.w.stack, gap=6)
        modes = frame(row, "settingGroup", pad=3, gap=2)
        for name, link, glyph in [
            ("实例管理", True, "server"),
            ("内置看板", False, "chart"),
        ]:
            selected = links == link
            action = (lambda: self.s.switch(True)) if link else self.compare
            b = button(
                modes,
                tr(name),
                action if not selected else lambda: None,
                "primary" if selected else "link",
                glyph,
            )
            b.setCheckable(True)
            b.setChecked(selected)
            b.setAutoExclusive(True)
            b.setStyleSheet(
                "QPushButton{min-height:29px;padding:0 10px;border-radius:6px;}"
            )
            if not link:
                b.setEnabled(any(j.board.mode == "launch" for n, j in self.jobs))
        row.addStretch()
        if self.w.filter:
            button(
                row,
                "" if self.s.compact else tr("全部服务器"),
                self.fleet,
                "link",
                "all",
                tr("全部服务器"),
            )
        if links:
            button(
                row,
                "" if self.s.compact else tr("重新检测"),
                self.refresh,
                "link",
                "refresh",
                tr("重新检测"),
            )
        return row

    def fleet(self):
        self.s.prefs.setValue("multi/fleet/list", True)
        self.w.activate("fleet", 1)

    def display(self):
        w = self.w
        self.wide = not self.s.compact
        card = frame(w.stack, "card", True, 0, 0)
        bar = frame(card, pad=(14, 10, 14, 10), gap=4)
        states = ["", "运行中", "待恢复", "已停止", "失败"]
        counts = {
            state: sum(not state or j.state == state for n, j in self.jobs)
            for state in states
        }
        self.buttons = {}
        for state, count in counts.items():
            if not count and state and state != self.status:
                continue
            text = tr(state or "全部实例") + "  " + str(count)
            b = button(bar, text, lambda k=state: self.filter(k), "link")
            b.setCheckable(True)
            b.setStyleSheet(
                "QPushButton{padding:0 6px;min-height:30px;}QPushButton:checked{background:rgba(75,116,255,0.13);border-radius:7px;}"
            )
            self.buttons[state] = b
        bar.addStretch()
        self.search = QLineEdit(self.query)
        self.search.setClearButtonEnabled(True)
        self.search.setMinimumWidth(70)
        self.search.setMaximumWidth(260)
        self.search.setPlaceholderText(tr("搜索任务、目录或端口"))
        self.search.addAction(icon("search", GRAY), QLineEdit.LeadingPosition)
        self.search.textChanged.connect(self.search_for)
        bar.addWidget(self.search, 1)
        line(card)
        head = frame(card, pad=(16, 12, 14, 12), gap=10)
        self.all = check(head, tr("全选"))
        self.all.clicked.connect(self.pick_visible)
        label(head, tr("实验名称 / 日志目录"), 12, GRAY, 600, 1)
        label(cell(head, 164 if self.wide else 105), tr("远端 → 本地"), 12, GRAY, 600)
        label(cell(head, 130 if self.wide else 88), tr("服务状态"), 12, GRAY, 600)
        self.actions = 190 if self.wide else 118
        label(cell(head, self.actions), tr("操作"), 12, GRAY, 600).setAlignment(
            Qt.AlignRight | Qt.AlignVCenter
        )
        for i, (n, j) in enumerate(self.jobs):
            self.row(card, i, n, j)
        self.empty = label(card, tr("没有匹配的实例"), 14, GRAY)
        self.empty.setAlignment(Qt.AlignCenter)
        self.empty.setFixedHeight(80)
        line(card)
        foot = frame(card, pad=(14, 12, 14, 12), gap=6)
        self.total = label(foot, "", 13, INK, 500, 1)
        button(
            foot,
            "" if self.s.compact else tr("清除选择"),
            self.clear,
            "link",
            "closeNotice",
            tr("清除选择"),
        )
        self.start_btn = button(
            foot, tr("批量启动"), lambda: self.batch(True), "", "play"
        )
        self.stop_btn = button(
            foot, tr("批量停止"), lambda: self.batch(False), "", "pause"
        )
        self.compare_btn = button(
            foot, tr("对比选中实验"), self.compare, "primary", "chart"
        )
        self.filter(self.status)
        self.tick()
        w.hint.setText(tr("停止只影响对应的服务和端口转发，训练进程与日志文件会保留。"))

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
        visible = self.visible_keys
        if visible <= self.picked:
            self.picked -= visible
        else:
            self.picked |= visible
        self.save()
        self.sync()

    def sync(self):
        self.visible_keys = set()
        for j, (container, box, k, search) in self.rows.items():
            shown = (
                not self.status or j.state == self.status
            ) and self.query.strip().casefold() in search
            container.setVisible(shown)
            if shown:
                self.visible_keys.add(k)
            with QSignalBlocker(box):
                box.setChecked(k in self.picked)
        self.all.setChecked(
            bool(self.visible_keys) and self.visible_keys <= self.picked
        )
        self.empty.setVisible(not self.visible_keys)
        chosen = self.selected()
        self.total.setText(tr("已选 {0} 个实验").format(len(chosen)))
        self.start_btn.setEnabled(any(self.can_start(n, j) for n, j in chosen))
        self.stop_btn.setEnabled(any(self.can_stop(n, j) for n, j in chosen))
        self.compare_btn.setEnabled(any(j.board.mode == "launch" for n, j in chosen))

    def row(self, card, i, n, j):
        b = j.board
        ready = j.state == "运行中" and j.worker
        details = j.recovery or getattr(j.worker, "managed", None) or {}
        cfg = j.worker.cfg if ready else b
        remote = details.get("port") or cfg.remote or tr("自动")
        local = cfg.local or tr("自动")
        pid = details.get("pid") or getattr(j.worker, "pid", None)
        path = b.logdir if b.mode == "launch" else tr("仅转发")
        color = self.s.palette(i)
        section = frame(card, vertical=True, gap=0)
        line(section)
        row = frame(section, pad=(16, 16, 14, 16), gap=10)
        box = check(row, b.name)
        box.toggled.connect(lambda on: self.toggle(n, j, on))
        self.rows[j] = (
            section.parentWidget(),
            box,
            key(n, j),
            " ".join(
                [b.name, n.server.name, path, b.env or "", str(remote), str(local)]
            ).casefold(),
        )
        main = cell(row, 0)
        title = frame(main, gap=5)
        expand = button(
            title,
            b.name,
            lambda: self.expand(j, extra),
            "link",
            "folder",
            b.name,
            color,
        )
        expand.setStyleSheet(
            f"QPushButton{{font-size:15px;font-weight:650;color:{tone(INK)};min-height:24px;text-align:left;padding:0 2px;}}"
        )
        expand.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        title.setStretch(0, 1)
        if self.wide and b.mode == "launch":
            env = badge(title, b.env or "base")
            env.setMaximumWidth(125)
            title.addSpacing(20)
        label(
            main,
            (n.server.name + "  ·  " if not self.w.filter else "") + path,
            12,
            GRAY,
            stretch=1,
        )
        ports = cell(row, 164 if self.wide else 105)
        label(
            ports,
            f"{remote}  →  {local}" if not j.recovery else f"{remote}  →  —",
            13,
            INK,
            600,
        )
        last = f"{b.last_remote} → {b.last_local}" if b.last_local else "—"
        label(ports, f"PID {pid}" if pid else last if not ready else "SSH", 12, GRAY)
        state = cell(row, 130 if self.wide else 88)
        group = frame(state)
        pill = badge(
            group,
            j.state,
            1 if ready else 3 if j.error else 2 if j.state != "已停止" else 0,
        )
        if j.recovery:
            pill.setStyleSheet(
                "color:#99530A;background:#FFF1D8;font-size:12px;font-weight:600;border-radius:6px;padding:4px 9px"
            )
        group.addStretch()
        if ready and j.since:
            self.timers[j] = label(state, "", 12, GRAY)
        else:
            label(
                state,
                tr("远端运行中")
                if j.recovery
                else stamp(b.last_open)[5:]
                if b.last_open
                else "—",
                11,
                GRAY,
            )
        actions = cell(row, self.actions, False, 5)
        actions.addStretch()

        def action(name, fn, kind, glyph, c):
            btn = button(
                actions, tr(name) if self.wide else "", fn, kind, glyph, tr(name), c
            )
            btn.setStyleSheet("QPushButton{padding:0 7px;min-height:30px;}")
            return btn

        if ready:
            action("打开", lambda: self.open(j), "", "open", BLUE).setAccessibleName(
                tr("在本地浏览器打开")
            )
        if self.can_start(n, j):
            action(
                "恢复连接" if j.recovery else "启动",
                lambda: self.batch(True, [(n, j)]),
                "",
                "refresh" if j.recovery else "play",
                TEAL,
            )
        elif j.state == "停止中":
            label(actions, tr("停止中"), 12, GRAY)
        else:
            action("停止", lambda: self.w.toggle_job(n, j), "stop", "pause", RED)
        menu = button(
            actions,
            "",
            lambda: self.w.board_menu(n, j, menu),
            "icon",
            "more",
            tr("管理监视任务"),
        )
        if j.error:
            fail = frame(section, pad=(44, 0, 14, 9))
            label(fail, j.error, 12, RED, 500, 1, True)
            if not j.worker and not j.recovery and n.active:
                button(
                    fail, tr("编辑任务"), lambda: self.w.edit_task(n, j), "link", "edit"
                )
        extra = frame(section, vertical=True, pad=(44, 0, 16, 10))
        full = label(extra, path, 12, GRAY, wrap=True)
        full.setTextInteractionFlags(Qt.TextSelectableByMouse)
        detail = frame(extra)
        mode = (
            "tmux  ·  " + details["name"]
            if details.get("name")
            else tr("仅转发")
            if cfg.mode == "forward"
            else "SSH"
            if ready
            else tr("上次启动") + "  " + stamp(b.last_success)
        )
        info = label(detail, (b.env or "") + "  ·  " + mode, 12, GRAY, stretch=1)
        info.setTextInteractionFlags(Qt.TextSelectableByMouse)
        if ready:
            button(detail, cfg.url, lambda: self.open(j), "link", "open")
            button(
                detail,
                "",
                lambda: QApplication.clipboard().setText(cfg.url),
                "icon",
                "copy",
                tr("复制本地地址"),
            )
        if j.recovery:
            button(
                detail, tr("停止"), lambda: self.batch(False, [(n, j)]), "stop", "pause"
            )
        if b.mode == "launch":
            button(detail, tr("内置看板"), lambda: self.s.select(n, j), "link", "chart")
        extra.parentWidget().setVisible(j in self.expanded)

    def expand(self, j, extra):
        self.expanded.symmetric_difference_update({j})
        extra.parentWidget().setVisible(j in self.expanded)
        if j in self.expanded:
            self.reveal(j)

    def open(self, j):
        j.board.last_open = time.time()
        self.w.save()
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
                for n in w.nodes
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
