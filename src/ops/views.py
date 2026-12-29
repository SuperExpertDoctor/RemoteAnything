"""Native tables for jobs, members, process history, cases, and the operations journal."""

import re
import shlex
import time
import uuid
from pathlib import Path
from typing import ClassVar

from PySide6.QtCore import QEvent, QDateTime, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QPainter, QTextLayout, QTextOption
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QCheckBox,
    QComboBox,
    QDateTimeEdit,
    QDialog,
    QFileDialog,
    QFrame,
    QHeaderView,
    QLineEdit,
    QProgressBar,
    QScrollArea,
    QSizePolicy,
    QStyledItemDelegate,
    QTreeWidget,
    QTreeWidgetItem,
)
from shiboken6 import isValid

import visual as ui
from i18n import tr
from tasks.operations import remote
from visual import (
    BLUE,
    GRAY,
    INK,
    TEAL,
    VIOLET,
    badge,
    button,
    frame,
    label,
    layout,
    line,
    tone,
)

from . import domain, store

ORIGINS = [
    "tmux",
    "nohup",
    "screen",
    "SSH",
    "VS Code",
    "PyCharm",
    "systemd",
    "Slurm",
    "Container",
    "unknown",
]
CONFIRM = {
    "record": "本工具的启动记录",
    "pane": "已核验 tmux 窗格",
    "ancestry": "父进程链",
    "tty": "-",
    "marker": "进程启动标记",
    "cgroup": "系统控制组",
    "": "无可靠证据",
}
STATES = {
    "live": "最近存活",
    "gone": "已消失",
    "unknown": "状态待核实",
    "missing": "待确认",
    "remapped": "归属变更",
}


def origin(r):
    value = r.get("origin")
    return value if value and value != "unknown" and r.get("evidence") != "tty" else "-"


def ts(t, full=False):
    return (
        time.strftime("%Y-%m-%d %H:%M:%S" if full else "%m-%d %H:%M", time.localtime(t))
        if t
        else "—"
    )


def fmt(v, scale=1):
    return "—" if v is None else f"{v / scale:,.1f}"


def duration(s):
    minutes, seconds = divmod(max(0, int(s)), 60)
    if not minutes:
        return f"{seconds} s"
    return f"{minutes} min" + (f" {seconds} s" if seconds else "")


def outcome_text(record):
    """Keep user-written review notes verbatim across language changes."""
    return record["outcome"] if record["note"] == "已复核" else tr(record["outcome"])


def combo(box, options, value=None):
    field = QComboBox()
    field.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
    field.setMinimumContentsLength(6)
    for key, name in options:
        field.addItem(tr(name), key)
    if value is not None:
        field.setCurrentIndex(max(0, field.findData(value)))
    box.addWidget(field)
    return field


class AdaptiveGrid(QTreeWidget):
    """Collapse secondary columns first. Every field stays available in details."""

    priorities: ClassVar = {
        2: (6, 1, 7, 3, 8, 5, 4),
        11: (1, 6, 2, 7),
        12: (4, 1, 7, 6, 2),
        14: (3, 1),
    }
    page = None

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if not self.page:
            return
        widths = HEADS[self.page]
        extra = sum(x[1] for x in widths) + 24 - self.viewport().width()
        for i in self.priorities[self.page]:
            self.setColumnHidden(i, extra > 0)
            extra -= widths[i][1]


class Proportion(QStyledItemDelegate):
    """Paint a proportional underline in the existing numeric cell."""

    def paint(self, painter, option, index):
        super().paint(painter, option, index)
        value = index.data(Qt.UserRole + 1)
        if value is None:
            return
        painter.save()
        painter.setRenderHint(QPainter.Antialiasing)
        x, y = option.rect.left() + 8, option.rect.bottom() - 6
        length = option.rect.width() - 16
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(126, 143, 186, 38))
        painter.drawRoundedRect(QRectF(x, y, length, 3), 1.5, 1.5)
        painter.setBrush(QColor(tone((TEAL, BLUE, VIOLET, BLUE)[index.column() - 4])))
        painter.drawRoundedRect(
            QRectF(x, y, length * min(1, max(0, value)), 3), 1.5, 1.5
        )
        painter.restore()


class Snapshot(QFrame):
    def __init__(self, page):
        super().__init__()
        self.setObjectName("statsRibbon")
        self.setStyleSheet(
            "QFrame#statsRibbon{background:rgba(75,106,213,.064);border:1px solid rgba(94,134,246,.12);border-radius:11px}"
        )
        self.values = []
        bar = layout(self, False, (15, 10, 15, 10), 12)
        labels = {
            2: ("任务", "进程", "占用 GPU", "显存 GiB"),
            11: ("已登记成员", "活动任务", "占用 GPU", "目录空间 GiB"),
        }
        for key, color in zip(labels[page], (INK, BLUE, TEAL, VIOLET)):
            col = frame(bar, vertical=True, gap=4, stretch=1)
            label(col, tr(key), 12, GRAY, 500, wrap=True)
            val = label(col, "—", 18, color, 650, wrap=True)
            self.values.append(val)

    def set(self, items):
        for w, v in zip(self.values, items):
            w.setText(str(v))


def grid(box, columns, stretch=0):
    t = AdaptiveGrid()
    t.setRootIsDecorated(False)
    t.setUniformRowHeights(True)
    t.setTextElideMode(Qt.ElideMiddle)
    t.setSelectionMode(QAbstractItemView.ExtendedSelection)
    t.setHeaderLabels([tr(c[0]) for c in columns])
    t.setHorizontalScrollMode(QAbstractItemView.ScrollPerPixel)
    t.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
    t.setAlternatingRowColors(True)
    t.setMinimumHeight(140)
    t.header().setStretchLastSection(False)
    t.header().setMinimumSectionSize(70)
    for i, (_, wd) in enumerate(columns):
        t.setColumnWidth(i, wd)
    t.header().setSectionResizeMode(stretch, QHeaderView.Stretch)
    t.setStyleSheet(
        "QTreeWidget{border:none;alternate-background-color:rgba(103,135,206,.06);background:transparent;}"
        "QTreeWidget::item{height:38px;border:none;padding:0 6px;}"
        "QTreeWidget::item:selected{background:rgba(74,116,242,.14);color:"
        + tone(BLUE)
        + ";}"
        "QHeaderView::section{padding:8px 6px;border:none;font-weight:600;}"
    )
    box.addWidget(t, 1)
    return t


def cell(t, text, data, ink=BLUE, col=0):
    row = QTreeWidgetItem(t, [str(x) for x in text])
    row.setData(0, Qt.UserRole, data)
    row.setForeground(col, QColor(tone(ink)))
    return row


