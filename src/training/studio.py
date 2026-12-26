"""TensorBoard directories have independent native and browser views."""

import statistics
import time

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QFrame,
    QGridLayout,
    QHeaderView,
    QLineEdit,
    QMessageBox,
    QScrollArea,
    QSlider,
    QTableWidget,
    QTableWidgetItem,
)
from shiboken6 import isValid

from dialogs import choice
from i18n import language, tr
from visual import (
    BLUE,
    GRAY,
    INK,
    RED,
    TEAL,
    button,
    frame,
    icon,
    label,
    layout,
    tone,
)

from . import cache, controls
from .chart import Chart, num, when
from .filters import Filters, check_style, chip
from .model import stats
from .service import Service

COLORS = [
    "#3862EA",
    "#009B89",
    "#F29146",
    "#985DE8",
    "#CC577F",
    "#628CA6",
    "#8B8B20",
    "#197CCA",
]
TAGS = {
    "train/loss": "训练损失",
    "val/loss": "验证损失",
    "train/lr": "学习率",
    "learning_rate": "学习率",
    "train/accuracy": "训练准确率",
    "val/accuracy": "验证准确率",
    "train/grad_norm": "梯度范数",
    "val/miou": "平均交并比",
    "train/reward": "奖励值",
    "train/kl": "KL 散度",
    "val/psnr": "峰值信噪比",
}


