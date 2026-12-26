"""Controls and charts for user-selected processes."""

from i18n import tr

import time
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QComboBox,
    QLineEdit,
    QMessageBox,
    QTreeWidget,
    QTreeWidgetItem,
    QHeaderView,
    QCheckBox,
    QWidget,
)
from visual import (
    BLUE,
    GRAY,
    INK,
    TEAL,
    VIOLET,
    Plot,
    button,
    frame,
    label,
    layout,
    line,
)
from curves import segment

MODES = {"name": "进程名称", "script": "脚本名称", "pid": "PID", "cwd": "工作目录"}
COLORS = (BLUE, TEAL, VIOLET, "#D78027", "#DA577C", "#3997C4", "#B362CE")


def change(w, n):
    n.host.tracked.clear()
    n.history.prune(n.server.watches)
    if n.conn:
        n.conn.rules = tuple(n.server.watches)
        n.conn.refresh.set()
    w.save()


def add_rule(w, n, mode, pattern):
    pattern = pattern.strip()
    rules = n.server.watches
    if (
        not pattern
        or len(pattern) > 256
        or (mode == "cwd" and not pattern.startswith(("/", "~/")))
        or (
            mode == "pid"
            and not (
                pattern.isascii() and pattern.isdigit() and 0 < int(pattern) < 2**31
            )
        )
    ):
        QMessageBox.warning(
            w,
            tr("检查输入"),
            tr("请输入进程名、脚本名、正整数 PID 或以 / 或 ~/ 开头的工作目录。"),
        )
        return
    if mode == "pid":
        pattern = str(int(pattern))
    rule = [mode, pattern]
    if rule not in rules:
        if len(rules) >= 16:
            QMessageBox.warning(
                w, tr("任务数量"), tr("每台服务器最多同时监视 16 条规则。")
            )
            return
        rules.append(rule)
    n.history.selected = rules.index(rule)
    change(w, n)