def dialog(parent, title, width=680, height=480):
    p = QDialog(parent)
    p.setWindowTitle(tr(title))
    p.setSizeGripEnabled(True)
    available = p.screen().availableGeometry()
    p.resize(min(width, available.width() - 28), min(height, available.height() - 36))
    root = layout(p, True, 16, 12)
    label(root, tr(title), 18, INK, 650)
    panel = QScrollArea()
    panel.setWidgetResizable(True)
    panel.setFrameShape(QFrame.NoFrame)
    card = QFrame()
    card.setObjectName("card")
    inner = layout(card, True, 15, 10)
    panel.setWidget(card)
    root.addWidget(panel, 1)
    return p, inner, frame(root)


def pair(box, k, v, ink=INK):
    row = frame(box, gap=10)
    label(row, tr(k), 13, GRAY).setMinimumWidth(110)
    field = label(row, str(v or "—"), 13, ink, 500, 1, True)
    field.setTextInteractionFlags(
        Qt.TextSelectableByMouse | Qt.TextSelectableByKeyboard
    )
    return field


def done(p, actions):
    actions.addStretch()
    button(actions, tr("关闭"), p.accept)


def run_dialog(p):
    p.exec()
    p.deleteLater()


def show_attach(w, n, r, button_widget):
    from shell_view import ShellView

    if not n.active:
        return
    generation = n.generation
    pane = r["tmux"]
    transport = n.conn.transport

    def attach(result):
        if generation != n.generation or not n.active:
            return
        target = result["session_id"]
        if not re.fullmatch(r"\$\d+", target):
            return
        p = QDialog(w)
        p.setWindowTitle(tr("只读终端") + "  ·  " + result["session"])
        p.resize(min(940, w.width()), min(630, w.height()))
        box = layout(p, True, 12, 10)
        row = frame(box)
        label(row, result["session"], 15, INK, 650, 1)
        badge(row, "只读", 2)
        term = ShellView(n.conn.transport, git_directory=".")
        term.command = "exec tmux attach-session -r -t " + shlex.quote(target)
        box.addWidget(term, 1)
        button(row, tr("关闭"), p.close)
        p.finished.connect(lambda *_: term.stop())
        p.setAttribute(Qt.WA_DeleteOnClose)
        p.show()

    def failed(msg):
        from notifications import operation_failed

        operation_failed(w, n, "tmux", msg)
        button_widget.setText(tr("会话不可用"))

    w.ops.submit(
        ("attach", w.log_key(n)),
        lambda: remote(
            transport,
            "pane",
            items=[r],
            pane_id=pane["pane_id"],
            session_id=pane["session_id"],
        ),
        attach,
        failed,
        button_widget,
    )


def live_detail(w, n, r):
    p, b, f = dialog(w, "任务详情", 740, 572)
    top = frame(b)
    label(top, r.get("script") or r["name"], 17, INK, 650, 1)
    badge(top, origin(r), 2)
    line(b)
    pair(b, "PID", str(r["pid"]) + "     ·     " + ts(r.get("since"), True))
    pair(
        b,
        "用户",
        r.get("user", "")
        + "   /   "
        + tr(r.get("member", domain.member(r.get("cwd"), w.ops.members(n)))),
    )
    if r.get("ppid") is not None:
        pair(b, "PPID", str(r["ppid"]))
    pair(b, "工作目录", r.get("cwd"))
    pair(b, "识别依据", tr(CONFIRM.get(r.get("evidence", ""), "无可靠证据")), TEAL)
    if r.get("launcher"):
        pair(b, "启动器", r["launcher"])
    if r.get("container"):
        pair(b, "容器", r["container"])
    if r.get("service"):
        pair(b, "系统服务", r["service"])
    t = r.get("tmux")
    if t:
        pair(b, "tmux", f"{t['session']}  ·  {t['window']}.{t['pane']}  /  {t['tty']}")
        if re.fullmatch(r"\$\d+", t["session_id"]):
            cmd = "tmux attach-session -r -t " + shlex.quote(t["session_id"])
            button(
                f,
                tr("复制命令"),
                lambda: QApplication.clipboard().setText(cmd),
                "",
                "copy",
            )
            attach = button(
                f,
                tr("只读连接"),
                lambda: show_attach(w, n, r, attach),
                "primary",
                "terminal",
            )
    if r.get("gpu"):
        pair(
            b,
            "GPU 显存",
            "   /   ".join(f"GPU {i}   {fmt(v)} MiB" for i, v in r["gpu"].items()),
        )
    if r.get("children"):
        t = grid(
            b,
            [
                ("PID", 92),
                ("进程名", 140),
                ("GPU 编号", 105),
                ("RSS MiB", 100),
                ("CPU %", 82),
            ],
            1,
        )
        for x in r["children"]:
            cell(
                t,
                [
                    x["pid"],
                    x["name"],
                    "/".join(x["gpu"] or {}) or "—",
                    fmt(x["rss"]),
                    fmt(x["cpu_rate"]),
                ],
                x["pid"],
            )
    else:
        pair(b, "RSS MiB", fmt(r.get("rss")))
    b.addStretch()

    def follow():
        from tasks.process_watch import add_rule

        p.accept()
        n.task_page = 2
        add_rule(w, n, "pid", str(r["pid"]))

    if not r.get("foreign"):
        button(f, tr("添加监视"), follow, "", "add")
    done(p, f)
    run_dialog(p)


HEADS = {
    2: [
        ("任务 / PID", 172),
        ("使用者", 106),
        ("启动方式", 115),
        ("GPU 编号", 87),
        ("显存 GiB", 90),
        ("RSS GiB", 86),
        ("CPU %", 82),
        ("来源", 105),
        ("运行时长", 95),
        ("状态", 73),
    ],
    11: [
        ("使用者", 156),
        ("目录数", 70),
        ("任务", 72),
        ("GPU", 82),
        ("显存 GiB", 88),
        ("RSS GiB", 88),
        ("CPU %", 76),
        ("空间 GiB", 90),
    ],
    12: [
        ("进程 / PID", 157),
        ("使用者", 80),
        ("启动方式", 92),
        ("启动时间", 114),
        ("最后存活", 114),
        ("状态", 92),
        ("RSS 峰值", 88),
        ("显存峰值", 88),
    ],
    14: [("操作与原因", 200), ("结果", 220), ("时间", 138), ("事件编号", 108)],
}