class Studio(Service):
    def __init__(self, w):
        super().__init__(w)
        self.charts = []
        self.watch = None
        self.table = None
        self.page = 0
        self.last_width = 0
        self.compact = self.narrow = False
        self.viewing = False
        self.mode_key = None
        self.links = False
        self.limit = 2000
        self.active_key = None
        self.status_label = None
        self.filters = self.pane = self.grid = None
        self.filters_hidden = self.prefs.value("split/filtersHidden", False, type=bool)
        self.page_source = None

    def reset_page(self):
        if self.page_source and self.filters and isValid(self.filters):
            self.filters.remember(self.page_source)
            if self.pane and isValid(self.pane):
                self.page_source.grid_offset = self.pane.verticalScrollBar().value()
        self.filters = self.pane = self.grid = self.page_source = None
        self.filter_button = None
        self.viewing = False
        self.charts = []
        self.status_label = self.table = self.watch = None

    def density(self):
        width = self.w.scroll.width()
        # Keep the controls reachable with longer translated labels.
        return (
            (width < 1140, width < 740)
            if language() == "en"
            else (width < 925, width < 680)
        )

    def tick(self):
        super().tick()
        if (
            self.w.page == 1
            and self.w.screens.currentWidget() is self.w.root
            and (
                self.density() != (self.compact, self.narrow)
                or (
                    self.viewing
                    and self.charts
                    and self.current
                    and self.last_width != self.columns()
                )
            )
        ):
            self.w.dirty = True

    def caption(self, src, tag):
        return src.config.get("styles", {}).get(tag, {}).get("name") or tr(
            TAGS.get(tag.lower(), tag)
        )

    def chosen(self, src):
        runs = src.runs
        chosen = [r for r in src.config.get("runs", runs[:2]) if r in runs]
        return chosen or runs[:1]

    def color(self, src, run, index=None):
        if index is None:
            index = src.runs.index(run)
        return src.config.get("colors", {}).get(run) or COLORS[index % len(COLORS)]

    def series(self, src, tag):
        out = []
        used = set()
        sources = [src] + sorted(self.comparing - {src}, key=lambda x: x.key)
        for source in sources:
            for run in self.chosen(source):
                values = source.points.get((run, tag), [])
                if not values:
                    continue
                name = source.config.get("aliases", {}).get(run, run)
                if name == ".":
                    name = source.job.board.name
                if len(sources) > 1:
                    name = (
                        f"{source.node.server.name} / {source.job.board.name} / {name}"
                    )
                color = self.color(source, run)
                if color in used:
                    color = next((c for c in COLORS if c not in used), color)
                used.add(color)
                out.append((name, color, values))
                if len(out) >= 8:
                    return out
        return out

    def save_view(self):
        self.store(self.current)
        self.w.render()

    def set_opt(self, key, value):
        s = self.current
        s.config[key] = value
        if key == "elapsed":
            s.cursor = s.zoom = None
        self.store(s)
        if key in ("runs", "tags"):
            self.filters.sync(self, s)
        if key == "tags":
            if s.focus and s.focus not in value:
                s.focus = value[0]
                previous = self.charts[0].parentWidget()
                body = previous.parentWidget().layout()
                host, chart = self.card(s, s.focus)
                body.replaceWidget(previous, host)
                previous.hide()
                previous.deleteLater()
                self.charts = [chart]
                self.compare()
                self.link()
            elif not s.focus:
                self.arrange(s)
        else:
            self.refresh_charts()

    def select(self, n, j):
        self.selected[self.w.filter] = j
        self.comparing.clear()
        self.w.render(False)

    def switch(self, use_link):
        self.prefs.setValue("linkView/" + self.mode_key, use_link)
        self.w.render(False)

    def show(self, nodes):
        w = self.w
        self.compact, self.narrow = self.density()
        self.charts = []
        self.table = self.status_label = None
        jobs = [(n, j) for n in nodes for j in n.jobs]
        if not jobs:
            return False
        prior = self.selected.get(w.filter)
        index = next((i for i, (_, j) in enumerate(jobs) if j is prior), 0)
        n, j = jobs[index]
        self.selected[w.filter] = j
        b = j.board
        k = cache.key(n, j)
        if self.mode_key != k:
            self.comparing.clear()
        self.mode_key = k
        self.links = b.mode == "forward" or self.prefs.value(
            "linkView/" + k,
            bool(j.worker) or self.prefs.value("train/link", False, type=bool),
            type=bool,
        )
        self.current = self.pool.get(k)
        if not self.links or self.current:
            self.current = self.get(n, j)
        source = frame(w.stack, "card", True, (14, 9, 12, 9), 4)
        row = frame(source, gap=8)
        combo = QComboBox()
        combo.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        combo.setMinimumContentsLength(2 if self.narrow else 4)
        combo.setStyleSheet(
            "QComboBox {font-size:16px;font-weight:650;border:none;padding:0 5px;background:transparent;}QComboBox:hover {border:1px solid #A3B4EF;border-radius:6px;}"
        )
        for node, job in jobs:
            combo.addItem(
                icon("folder", BLUE),
                ("" if w.filter else node.server.name + " / ") + job.board.name,
            )
        combo.setCurrentIndex(index)
        combo.activated.connect(lambda i: self.select(*jobs[i]))
        row.addWidget(combo, 1)
        if (
            b.mode == "launch"
            and not self.links
            and self.current
            and self.current.points
        ):
            self.watch = chip(row, "")
            self.watch.setAccessibleName(tr("最新 Step"))
        if b.mode == "launch":
            modes = frame(row, "settingGroup", pad=3, gap=2)
            for name, link, glyph in (
                ("内置看板", False, "chart"),
                ("TensorBoard 链接", True, "open"),
            ):
                selected = link == self.links
                btn = button(
                    modes,
                    tr(name),
                    lambda k=link: self.switch(k),
                    "primary" if selected else "link",
                    glyph,
                )
                btn.setStyleSheet(
                    "QPushButton {min-height:29px;padding:0 6px;border-radius:7px;}"
                    if self.narrow
                    else "QPushButton {min-height:29px;padding:0 12px;border-radius:7px;}"
                )
                btn.setCheckable(True)
                btn.setChecked(selected)
        menu = button(
            row,
            "",
            lambda: w.board_menu(n, j, menu),
            "icon",
            "more",
            tr("管理监视任务"),
        )
        if self.links:
            w.hint.setText(tr("服务和看板独立运行。切换视图会保留端口映射。"))
            card = frame(w.stack, "card", True, 18, 14)
            w.job_card(card, n, j)
            return True
        s = self.current
        if not s:
            label(w.stack, tr("已达到监视上限，请先关闭其他日志源的提醒。"), color=RED)
            return True
        self.limit = w.preferences.value("train/limit", 2000, type=int)
        self.viewing = True
        row = frame(source, gap=7)
        path = QLineEdit(b.logdir)
        path.setAccessibleName(tr("日志目录"))
        path.setMinimumWidth(40)
        path.setCursorPosition(0)
        path.setReadOnly(True)
        path.setStyleSheet(
            f"QLineEdit{{border:none;background:transparent;padding:0 6px;color:{tone(GRAY)};min-height:24px;}}"
        )
        row.addWidget(path, 1)
        self.status_label = label(row, self.status_text(s), 12, GRAY, 500)
        self.status_label.setMinimumWidth(70)
        button(row, "", self.rescan, "icon", "refresh", tr("刷新")).setStyleSheet(
            "min-height:23px;"
        )
        button(
            row, tr("日志设置"), lambda: controls.settings(self), "link", "controls"
        ).setStyleSheet("min-height:23px;")
        if s.failure:
            bar = frame(w.stack, "card", pad=10)
            label(bar, tr(s.failure), 13, RED, 500, 1, True)
            if s.blocked:
                button(bar, tr("改用本机解析"), self.allow_fallback, "link")
        if not s.points:
            empty = frame(w.stack, "card", True, 32, 12)
            label(empty, b.logdir, 15, BLUE, 600, wrap=True)
            msg = (
                "正在扫描事件文件…"
                if not s.timestamp and not s.failure
                else "未发现可读取的标量，请检查目录、写入状态或访问权限。"
            )
            label(
                empty,
                tr(msg) if n.active else tr("请先连接 SSH，再管理 TensorBoard 任务。"),
                14,
                GRAY,
                wrap=True,
            )
            if n.active and not j.worker:
                button(empty, tr("编辑任务"), lambda: w.edit_task(n, j), "link", "edit")
            w.hint.setText(tr("内置看板通过 SSH 读取标量，无需启动 TensorBoard。"))
            return True
        if self.comparing:
            label(
                w.stack,
                tr("对比来源")
                + " · "
                + " / ".join(
                    x.node.server.name
                    + " · "
                    + x.job.board.name
                    + " ("
                    + self.status_text(x)
                    + ")"
                    for x in self.comparing
                ),
                12,
                GRAY,
                wrap=True,
            )
        if s.focus not in self.visible_tags(s):
            s.focus = None

        def on_metric(action):
            # The reader may have cleared the data just before a queued redraw.
            if self.current is s and (tags := self.visible_tags(s)):
                action(s.focus if s.focus in tags else tags[0])

        head = frame(w.stack, gap=5 if self.narrow else 7)
        self.filter_button = button(
            head, "" if self.compact else tr("筛选"), self.toggle_filters, "", "filter"
        )
        self.filter_button.setCheckable(True)
        if not self.compact:
            head.addSpacing(5)
        self.filter_button.setStyleSheet("""
            QPushButton {padding:0 8px;}
            QPushButton:checked {background:rgba(80,115,235,0.10);
                border:1px solid rgba(80,115,235,0.32);}
            QPushButton:hover {background:rgba(80,115,235,0.18);}
        """)
        self.update_filter_button()
        self.curve_controls(head, s)
        head.addStretch()
        button(
            head,
            "" if self.compact else tr("跨服务器对比"),
            lambda: controls.compare_sources(self),
            "",
            "all",
            tr("跨服务器对比"),
        )
        button(
            head,
            "" if self.compact else tr("指标提醒"),
            lambda: on_metric(self.rules),
            "",
            "bell",
            tr("指标提醒"),
        )
        action = tr("返回看板") if s.focus else tr("实验对比")
        button(
            head,
            "" if self.narrow else action,
            lambda: on_metric(self.focus),
            "primary",
            "left" if s.focus else "chart",
            action,
        )
        self.last_width = self.columns()
        row = frame(w.stack, gap=12)
        self.page_source = s
        self.filters = Filters(self, s)
        row.addWidget(self.filters)
        self.filters.setHidden(self.filters_hidden)
        body = frame(row, vertical=True, gap=12, stretch=1)
        if s.focus:
            host, chart = self.card(s, s.focus)
            self.charts = [chart]
            body.addWidget(host, 1)
        else:
            self.pane = pane = QScrollArea()
            pane.setFrameShape(QFrame.NoFrame)
            pane.setWidgetResizable(True)
            pane.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
            pane.setMinimumHeight(236)
            tiles = QFrame()
            self.grid = QGridLayout(tiles)
            self.grid.setSpacing(12)
            self.grid.setContentsMargins(0, 0, 0, 0)
            pane.setWidget(tiles)
            tiles.setAutoFillBackground(False)
            body.addWidget(pane, 1)
            self.arrange(s)
            if s.grid_offset:
                QTimer.singleShot(
                    0, pane, lambda: pane.verticalScrollBar().setValue(s.grid_offset)
                )
        if s.focus:
            report = frame(body, "card", True, (15, 10, 15, 12), 8)
            banner = frame(report, gap=6)
            label(banner, tr("实验统计"), 15, INK, 650)
            label(
                banner,
                tr("原始值 · 最近 100 点统计均值与标准差"),
                12,
                GRAY,
                400,
                1,
                self.compact,
            )
            self.table = QTableWidget()
            self.table.setFrameShape(QFrame.NoFrame)
            self.table.setShowGrid(False)
            self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
            self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
            self.table.setAlternatingRowColors(True)
            self.table.setFocusPolicy(Qt.NoFocus)
            self.table.setStyleSheet(
                "QTableWidget {border:none;background:transparent;alternate-background-color:rgba(125,148,196,0.055);selection-background-color:rgba(65,104,210,0.1);} QTableWidget::item{border:0;padding:0 6px;} QHeaderView::section{background:rgba(125,148,196,0.11);border:none;padding:5px 6px;color:"
                + tone(GRAY)
                + ";font-weight:500;}"
            )
            self.table.verticalHeader().setDefaultSectionSize(35)
            self.table.verticalHeader().hide()
            report.addWidget(self.table)
            self.summary = label(report, "", 12, GRAY, wrap=self.compact)
            self.compare()
        w.hint.setText(
            tr("拖动读数 · Shift 框选 · 双击还原 · 右键导出")
            if self.compact
            else tr(
                "浅线为原始值 · 拖动联动读数，@ 标出最近采样位置 · Shift 框选 · 双击还原 · 右键导出"
            )
        )
        self.link()
        return True

    def update_filter_button(self):
        self.filter_button.setChecked(not self.filters_hidden)
        self.filter_button.setIcon(
            icon("filter", GRAY if self.filters_hidden else BLUE)
        )
        self.filter_button.setAccessibleName(
            tr("展开实验与指标") if self.filters_hidden else tr("收起实验与指标")
        )

    def toggle_filters(self):
        self.filters_hidden = not self.filters_hidden
        self.prefs.setValue("split/filtersHidden", self.filters_hidden)
        self.update_filter_button()
        self.filters.setHidden(self.filters_hidden)
        self.last_width = self.columns()
        if self.grid and self.current:
            self.arrange(self.current)

    def arrange(self, s):
        """Reflow existing tiles without replacing either scroll area or the filters."""
        tags = self.visible_tags(s)
        if not tags:
            self.w.dirty = True
            return
        columns = min(len(tags), self.last_width)
        # Balance short grids (e.g. four metrics in two rows of two).
        rows = (len(tags) + columns - 1) // columns
        columns = (len(tags) + rows - 1) // rows
        grid = self.grid
        previous = {chart.tag: chart for chart in self.charts}
        for chart in self.charts:
            card = chart.parentWidget()
            grid.removeWidget(card)
            if chart.tag not in tags:
                card.hide()
                card.deleteLater()
        for i in range(grid.columnCount()):
            grid.setColumnStretch(i, 0)
        for i in range(grid.rowCount()):
            grid.setRowStretch(i, 0)
        for column in range(columns):
            grid.setColumnStretch(column, 1)
        self.charts = []
        for i, tag in enumerate(tags):
            chart = previous.get(tag)
            if chart:
                host = chart.parentWidget()
            else:
                host, chart = self.card(s, tag)
            row, column = divmod(i, columns)
            span = columns - column if i == len(tags) - 1 else 1
            grid.addWidget(host, row, column, 1, span)
            grid.setRowStretch(row, 1)
            self.charts.append(chart)

    def card(self, s, tag):
        host = QFrame()
        host.setObjectName("card")
        box = layout(host, True, (14, 10, 12, 10), 4)
        title = frame(box, gap=8)
        name = self.caption(s, tag)
        group, sep, leaf = tag.partition("/")
        if name == tag and sep:
            name = leaf or tag
        caption = label(title, name, 15, INK, 650, 1)
        caption.setAccessibleName(tag)
        if sep:
            text = group if name == leaf else tag
            pill = chip(title, text, group in ("val", "eval"))
            pill.setAccessibleName(tag)
            pill.setText(
                pill.fontMetrics().elidedText(
                    text, Qt.ElideMiddle, 112 if s.focus else 90
                )
            )
        chart = Chart(self, s, tag)
        if s.focus:
            button(
                title, "", lambda: self.zoom(None), "icon", "refresh", tr("还原范围")
            )
        else:
            button(
                title, "", lambda: self.focus(tag), "icon", "open", tr("放大 / 返回")
            )
        self.chart_actions(title, chart)
        box.addWidget(chart, 1)
        self.size_chart(chart)
        return host, chart

    def size_chart(self, chart):
        chart.setMinimumHeight(
            (196 if chart.src.focus else 158) + max(0, (len(chart.lines) - 2) // 2) * 25
        )

    def chart_actions(self, box, chart):
        b = button(
            box,
            "",
            lambda: chart.menu(b.mapToGlobal(b.rect().bottomLeft())),
            "icon",
            "more",
            tr("图表操作"),
        )
        b.setFixedWidth(24)

    def columns(self):
        opt = self.current.config
        reserved = 0 if self.filters_hidden else (202 if self.compact else 236)
        fit = max(1, min(4, (self.w.scroll.width() - reserved) // 340))
        default = self.prefs.value("train/columns", 0, type=int)
        return min(fit, opt.get("columns", default) or fit)

    def visible_tags(self, s):
        selected = s.config.get("tags", [])
        available = s.tags
        return ([t for t in selected if t in available] or available[:4])[:16]

    def curve_controls(self, bar, s):
        opt = s.config
        if not self.compact:
            label(bar, tr("横轴"), 13, INK, 500)
        axes = choice(
            [("Step", False), (tr("相对时间"), True)], opt.get("elapsed", False)
        )
        axes.setAccessibleName(tr("横轴"))
        axes.activated.connect(lambda _: self.set_opt("elapsed", axes.currentData()))
        if self.narrow:
            axes.setMaximumWidth(88)
        bar.addWidget(axes)
        if not self.compact:
            bar.addSpacing(6)
            label(bar, tr("平滑"), 13, INK, 500)
        method = choice(
            [
                ("EMA", "ema"),
                (tr("滑动平均"), "ma"),
                ("PCHIP", "pchip"),
                (tr("原始值"), "none"),
            ],
            opt.get("method", "ema"),
        )
        method.setAccessibleName(tr("平滑"))
        if self.narrow:
            method.setMaximumWidth(100)
        bar.addWidget(method)
        slider = QSlider(Qt.Horizontal)
        slider.setRange(0, 99)
        slider.setValue(round(opt.get("smooth", 0.6) * 100))
        slider.setAccessibleName(tr("平滑"))
        slider.setMinimumWidth(38)
        slider.setMaximumWidth(86 if self.compact else 126)
        slider.setStyleSheet("""
            QSlider::groove:horizontal {height: 5px; border-radius: 2px; background: rgba(131,153,192,0.27);}
            QSlider::sub-page:horizontal {background: #4669EC; border-radius: 2px;}
            QSlider::handle:horizontal {width: 11px; margin: -5px 0; border: 2px solid #4669EC;
                border-radius: 7px; background: white;}
            QSlider::handle:horizontal:focus {border-color: #008E82;}
            QSlider::sub-page:horizontal:disabled {background: #AAB5CB;}
            QSlider::handle:horizontal:disabled {border-color: #AAB5CB;}
        """)
        bar.addWidget(slider, 2)
        self.amount = label(bar, f"{slider.value() / 100:.2f}", 13, BLUE, 600)
        self.amount.setMinimumWidth(34)
        slider.valueChanged.connect(self.smooth)

        def smoothing():
            enabled = method.currentData() in ("ema", "ma")
            slider.setEnabled(enabled)
            self.amount.setText(f"{slider.value() / 100:.2f}" if enabled else "—")

        def change_method():
            smoothing()
            self.set_opt("method", method.currentData())

        method.activated.connect(change_method)
        smoothing()
        raw = QCheckBox(tr("原始值") if self.compact else tr("叠加原始值"))
        raw.setStyleSheet(check_style("QCheckBox") + "QCheckBox { spacing: 6px; }")
        raw.setChecked(opt.get("raw", True))
        raw.toggled.connect(lambda on: self.set_opt("raw", on))
        bar.addWidget(raw)

    def smooth(self, value):
        self.current.config["smooth"] = value / 100
        self.amount.setText(f"{value / 100:.2f}")
        self.store(self.current)
        self.refresh_charts()

    def toggle_run(self, it):
        if not self.current or not self.current.points:
            return
        runs = self.chosen(self.current)
        run = it.data(0, Qt.UserRole)
        if it.checkState(0) == Qt.Checked and run not in runs:
            if len(runs) >= 8:
                QMessageBox.information(
                    self.w, tr("实验"), tr("最多同时对比 8 条曲线。")
                )
                self.filters.sync(self, self.current)
                return
            runs.append(run)
        elif it.checkState(0) == Qt.Unchecked and run in runs and len(runs) > 1:
            runs.remove(run)
        self.set_opt("runs", runs)

    def toggle_tag(self, t, on):
        if t is None or not self.current or not self.current.points:
            return
        tags = self.visible_tags(self.current)
        if on and t not in tags:
            if len(tags) >= 16:
                QMessageBox.information(
                    self.w, tr("显示指标"), tr("同时最多显示 16 项指标。")
                )
                self.filters.sync(self, self.current)
                return
            tags.append(t)
        elif not on and t in tags and len(tags) > 1:
            tags.remove(t)
        self.set_opt("tags", tags)

    def pin(self, t):
        self.set_opt(
            "tags", [t] + [tag for tag in self.visible_tags(self.current) if tag != t]
        )

    def rescan(self):
        self.current.blocked = False
        self.current.next = 0
        self.tick()

    def allow_fallback(self):
        if self.w.ask(
            tr(
                "远端解析不可用。通过 SFTP 读取事件文件可能产生大量流量，是否仅本次改用本机解析？"
            )
        ):
            self.current.fallback = True
            self.rescan()

    def focus(self, t):
        self.current.focus = t if t != self.current.focus else None
        self.w.render(False)

    def style(self, t):
        controls.set_style(self, t)

    def rules(self, t):
        controls.set_rules(self, t)

    def link(self):
        if self.current is None:
            return
        x = self.current.cursor
        if self.watch and isValid(self.watch):
            latest = max(
                (points[-1][0] for points in self.current.points.values() if points),
                default=0,
            )
            self.watch.setText(
                (("Step" if self.compact else tr("最新 Step")) + f"  {latest:,}")
                if x is None
                else when(x)
                if self.current.config.get("elapsed")
                else f"Step {x:,}"
            )
        for chart in self.charts:
            if isValid(chart):
                chart.update()

    def zoom(self, r):
        self.current.zoom = r
        self.current.cursor = None
        self.refresh_charts()
        self.link()

    def status_text(self, s):
        if not s.node.active:
            return (
                tr("离线缓存")
                + " · "
                + (
                    time.strftime("%H:%M:%S", time.localtime(s.timestamp))
                    if s.timestamp
                    else "—"
                )
            )
        if s.failure:
            return tr("读取失败")
        if not s.timestamp:
            return tr("正在扫描事件文件…")
        return (
            (
                tr("远端解析")
                if s.backend == "remote"
                else "SFTP"
                if s.backend == "sftp"
                else tr("离线缓存")
            )
            + f"  ·  {s.files} "
            + tr("个文件")
            + " · "
            + time.strftime("%H:%M:%S", time.localtime(s.timestamp))
            + (" · " + tr("读取中") if s.backlog else "")
            + (" · " + s.status if s.status else "")
        )

    def refresh_charts(self):
        if not self.viewing or not self.current:
            return
        if self.status_label and isValid(self.status_label):
            self.status_label.setText(self.status_text(self.current))
        for chart in self.charts:
            if isValid(chart):
                chart.sync()
                self.size_chart(chart)
        self.link()
        if self.table and isValid(self.table):
            self.compare()

    def compare(self):
        chart = self.charts[0]
        table = self.table
        table.clearContents()
        table.setRowCount(len(chart.lines))
        target = next(
            (
                r
                for r in self.current.config.get("rules", [])
                if r["tag"] == chart.tag and r["target"]
            ),
            None,
        )
        keys = ["latest", "best", "step", "mean", "std"]
        headers = ["实验", "最新值", "最佳值", "最佳 Step", "均值", "标准差"]
        if target:
            keys.extend(["hit", "seconds"])
            headers.extend(["达标 Step", "耗时 (s)"])
        table.setColumnCount(len(headers))
        table.setHorizontalHeaderLabels([tr(k) for k in headers])
        latest = []
        for i, (name, color, samples) in enumerate(chart.lines):
            st = stats(samples, chart.high)
            item = QTableWidgetItem(icon("dot", color), name)
            table.setItem(i, 0, item)
            if not st:
                continue
            if target:
                hit = stats(samples, target["high"], target["value"])
                st.update({key: hit[key] for key in ("hit", "seconds")})
            latest.append(st["latest"] * chart.mult)
            for j, k in enumerate(keys, 1):
                val = st[k]
                if k in ("latest", "best", "mean", "std"):
                    val *= chart.mult
                item = QTableWidgetItem(
                    "—"
                    if val is None
                    else f"{val:,}"
                    if k in ("step", "hit")
                    else num(val)
                )
                item.setTextAlignment(Qt.AlignCenter)
                if k == "best":
                    item.setForeground(QColor(tone(TEAL)))
                    font = item.font()
                    font.setBold(True)
                    item.setFont(font)
                table.setItem(i, j, item)
        hh = table.horizontalHeader()
        hh.setMinimumSectionSize(78 if self.compact else 86)
        hh.setSectionResizeMode(QHeaderView.Stretch)
        hh.setSectionResizeMode(0, QHeaderView.Interactive)
        hh.resizeSection(0, min(235, max(126, int(table.width() * 0.22))))
        table.horizontalHeaderItem(0).setTextAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        table.setFixedHeight(min(272, 50 + len(chart.lines) * 35))
        self.summary.setVisible(len(latest) > 1)
        if len(latest) > 1:
            self.summary.setText(
                tr("前两项最新值之差")
                + "  "
                + num(latest[0] - latest[1])
                + chart.unit
                + "     ·     μ  "
                + num(statistics.fmean(latest))
                + "     σ  "
                + num(statistics.pstdev(latest))
            )