class WatchPanel:
    def __init__(self, w, n, card):
        self.n = n
        self.w = w
        self.h = n.history
        self.rules = n.server.watches
        line(card)
        row = frame(card)
        label(row, tr("进程存活监视"), 15, INK, 650, 1)
        label(row, tr("当前用户  ·  连续两次确认退出后记录日志"), 12, GRAY)
        row = frame(card)
        mode = QComboBox()
        for key, title in MODES.items():
            mode.addItem(tr(title), key)
        row.addWidget(mode)
        value = QLineEdit()
        value.setPlaceholderText(tr("进程名、脚本名、PID 或远端工作目录"))
        row.addWidget(value, 1)
        add = button(
            row,
            tr("添加监视"),
            lambda: add_rule(w, n, mode.currentData(), value.text()),
            "primary",
            "add",
        )
        value.returnPressed.connect(add.click)
        self.table = QTreeWidget()
        self.table.setHeaderLabels(
            [tr("监视方式"), tr("监视内容"), tr("匹配数量"), tr("运行状态"), tr("操作")]
        )
        self.table.setRootIsDecorated(False)
        self.table.header().setStretchLastSection(False)
        self.table.header().setSectionResizeMode(1, QHeaderView.Stretch)
        for col, width in [(0, 92), (2, 80), (3, 124), (4, 78)]:
            self.table.setColumnWidth(col, width)
        card.addWidget(self.table)
        self.combo = QComboBox()
        self.combo.setMinimumWidth(90)
        self.combo.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        for i, (key, pattern) in enumerate(self.rules):
            item = QTreeWidgetItem(
                self.table, [tr(MODES.get(key, key)), pattern, "0", tr("等待匹配"), ""]
            )
            item.setData(1, Qt.AccessibleDescriptionRole, pattern)
            cell = QWidget()
            button(layout(cell), tr("移除"), lambda i=i: self.remove(i), "link")
            self.table.setItemWidget(item, 4, cell)
            self.combo.addItem(f"{tr(MODES.get(key, key))}  ·  {pattern}")
        self.table.setVisible(bool(self.rules))
        self.table.setFixedHeight(34 + min(len(self.rules), 4) * 35)
        row = frame(card)
        label(row, tr("监视对象"), 13, GRAY)
        row.addWidget(self.combo, 1)
        self.combo.setPlaceholderText(tr("尚未添加任务"))
        self.combo.setEnabled(bool(self.rules))
        period = QComboBox()
        for t, text in [
            (60, tr("1 分钟")),
            (300, tr("5 分钟")),
            (1800, tr("30 分钟")),
            (3600, tr("1 小时")),
        ]:
            period.addItem(text, t)
        period.setCurrentIndex(period.findData(self.h.seconds))
        period.currentIndexChanged.connect(lambda _: self.period(period.currentData()))
        row.addWidget(period)
        self.detail = label(card, "", 12, GRAY, wrap=True)
        self.charts = []
        charts = frame(card, gap=12, stretch=1)
        for caption in (tr("GPU 显存占用"), tr("CPU 内存占用（RSS）")):
            side = frame(charts, "card", True, 10, 6, 1)
            head = frame(side)
            label(head, caption, 13, INK, 600, 1)
            total = label(head, "—", 13, BLUE, 600)
            plot = Plot(BLUE)
            plot.setMinimumHeight(140)
            side.addWidget(plot, 1)
            self.charts.append((total, plot))
        self.legend = frame(card)
        self.keys = None
        self.combo.currentIndexChanged.connect(self.select)
        self.table.itemClicked.connect(
            lambda item, _: self.combo.setCurrentIndex(
                self.table.indexOfTopLevelItem(item)
            )
        )
        self.combo.setCurrentIndex(min(self.h.selected, len(self.rules) - 1))
        self.refresh()

    def remove(self, i):
        if self.w.ask(tr("移除此条监视规则和曲线？运行中的进程会保留。")):
            self.rules.pop(i)
            change(self.w, self.n)

    def period(self, seconds):
        self.h.seconds = seconds
        self.refresh()

    def select(self, index):
        if index >= 0:
            self.h.selected = index
            self.refresh()

    def toggle(self, key):
        self.h.hidden.symmetric_difference_update({key})
        self.refresh()

    def refresh(self):
        from visual import clear

        h = self.h
        host = self.n.host
        if not self.rules:
            self.detail.setText(tr("添加监视后显示曲线，也可双击上方 GPU 进程。"))
        for i, rule in enumerate(self.rules):
            item = self.table.topLevelItem(i)
            values = [v for k, v in host.tracked.items() if k[0] == i]
            state = (
                "离线"
                if not self.n.active
                else "采样异常"
                if self.n.proc_error or not host.complete
                else "已退出"
                if not values and tuple(rule) in h.ended
                else "等待匹配"
                if not values
                else "近期活跃"
                if any(v["status"] == "近期活跃" for v in values)
                else values[0]["status"]
            )
            item.setText(2, str(len(values)))
            item.setText(3, tr(state))
            if i == h.selected:
                self.table.setCurrentItem(item)
                self.detail.setText(
                    host.detail(i) if values or state == "等待匹配" else tr(state)
                )
        chosen = tuple(self.rules[h.selected]) if self.rules else None
        keys = sorted(k for k in h.lines if k[0] == chosen)
        if keys != self.keys:
            self.keys = keys
            clear(self.legend)
            from PySide6.QtWidgets import QScrollArea

            scroll = QScrollArea()
            scroll.setWidgetResizable(True)
            scroll.setFixedHeight(38)
            scroll.setVisible(bool(keys))
            body = QWidget()
            row = layout(body, gap=14)
            for i, key in enumerate(keys):
                check = QCheckBox(f"PID {key[1]}")
                check.setStyleSheet(f"color:{COLORS[i % len(COLORS)]}")
                check.setChecked(key not in h.hidden)
                check.clicked.connect(lambda _, k=key: self.toggle(k))
                row.addWidget(check)
            row.addStretch()
            scroll.setWidget(body)
            self.legend.addWidget(scroll)
        for col, (display, plot) in enumerate(self.charts, 1):
            plot.end = h.time or time.time()
            plot.start = plot.end - h.seconds
            plot.traces = []
            current = []
            high = 1
            for i, k in enumerate(keys):
                if k in h.hidden:
                    continue
                points = h.lines[k]
                if points and points[-1][0] == h.time and points[-1][col] is not None:
                    current.append(points[-1][col])
                for g in segment(
                    [p for p in points if p[0] >= plot.start],
                    col,
                    self.n.server.interval * 2.5,
                ):
                    high = max(high, max(v for _, v in g))
                    # Bound paint work independently of sampling frequency.
                    stride = max(1, len(g) // 300)
                    values = g[:-1:stride] + [g[-1]]
                    plot.traces.append(
                        (f"PID {k[1]}  ", COLORS[i % len(COLORS)], values)
                    )
            unit = 1024 if high >= 1024 else 1
            plot.unit = " GiB" if unit > 1 else " MiB"
            plot.high = max(1, high * 1.12 / unit)
            if unit > 1:
                plot.traces = [
                    (tag, color, [(t, v / unit) for t, v in g])
                    for tag, color, g in plot.traces
                ]
            display.setText(
                f"{sum(current) / unit:.2f}" + plot.unit if current else "—"
            )
            plot.update()