class MemberFocus(QFrame):
    """Expose the selected member's folders and busiest tasks without opening a modal."""

    def __init__(self, view):
        super().__init__()
        self.view = view
        self.setObjectName("memberFocus")
        self.setStyleSheet(
            "QFrame#memberFocus{background:rgba(75,106,213,.058);border:1px solid rgba(94,134,246,.16);border-radius:11px;}"
        )
        b = layout(self, True, 12, 7)
        h = frame(b)
        self.heading = h.parentWidget()
        self.name = label(h, "", 14, INK, 650, 1)
        self.total = label(h, "", 12, GRAY, 500)
        self.link = button(h, tr("进程历史"), self.history, "link", "clock")
        self.path = label(b, "", 12, GRAY)
        self.lines = []
        for _ in range(3):
            box = frame(b)
            name = label(box, "", 13, BLUE, 550, 1)
            mode = label(box, "", 12, GRAY)
            measure = label(box, "", 12, INK, 500)
            self.lines.append((box.parentWidget(), name, mode, measure))
        self.value = None
        self.hide()

    def history(self):
        if self.value:
            self.view.n.history_filter = self.value["member"]
            self.view.w.activate(self.view.n, 12)

    def show_member(self, value):
        self.value = value
        available = self.view.w.scroll.viewport().height()
        compact = available < 575
        self.setVisible(bool(value) and available >= 442)
        self.heading.setVisible(not compact)
        self.path.setVisible(not compact or not value or not value["children"])
        self.layout().setContentsMargins(
            12, 5 if compact else 12, 12, 5 if compact else 12
        )
        if not value or self.isHidden():
            return
        self.name.setText(member_name(value["member"]))
        children = value["children"]
        paths = self.view.directories.get(value["member"], [])
        self.total.setText(tr("{0} 个进程").format(len(children)))
        folder = "    ·    ".join(m["path"] for m in paths) or tr("未登记目录")
        self.path.setText(
            self.path.fontMetrics().elidedText(
                folder, Qt.ElideMiddle, max(200, self.view.width() - 72)
            )
        )
        top = sorted(
            children, key=lambda x: (x["vram"] or 0, x["rss"] or 0), reverse=True
        )
        for i, (widget, name, mode, measure) in enumerate(self.lines):
            visible = i < len(top) and i < (3 if available >= 635 else 1)
            widget.setVisible(visible)
            if not visible:
                continue
            r = top[i]
            mode.setText(origin(r))
            mode.setVisible(self.view.width() >= 665)
            gpu = fmt(r.get("vram"), 1024)
            rss = fmt(r.get("rss"), 1024)
            measure.setText(f"GPU  {gpu} GiB      RSS  {rss} GiB")
            script = r.get("script") or r["name"]
            name.setText(
                name.fontMetrics().elidedText(
                    f"{script}   ·   PID {r['pid']}",
                    Qt.ElideMiddle,
                    max(92, self.view.width() - 492),
                )
            )


def member_name(name):
    return tr(name) if name in (domain.AMBIGUOUS, domain.UNASSIGNED) else name


class View(QFrame):
    def __init__(self, w, n, page, header=None):
        super().__init__()
        self.w, self.n, self.engine, self.page = w, n, w.ops, page
        self.engine.view = self
        self.offset = 0
        self.serial = 0
        self.querying = False
        self.data = {}
        self.inline = header is not None
        if not self.inline:
            self.setObjectName("card")
        b = self.box = layout(self, True, 0 if self.inline else 16, 11)
        top = header if self.inline else frame(b)
        self.summary = label(
            top,
            "",
            12 if self.inline else 15,
            GRAY if self.inline else INK,
            500 if self.inline else 650,
            0 if self.inline else 1,
        )
        if page == 11:
            button(top, tr("权限说明"), self.permissions, "link", "key")
            button(top, tr("登记目录"), self.register, "primary", "add").setEnabled(
                n.active
            )
        if page == 12:
            self.capture = QCheckBox(tr("持续记录"))
            self.capture.setChecked(self.engine.enabled(n))
            self.capture.toggled.connect(self.change_capture)
            top.addWidget(self.capture)
            self.report = button(top, tr("导出报表"), self.export, "primary", "save")
            self.report.setEnabled(False)
        if page in (2, 11):
            button(
                top,
                "",
                lambda: self.engine.collect(n, True),
                "icon",
                "refresh",
                tr("刷新"),
            )
        else:
            button(top, "", self.update_rows, "icon", "refresh", tr("刷新"))
        if page in (2, 11):
            self.stats = Snapshot(page)
            b.addWidget(self.stats)
        row = frame(b)
        self.search = QLineEdit()
        self.search.setClearButtonEnabled(True)
        self.search.setPlaceholderText(
            tr("搜索进程、使用者或目录")
            if page < 13
            else tr("搜索操作、结果或事件编号")
        )
        self.search.addAction(ui.icon("search"), QLineEdit.LeadingPosition)
        self.search.setMinimumWidth(110)
        row.addWidget(self.search, 1)
        if page in (2, 12):
            self.mode = combo(
                row,
                [("", "全部方式")]
                + [(x, "-" if x == "unknown" else x) for x in ORIGINS],
            )
            self.mode.setMinimumWidth(135)
            self.mode.currentIndexChanged.connect(self.reload)
        if page == 2:
            self.mode_task = combo(
                row,
                [
                    ("", "全部任务"),
                    ("gpu", "使用 GPU"),
                    ("app", "本软件启动"),
                    ("external", "外部发现"),
                    ("past", "历史记录"),
                ],
            )
            self.mode_task.currentIndexChanged.connect(self.reload)
        if page == 12:
            self.period = combo(
                row,
                [
                    (1, "近 24 小时"),
                    (7, "近 7 天"),
                    (30, "近 30 天"),
                    (-1, "本月"),
                    (0, "自定义"),
                ],
            )
            self.period.setMinimumWidth(142)
            dims = frame(b, gap=8)
            self.kind = combo(dims, [("pid", "按进程"), ("job", "按任务")])
            self.started = combo(dims, [(False, "期间运行过"), (True, "期间启动")])
            self.started.setMinimumWidth(150)
            self.state = combo(dims, [("", "全部状态"), *STATES.items()])
            self.state.setMinimumWidth(135)
            self.kind.currentIndexChanged.connect(self.reload)
            self.state.currentIndexChanged.connect(self.reload)
            self.range_text = label(dims, "", 12, GRAY, 500, 1, True)
            self.range_text.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
            self.date = frame(b)
            self.date.parentWidget().hide()
            now = QDateTime.currentDateTime()
            self.begin, self.end = QDateTimeEdit(now.addDays(-7)), QDateTimeEdit(now)
            for lab, field in (("从", self.begin), ("到", self.end)):
                field.setCalendarPopup(True)
                field.setDisplayFormat("yyyy-MM-dd HH:mm")
                label(self.date, tr(lab), 12, GRAY)
                self.date.addWidget(field, 1)
            button(self.date, tr("应用"), self.reload)
            self.sources = combo(
                b, [(str(path), str(path.parent)) for path in self.engine.roots(n)]
            )
            self.sources.setVisible(self.sources.count() > 1)
            self.sources.currentIndexChanged.connect(self.reload)
            self.period.currentIndexChanged.connect(self.reload)
            self.started.currentIndexChanged.connect(self.reload)
            self.search.setText(getattr(n, "history_filter", ""))
            n.history_filter = ""
        self.wait = QTimer(self)
        self.wait.setSingleShot(True)
        self.wait.timeout.connect(self.reload)
        self.search.textChanged.connect(lambda: self.wait.start(280))
        self.list = grid(b, HEADS[page])
        self.list.page = page
        if page == 2:
            from tasks.launch import Launches

            self.list.setSelectionMode(QAbstractItemView.SingleSelection)
            self.list.setMinimumHeight(92)
            self.focus = Launches(w, n)
            b.addWidget(self.focus)
        if page == 11:
            for i in range(4, 8):
                self.list.setItemDelegateForColumn(i, Proportion(self.list))
            self.list.setSelectionMode(QAbstractItemView.SingleSelection)
            self.list.setMinimumHeight(112)
            self.directories = {}
            self.focus = MemberFocus(self)
            b.addWidget(self.focus)
        self.list.setRootIsDecorated(page == 2)
        if page == 2:
            self.list.setUniformRowHeights(True)
        self.list.itemDoubleClicked.connect(lambda *_: self.open())
        self.blank = label(b, "", 14, GRAY, 500, wrap=True)
        self.blank.setAlignment(Qt.AlignCenter)
        self.blank.setMinimumHeight(68)
        self.blank.hide()
        if page == 11:
            self.member_guide = QFrame()
            self.member_guide.hide()
            b.addWidget(self.member_guide, 1)
            area = layout(self.member_guide, True, 0, 8)
            area.addStretch()
            heading = label(area, tr("为共享账号登记成员目录"), 17, INK, 650, wrap=True)
            heading.setAlignment(Qt.AlignCenter)
            for number, title, description in (
                (
                    "01",
                    "登记目录",
                    "例如，登记 /data/team/lin 时留空姓名，成员名会自动使用 lin。",
                ),
                (
                    "02",
                    "按目录归属任务",
                    "采样时按进程工作目录归属任务。同一成员可登记多个独立目录。",
                ),
                ("03", "核对用量", "选择成员查看任务、GPU 和内存。目录空间单独统计。"),
            ):
                band = frame(area, gap=0)
                band.addStretch()
                body = frame(band, "card", pad=(12, 8, 12, 8), gap=12, stretch=1)
                body.parentWidget().setMaximumWidth(660)
                badge(body, number, 2)
                words = frame(body, vertical=True, gap=3, stretch=1)
                label(words, tr(title), 13, INK, 600)
                label(words, tr(description), 12, GRAY, wrap=True)
                band.addStretch()
            area.addStretch()
        row = frame(b)
        self.msg = label(row, "", 12, GRAY, 500, 1, True)
        self.prev = button(
            row, "", lambda: self.step(-100), "icon", "left", tr("上一页")
        )
        self.next = button(
            row, "", lambda: self.step(100), "icon", "right", tr("下一页")
        )
        self.detail = button(row, tr("详情"), self.open, "", "open")
        self.list.itemSelectionChanged.connect(self.selection_changed)
        self.detail.setEnabled(False)
        if page in (2, 11, 12):
            self.engine.collect(n)
        self.update_rows()

    def selection_changed(self):
        selected = self.list.selectedItems()
        self.detail.setEnabled(bool(selected))
        if self.page == 2:
            self.detail.setVisible(bool(selected))
        if self.page == 2:
            self.focus.show_job(
                self.data.get(selected[0].data(0, Qt.UserRole)) if selected else None
            )
            self.focus.setVisible(bool(selected))
        if self.page == 11:
            self.focus.show_member(
                self.data.get(selected[0].data(0, Qt.UserRole)) if selected else None
            )

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, "list") and self.page in (2, 11):
            compact = self.w.scroll.viewport().height() < 515
            pad = 0 if self.inline else 8 if compact else 16
            if self.inline:
                self.summary.setVisible(self.width() >= 830)
            if self.page == 2 and hasattr(self, "focus"):
                self.focus.fit()
            self.box.setContentsMargins(pad, pad, pad, pad)
            self.box.setSpacing(6 if compact else 11)
            self.list.setMinimumHeight(92 if compact else 140)
        if getattr(self, "page", None) == 11 and hasattr(self, "focus"):
            self.focus.show_member(self.focus.value)

    def step(self, x):
        self.offset = max(0, self.offset + x)
        self.update_rows()

    def reload(self):
        self.offset = 0
        if self.page == 12:
            self.date.parentWidget().setVisible(not self.period.currentData())
        self.update_rows()

    def change_capture(self, flag):
        self.engine.reset(self.n, "记录状态变更")
        self.engine.save("enabled/" + self.w.log_key(self.n), flag)
        self.engine.collect(self.n, True)
        self.update_rows()

    def params(self):
        end = time.time() + 1
        days = self.period.currentData()
        if not days:
            end = self.end.dateTime().toSecsSinceEpoch()
        start = end - 86400 * days if days else self.begin.dateTime().toSecsSinceEpoch()
        if days == -1:
            start = (
                QDateTime.currentDateTime()
                .date()
                .addDays(1 - QDateTime.currentDateTime().date().day())
                .startOfDay()
                .toSecsSinceEpoch()
            )
        return {
            "kind": self.kind.currentData(),
            "state": self.state.currentData(),
            "from": start,
            "to": end,
            "q": self.search.text().strip()[:200],
            "origin": self.mode.currentData(),
            "started": self.started.currentData(),
        }

    def update_rows(self):
        if self.page in (2, 11):
            return self.live()
        self.serial += 1
        if self.querying:
            return
        serial = self.serial
        offset = self.offset
        path = self.engine.db(self.n)
        if self.page == 12:
            path = Path(self.sources.currentData())
            params = self.params()
            self.report.setEnabled(False)
            self.range_text.setText(ts(params["from"]) + "   –   " + ts(params["to"]))
            self.list.headerItem().setText(
                0, tr("任务 / PID" if params["kind"] == "job" else "进程 / PID")
            )
            if params["from"] >= params["to"]:
                self.msg.setText(tr("结束时间应晚于开始时间"))
                return

            def task():
                return store.read(path, params, offset)
        else:
            q = self.search.text().strip()[:200]
            audit = self.page == 14

            def task():
                return store.events(path, audit, offset, q)

        self.msg.setText(tr("正在查询…"))

        def ready(items):
            self.querying = False
            if serial != self.serial:
                self.update_rows()
                return
            if self.page == 12:
                items, gaps, oldest = items
                self.loaded_params = params
                self.loaded_path = path
                self.report.setEnabled(bool(items))
                self.summary.setText(
                    tr("记录范围")
                    + "   "
                    + ts(oldest)
                    + "    ·    "
                    + tr("断采区间")
                    + "  "
                    + str(len(gaps))
                )
                self.msg.setText(tr("峰值单位 GiB  ·  时间按本机时区显示"))
            else:
                self.summary.setText(
                    tr("处置记录")
                    + "   ·   "
                    + tr("第 {0} 页").format(1 + offset // 100)
                )
                self.msg.setText(tr("清空通知不影响本页记录"))
            self.fill(items[:100], len(items) > 100)

        def no(msg):
            self.querying = False
            if self.serial == serial:
                self.msg.setText(msg)
            else:
                self.update_rows()

        self.querying = self.engine.submit(
            ("query", id(self), serial), task, ready, no, self
        )
        if not self.querying:
            self.msg.setText(tr("查询繁忙，请重试"))

    def history_updated(self, path):
        # Never move a selection or refresh an archived/custom report under the cursor.
        if (
            self.page == 12
            and not self.querying
            and not self.offset
            and self.period.currentData()
            and not self.search.hasFocus()
            and not self.wait.isActive()
            and not self.list.selectedItems()
            and Path(self.sources.currentData()) == path
        ):
            self.update_rows()

    def live(self):
        s = self.engine.state(self.n)
        items = s.groups.get("job" if self.page == 2 else "member", [])
        registered = self.engine.members(self.n) if self.page == 11 else []
        if not items and self.page == 11:
            items = domain.aggregate([], "member", registered)
        if self.page == 2:
            from tasks.history import combined

            which = self.mode_task.currentData()
            items = [
                x
                for x in combined(self.n, items)
                if (
                    not self.mode.currentData()
                    or self.mode.currentData() == x["origin"]
                )
                and (
                    not which
                    or (which == "gpu" and x["gpu"])
                    or (which == "app" and x.get("record"))
                    or (which == "external" and not x.get("record"))
                    or (
                        which == "past"
                        and x.get("record")
                        and not x["record"]["running"]
                    )
                )
            ]
        q = self.search.text().strip().casefold()
        if q:
            matches = {m["name"] for m in registered if q in m["path"].casefold()}
            items = [
                x
                for x in items
                if x.get("member") in matches
                or any(
                    q in str(r.get(k, "")).casefold()
                    for r in [x, *x["children"]]
                    for k in (
                        "member",
                        "pid",
                        "script",
                        "name",
                        "user",
                        "cwd",
                        "origin",
                        "launcher",
                    )
                )
            ]
        items = sorted(
            items,
            key=lambda x: (x["gpu"] is not None and bool(x["gpu"]), x["rss"] or 0),
            reverse=True,
        )
        all_rows = [ch for x in items for ch in x["children"]]
        cards = (
            len({gpu for r in all_rows for gpu in (r["gpu"] or {})})
            if all_rows and all(r["gpu"] is not None for r in all_rows)
            else "—"
        )
        if self.page == 2:
            self.stats.set(
                (
                    len(items),
                    len(all_rows),
                    cards,
                    fmt(domain.total(all_rows, "vram"), 1024) if all_rows else "—",
                )
            )
        else:
            self.directories = {}
            for entry in registered:
                self.directories.setdefault(entry["name"], []).append(entry)
            self.stats.set(
                (
                    len({a["name"] for a in registered}),
                    len({r["job"] for r in all_rows}),
                    cards,
                    fmt(domain.total(registered, "size"), 2**30) if registered else "—",
                )
            )
            self.peaks = {
                key: max((x.get(key) or 0 for x in items), default=0)
                for key in ("rss", "vram", "cpu_rate", "disk")
            }
        self.summary.setText(
            (
                tr("最近采样")
                if self.page == 2
                else tr("成员资源") + "   " + str(len(items))
            )
            + "   ·   "
            + ts(s.touched)
        )
        self.msg.setText(
            tr(s.error)
            or (
                (tr("共享页可能重复计入 RSS") if all_rows else "")
                if self.page == 2
                else tr("条形长度按各列最大值归一化  ·  目录空间独立采样")
            )
        )
        if self.offset >= len(items):
            self.offset = 0
        self.fill(
            items[self.offset : self.offset + 100], self.offset + 100 < len(items)
        )

    def fill(self, items, more):
        y = self.list.verticalScrollBar().value()
        selected = {x.data(0, Qt.UserRole) for x in self.list.selectedItems()}
        opened = {
            self.list.topLevelItem(i).data(0, Qt.UserRole)
            for i in range(self.list.topLevelItemCount())
            if self.list.topLevelItem(i).isExpanded()
        }
        self.list.setUpdatesEnabled(False)
        self.list.blockSignals(True)
        self.list.clear()
        self.data = {}

        def show(obj, fields, parent=None, col=0, ink=BLUE):
            key = (
                f"{obj['id']}/{obj['t']}"
                if self.page >= 13
                else str(obj["id"] if self.page == 12 else obj["key"])
            )
            if parent:
                key = "child/" + key
            self.data[key] = obj
            row = cell(parent or self.list, fields, key, ink, col)
            if key in selected:
                row.setSelected(True)
            return row

        def job(x, parent=None):
            from tasks.history import duration

            item = show(
                x,
                [
                    (x.get("script") or x["name"]) + "  ·  " + str(x["pid"]),
                    member_name(x["member"]),
                    origin(x),
                    "/".join(x.get("gpu") or {}) or "—",
                    fmt(x["vram"], 1024),
                    fmt(x["rss"], 1024),
                    fmt(x["cpu_rate"]),
                    tr(
                        "本软件启动"
                        if x.get("record") or x.get("managed")
                        else "外部发现"
                    ),
                    duration(x),
                    tr(x.get("status", "运行中")),
                ],
                parent,
            )
            item.setForeground(
                2,
                QColor(
                    tone(
                        TEAL
                        if x["origin"] == "tmux"
                        else VIOLET
                        if x["origin"] == "nohup"
                        else GRAY
                    )
                ),
            )
            return item

        for x in items:
            if self.page == 2:
                parent = job(x)
                if len(x["children"]) > 1:
                    for sub in x["children"]:
                        job(sub, parent)
                    parent.setExpanded(x["key"] in opened)
            elif self.page == 11:
                paths = self.directories.get(x["member"], [])
                record = show(
                    x,
                    [
                        member_name(x["member"]),
                        len(paths),
                        len({r["job"] for r in x["children"]}),
                        len(x["gpu"]) if x["gpu"] is not None else "—",
                        fmt(x["vram"], 1024),
                        fmt(x["rss"], 1024),
                        fmt(x["cpu_rate"]),
                        fmt(x.get("disk"), 2**30),
                    ],
                )
                for i, k in enumerate(("vram", "rss", "cpu_rate", "disk"), 4):
                    if self.peaks[k] and x.get(k) is not None:
                        record.setData(i, Qt.UserRole + 1, x[k] / self.peaks[k])
            elif self.page == 12:
                show(
                    x,
                    [
                        (x["script"] or x["name"]) + "  ·  " + str(x["pid"]),
                        member_name(x["member"]),
                        origin(x),
                        ts(x["since"]),
                        ts(x["last"]),
                        tr(STATES[x["state"]]),
                        fmt(x["rss_peak"], 1024),
                        fmt(x["vram_peak"], 1024),
                    ],
                )
            else:
                row = show(
                    x,
                    [tr(x["note"]), outcome_text(x) or "—", ts(x["t"]), x["id"][:10]],
                )
                if x.get("linked"):
                    row.setForeground(3, QColor(tone(BLUE)))
        if self.page in (2, 11) and items and not self.list.selectedItems():
            self.list.setCurrentItem(self.list.topLevelItem(0))
        self.list.blockSignals(False)
        self.selection_changed()
        self.list.setUpdatesEnabled(True)
        self.list.verticalScrollBar().setValue(y)
        self.prev.setVisible(bool(self.offset or more))
        self.prev.setEnabled(self.offset > 0)
        self.next.setVisible(bool(self.offset or more))
        self.next.setEnabled(more)
        guide = self.page == 11 and not self.data and not self.search.text().strip()
        if self.page == 11:
            self.member_guide.setVisible(guide)
        self.blank.setVisible(not self.data and not guide)
        self.list.setVisible(bool(self.data))
        self.blank.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.box.setStretch(self.box.indexOf(self.blank), 1)
        if not self.data:
            self.blank.setText(self.empty_message())

    def empty_message(self):
        # Each page owns a different set of filter widgets.
        query = self.search.text().strip()
        if self.page == 2:
            if query or self.mode.currentData() or self.mode_task.currentData():
                return tr("暂无匹配任务")
            return tr("启动脚本或等待远端任务采样")
        if self.page == 11:
            if query:
                return tr("暂无匹配成员，试试其他名称或目录")
            return tr("登记远端目录后查看成员资源")
        if query or (self.page == 12 and self.mode.currentData()):
            return tr("暂无匹配记录，请调整筛选条件")
        return tr(
            {
                12: "暂无历史，开启持续记录后将自动保存",
                13: "目前没有异常事件",
                14: "暂无处置记录",
            }[self.page]
        )

    def open(self):
        items = self.list.selectedItems()
        if not items:
            return
        v = self.data[items[0].data(0, Qt.UserRole)]
        if self.page == 2:
            if v.get("record") and not v.get("children"):
                from adaptive import details

                record = v["record"]
                details(
                    self.w,
                    tr("任务详情"),
                    fields=[
                        (tr("脚本文件"), record["script"]),
                        ("PID", str(record["pid"])),
                        (tr("工作目录"), record["cwd"]),
                        (tr("启动方式"), origin(v)),
                        (tr("启动时间"), ts(record["since"], True)),
                        (tr("状态"), tr(v["status"])),
                        (
                            tr("结束时间"),
                            ts(record["ended"], True) if record.get("ended") else "-",
                        ),
                    ],
                )
            else:
                live_detail(self.w, self.n, v)
        elif self.page == 11:
            self.member(v)
        elif self.page == 12:
            self.past(v)
        else:
            p, b, f = dialog(self.w, "处置详情", 600, 365)
            for k, value in (
                ("时间", ts(v["t"], True)),
                ("事件编号", v["id"]),
                ("操作", tr(v["note"])),
                ("结果", v["outcome"]),
            ):
                pair(b, k, value)
            b.addStretch()
            if v.get("linked"):

                def jump():
                    self.n.review_selected = v["id"]
                    p.accept()
                    self.w.activate(self.n, 13)

                button(f, tr("复核事件"), jump, "primary", "open")
            done(p, f)
            run_dialog(p)

    def register(self):
        from gitgraph.panel import Directory

        p, b, f = dialog(self.w, "登记目录", 610, 384)
        pair(b, "SSH", self.n.server.display)
        row = frame(b)
        path = QLineEdit()
        path.setPlaceholderText(tr("成员的远端工作目录"))
        row.addWidget(path, 1)

        def browse():
            if not self.n.active:
                return
            picker = Directory(p, self.n.conn.transport, path.text().strip() or ".")
            if picker.exec():
                path.setText(picker.chosen())
            picker.deleteLater()

        button(row, tr("浏览"), browse, "", "folder")
        name = QLineEdit()
        name.setPlaceholderText(tr("成员名称，留空时取目录末级名称"))
        b.addWidget(name)
        status = label(
            b, tr("按真实目录匹配，共享目录请单独登记。"), 13, GRAY, wrap=True
        )
        b.addStretch()

        def submit():
            if not self.n.active:
                return
            text = path.text().strip()
            gen = self.n.generation
            transport = self.n.conn.transport

            def save(result):
                apply.setEnabled(True)
                if self.n.generation != gen or not self.n.active:
                    return p.reject()
                registry = self.engine.members(self.n)
                try:
                    new = domain.add_member(registry, result["path"], name.text())
                except ValueError as ex:
                    return status.setText(tr(str(ex)))
                self.engine.set_members(self.n, registry + [new])
                self.engine.record(
                    self.n, uuid.uuid4().hex, "登记成员目录", new["name"]
                )
                p.accept()
                if isValid(self):
                    self.live()

            def fail(msg):
                apply.setEnabled(True)
                status.setText(msg)

            apply.setEnabled(False)
            if not self.engine.submit(
                ("dir", id(p)),
                lambda: remote(transport, "directory", path=text),
                save,
                fail,
                p,
            ):
                fail(tr("正在处理…"))

        f.addStretch()
        button(f, tr("取消"), p.reject)
        apply = button(f, tr("核验并登记"), submit, "primary", "add")
        run_dialog(p)

    def member(self, x):
        p, b, f = dialog(self.w, "成员详情", 740, 543)
        pair(b, "使用者", x["member"], BLUE)
        paths = self.engine.members(self.n)

        def remove(v):
            if self.w.ask(
                tr("仅移除目录登记，远端文件和进程不受影响。") + "\n" + v["path"]
            ):
                self.engine.set_members(
                    self.n, [m for m in paths if m["path"] != v["path"]]
                )
                self.engine.record(self.n, uuid.uuid4().hex, "移除目录登记", v["name"])
                p.accept()

        for m in paths:
            if m["name"] != x["member"]:
                continue
            row = frame(b)
            label(row, m["path"], 13, INK, 550, 1, True)
            label(
                row,
                fmt(m.get("size"), 2**30) + " GiB  ·  " + ts(m.get("measured")),
                12,
                GRAY,
            )
            button(row, tr("移除"), lambda v=m: remove(v), "link", "trash")
        table = grid(
            b,
            [
                ("PID", 80),
                ("进程名", 120),
                ("启动方式", 103),
                ("工作目录", 185),
                ("RSS MiB", 100),
            ],
            3,
        )
        for r in x["children"][:512]:
            cell(
                table,
                [r["pid"], r["name"], origin(r), r["cwd"], fmt(r["rss"])],
                r["key"],
            )

        def detail(row, *_):
            obj = next(
                (a for a in x["children"] if a["key"] == row.data(0, Qt.UserRole)), None
            )
            if obj:
                live_detail(self.w, self.n, obj)

        table.itemDoubleClicked.connect(detail)

        def history():
            p.accept()
            self.n.history_filter = x["member"]
            self.w.activate(self.n, 12)

        button(f, tr("进程历史"), history, "", "clock")
        done(p, f)
        run_dialog(p)

    def permissions(self):
        p, b, f = dialog(self.w, "权限说明", 600, 414)
        uid = self.engine.state(self.n).frame.get("uid")
        pair(b, "当前账号", self.n.server.user)
        pair(
            b,
            "系统权限",
            "root"
            if uid == 0
            else tr("按远端账号授权")
            if uid is not None
            else tr("未知"),
        )
        for k, v in (
            ("普通账号", "只能访问服务器允许读取的信息。"),
            ("sudo", "需要提升权限时单独确认并输入口令，取消后不执行。"),
            ("root", "高权限操作仍需要核对进程身份和影响范围。"),
            ("使用者", "目录登记仅用于归属统计，不代表身份认证。"),
        ):
            pair(b, k, tr(v))
        b.addStretch()
        done(p, f)
        run_dialog(p)

    def past(self, v):
        p, b, f = dialog(self.w, "历史详情", 752, 640)
        for k, t in (
            ("任务", f"{v['script'] or v['name']}    PID {v['pid']}    {v['member']}"),
            ("统计粒度", tr("按任务" if v["kind"] == "job" else "按进程")),
            ("启动方式", origin(v) + "    " + v["session"]),
            ("工作目录", v["cwd"]),
            ("启动时间", ts(v["since"], True)),
            ("首次发现", ts(v["first"], True)),
            ("最后存活", ts(v["last"], True)),
            (
                "消失区间",
                ts(v["last"], True) + "   →   " + ts(v["ended"], True)
                if v["ended"]
                else tr(STATES[v["state"]]),
            ),
            (
                "有效覆盖",
                fmt(v["coverage"])
                + "%    ·    "
                + str(v["samples"])
                + " "
                + tr("样本"),
            ),
            ("CPU 均值", fmt(v["cpu_mean"]) + "%"),
            ("逐卡峰值 MiB", v["cards"]),
        ):
            pair(b, k, t)
        label(b, tr("观测峰值  ·  内存 / 显存（MiB）"), 14, INK, 650)
        area = frame(b)
        params = self.loaded_params
        path = self.loaded_path

        def graph(rows):
            if not rows:
                return
            for j, color in [(1, BLUE), (2, TEAL)]:
                plot = ui.Plot(color)
                plot.setMinimumHeight(148)
                a = rows[0][0]
                end = rows[-1][0]
                y = max((r[j] or 0 for r in rows), default=1)
                gap = max(
                    (params["to"] - params["from"]) / 300,
                    self.engine.config["interval"] * 2.6,
                )
                plot.series(rows, j, gap, max(1, end - a), max(1, y * 1.1), "MiB", end)
                area.addWidget(plot, 1)

        self.engine.submit(
            ("points", id(p)),
            lambda: store.points(
                path, v["id"], params["from"], params["to"], kind=v["kind"]
            ),
            graph,
            owner=p,
        )
        button(f, tr("导出报表"), lambda: self.export([v["id"]]), "", "save")
        done(p, f)
        run_dialog(p)

    def export(self, ids=None):
        p, b, f = dialog(self.w, "导出报表", 570, 347)
        rows = ids or [
            self.data[r.data(0, Qt.UserRole)]["id"] for r in self.list.selectedItems()
        ]
        choices = [("all", "全部筛选结果")]
        if rows:
            choices.insert(0, ("selected", "选中记录"))
        source = combo(b, choices)
        fmtbox = combo(
            b,
            [
                ("xlsx", "Excel  ·  .xlsx"),
                ("csv", "CSV  ·  .csv"),
                ("json", "JSON  ·  .json"),
            ],
        )
        full = QCheckBox(tr("包含采样点（JSON）"))
        full.setEnabled(False)
        b.addWidget(full)
        fmtbox.currentIndexChanged.connect(
            lambda: full.setEnabled(fmtbox.currentData() == "json")
        )
        label(b, tr("包含工作目录和使用者等信息，请妥善保存。"), 13, GRAY, wrap=True)
        b.addStretch()

        def save():
            ext = fmtbox.currentData()
            path, _ = QFileDialog.getSaveFileName(
                p,
                tr("保存"),
                "RemoteAnything-" + time.strftime("%Y%m%d") + "." + ext,
                f"{ext.upper()} (*.{ext})",
            )
            if not path:
                return
            if not path.lower().endswith("." + ext):
                path += "." + ext
            params = dict(self.loaded_params)
            if source.currentData() == "selected":
                params["ids"] = rows
            primary = self.loaded_path
            yes = full.isChecked()

            def done(count):
                if isValid(self):
                    self.msg.setText(tr("导出完成") + "  ·  " + str(count))
                self.engine.record(self.n, uuid.uuid4().hex, "导出报表", str(count))

            def fail(msg):
                from notifications import operation_failed

                if isValid(self):
                    self.msg.setText(msg)
                operation_failed(self.w, self.n, "导出报表", msg)

            if self.engine.submit(
                ("export", str(primary)),
                lambda: store.export(primary, params, path, yes),
                done,
                fail,
            ):
                self.msg.setText(tr("正在导出…"))
                p.accept()
            else:
                self.msg.setText(tr("正在导出…"))

        f.addStretch()
        button(f, tr("取消"), p.reject)
        button(f, tr("导出"), save, "primary", "save")
        run_dialog(p)


def open_settings(w, name):
    from preferences import settings

    settings(w, name)


class Toast(QFrame):
    """A single lightweight countdown belongs to the window, not a server tab."""

    def __init__(self, w, message):
        super().__init__(w)
        self.setObjectName("eventToast")
        self.message = message
        self.setAccessibleName(message.text())
        self.setCursor(Qt.PointingHandCursor)
        self.remaining = 5000
        self.last = time.monotonic()
        self.paused = False
        self.hovered = False
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.count)
        w.installEventFilter(self)
        QApplication.instance().focusChanged.connect(self.focus_changed)

    def focus_changed(self, old, new):
        if self.isVisible():
            self.pause(self.hovered or bool(new and self.isAncestorOf(new)))

    def pause(self, paused):
        if self.paused != paused:
            self.count()
            self.paused = paused

    def open_message(self):
        inbox = self.parentWidget().notice
        self.dismiss()
        inbox.visit(self.message)

    def place(self):
        w = self.parentWidget()
        self.setFixedWidth(max(80, min(390, w.width() - 32)))
        width = self.width() - 34
        self.title.setText(
            self.title.fontMetrics().elidedText(
                self.title.accessibleName(), Qt.ElideRight, max(1, width - 88)
            )
        )
        self.source.setText(
            self.source.fontMetrics().elidedText(
                self.source.accessibleName(), Qt.ElideMiddle, max(1, width - 88)
            )
        )
        if self.message.detail:
            # Long paths and single-token messages should not widen the card.
            text = " ".join(self.message.detail.split())
            wrap = QTextOption()
            wrap.setWrapMode(QTextOption.WrapAtWordBoundaryOrAnywhere)
            lines = QTextLayout(text, self.body.font())
            lines.setTextOption(wrap)
            lines.beginLayout()
            first = lines.createLine()
            if first.isValid():
                first.setLineWidth(width)
                # QTextLine indexes UTF-16 units. Preserve non-BMP names.
                cut = len(
                    text.encode("utf-16-le")[: 2 * first.textLength()].decode(
                        "utf-16-le"
                    )
                )
                text = text[:cut].rstrip() + (
                    "\n"
                    + self.body.fontMetrics().elidedText(
                        text[cut:].lstrip(), Qt.ElideRight, width
                    )
                    if cut < len(text)
                    else ""
                )
            lines.endLayout()
            self.body.setText(text)
        self.adjustSize()
        self.move(
            w.width() - self.width() - 16, max(0, w.height() - self.height() - 16)
        )
        self.raise_()

    def eventFilter(self, watched, event):
        if watched is self.parentWidget():
            if event.type() == QEvent.Hide or (
                event.type() == QEvent.WindowStateChange and watched.isMinimized()
            ):
                self.dismiss()
            elif event.type() == QEvent.Resize and self.isVisible():
                self.place()
        return False

    def dismiss(self):
        w = self.parentWidget()
        w.removeEventFilter(self)
        if w.notice.toast is self:
            w.notice.toast = None
        self.timer.stop()
        self.hide()
        self.deleteLater()

    def enterEvent(self, event):
        self.hovered = True
        self.pause(True)
        super().enterEvent(event)

    def leaveEvent(self, event):
        self.hovered = False
        focus = QApplication.focusWidget()
        self.pause(bool(focus and self.isAncestorOf(focus)))
        super().leaveEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton and self.rect().contains(
            event.position().toPoint()
        ):
            self.open_message()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def count(self):
        current = time.monotonic()
        if not self.paused:
            self.remaining -= (current - self.last) * 1000
            self.progress.setValue(max(0, int(self.remaining)))
            if self.remaining <= 0 or not self.parentWidget().isVisible():
                self.dismiss()
        self.last = current


def toast(w, n, message):
    """One non-blocking, owner-bound card. Hidden windows use the tray instead."""
    if w.notice.toast:
        w.notice.toast.dismiss()
    if not message.endpoint and (message.event_id or message.status.name == "DISK"):
        message.endpoint = w.log_key(n)
    card = w.notice.toast = Toast(w, message)
    card.setStyleSheet(
        "QFrame#eventToast{background:"
        + ("#172439" if ui.DARK else "white")
        + ";border:1px solid "
        + ("#48648F" if ui.DARK else "#B8CAEB")
        + ";border-radius:12px;}"
    )
    b = layout(card, True, (16, 12, 16, 8), 7)
    head = frame(b, gap=9)
    graphic = label(head, "")
    accent = TEAL if message.status.success else ui.RED
    graphic.setPixmap(ui.icon(message.symbol, accent, 20).pixmap(20, 20))
    graphic.setFixedSize(36, 36)
    graphic.setAlignment(Qt.AlignCenter)
    tint = QColor(tone(accent))
    graphic.setStyleSheet(
        f"background:rgba({tint.red()},{tint.green()},{tint.blue()},24);border-radius:10px"
    )
    info = frame(head, vertical=True, gap=3, stretch=1)
    title = tr(message.status.value)
    source = message.repository or message.account
    if message.status.name == "POLICY" and message.repository:
        title, source = message.repository, title
    card.title = label(info, "", 15, INK, 650)
    card.title.setAccessibleName(title)
    card.source = label(info, "", 12, GRAY)
    card.source.setAccessibleName(
        "  ·  ".join([message.name, source, message.timestamp[-8:]])
    )
    button(head, "", card.dismiss, "icon", "closeNotice", tr("关闭"))
    card.body = label(b, "", 13, INK)
    card.body.setVisible(bool(message.detail))
    bar = frame(b)
    bar.addStretch()
    button(
        bar,
        tr("查看异常详情" if message.event_id else "查看详情"),
        card.open_message,
        "link",
        "right",
    )
    card.progress = QProgressBar()
    card.progress.setRange(0, 5000)
    card.progress.setTextVisible(False)
    card.progress.setFixedHeight(3)
    card.progress.setStyleSheet(
        "QProgressBar{border:none;background:rgba(118,135,169,.18);}"
        "QProgressBar::chunk{background:"
        + tone(TEAL if message.status.success else BLUE)
        + ";}"
    )
    card.progress.setValue(5000)
    b.addWidget(card.progress)
    card.place()
    card.show()
    card.timer.start(50)
