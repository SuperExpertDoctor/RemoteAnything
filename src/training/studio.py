"""TensorBoard directories have independent native and browser views."""

import time
import statistics
from PySide6.QtGui import QColor
from visual import tone
from shiboken6 import isValid
from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QGridLayout,
    QFrame,
    QLineEdit,
    QTreeWidget,
    QTreeWidgetItem,
    QSlider,
    QScrollArea,
    QMessageBox,
    QTableWidget,
    QTableWidgetItem,
    QHeaderView,
    QAbstractItemView,
)
from i18n import tr
from dialogs import choice
from visual import (
    label,
    frame,
    button,
    icon,
    layout,
    line,
    GRAY,
    TEAL,
    BLUE,
    INK,
    RED,
    badge,
)
from .model import stats
from . import cache, controls
from .chart import Chart, when, num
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


def open_research(w, n, j=None, path=None):
    from research import open_tools

    open_tools(w, n, j, path=path)


class Studio(Service):
    def __init__(self, w):
        super().__init__(w)
        self.charts = []
        self.watch = None
        self.table = None
        self.page = 0
        self.last_width = 0
        self.compact = False
        self.viewing = False
        self.mode_key = None
        self.links = False
        self.limit = 2000
        self.active_key = None
        self.status_label = None

    def research(self, nodes):
        job = self.selected.get(self.w.filter)
        target = next((n for n in nodes if job in n.jobs), None)
        if target is None:
            target = next((n for n in nodes if n.active), None)
        if target and target.active:
            open_research(self.w, target, job if job in target.jobs else None)
        else:
            QMessageBox.information(
                self.w, tr("科研工具"), tr("请先连接 SSH，再管理 TensorBoard 任务。")
            )

    def tick(self):
        super().tick()
        if (
            self.w.page == 1
            and self.w.screens.currentWidget() is self.w.root
            and (
                (self.w.scroll.width() < 820) != self.compact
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

    def color(self, src, run):
        return (
            src.config.get("colors", {}).get(run)
            or COLORS[src.runs.index(run) % len(COLORS)]
        )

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
        self.current.config[key] = value
        if key == "elapsed":
            self.current.cursor = self.current.zoom = None
        self.save_view()

    def select(self, n, j):
        self.selected[self.w.filter] = j
        self.comparing.clear()
        self.w.render(False)

    def switch(self, use_link):
        self.prefs.setValue("linkView/" + self.mode_key, use_link)
        self.w.render(False)

    def show(self, nodes):
        w = self.w
        self.compact = w.scroll.width() < 820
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
        source = frame(w.stack, "card", True, (16, 10, 14, 9), 3)
        row = frame(source, gap=8)
        combo = QComboBox()
        combo.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        combo.setMinimumContentsLength(4)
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
                    "QPushButton {min-height:29px;padding:0 12px;border-radius:7px;}"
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
        path.setCursorPosition(0)
        path.setReadOnly(True)
        path.setStyleSheet(
            f"QLineEdit{{border:none;background:transparent;padding:0 6px;color:{tone(GRAY)};min-height:24px;}}"
        )
        row.addWidget(path, 1)
        self.status_label = label(row, self.status_text(s), 12, GRAY, 500)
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
        self.watch = None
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
        if s.focus not in s.tags:
            s.focus = None
        head = frame(w.stack, gap=7)
        tags = self.visible_tags(s)
        label(head, tr("实验对比") if s.focus else tr("指标概览"), 17, INK, 650)
        self.watch = label(head, "", 12, BLUE, 600, 1)
        button(
            head,
            tr("对比来源") if self.compact else tr("跨服务器对比"),
            lambda: controls.compare_sources(self),
            "",
            "all",
        )
        button(
            head,
            "" if self.compact else tr("指标提醒"),
            lambda: self.rules(s.focus or tags[0]),
            "",
            "bell",
            tr("指标提醒"),
        )
        button(
            head,
            tr("返回看板") if s.focus else tr("实验对比"),
            lambda: self.focus(s.focus or tags[0]),
            "primary",
            "chart",
        )
        if s.focus:
            tags = [s.focus]
        self.last_width = self.columns()
        columns = 1 if s.focus else min(len(tags), self.last_width)
        row = frame(w.stack, gap=12)
        self.filters(row, s)
        body = frame(row, vertical=True, gap=12, stretch=1)
        grid = QGridLayout()
        grid.setSpacing(12)
        if len(tags) > columns * 2:
            # Keep the filters available while scrolling a long list of charts.
            pane = QScrollArea()
            pane.setFrameShape(QFrame.NoFrame)
            pane.setWidgetResizable(True)
            tiles = QFrame()
            grid.setContentsMargins(0, 0, 0, 0)
            tiles.setLayout(grid)
            pane.setWidget(tiles)
            tiles.setAutoFillBackground(False)
            body.addWidget(pane, 1)
            scrollbar = pane.verticalScrollBar()
            offset = s.grid_offset
            scrollbar.valueChanged.connect(lambda value: setattr(s, "grid_offset", value))
            QTimer.singleShot(0, pane, lambda: scrollbar.setValue(offset))
        else:
            body.addLayout(grid, 1)
        for column in range(columns):
            grid.setColumnStretch(column, 1)
        for i, tag in enumerate(tags):
            host = QFrame()
            host.setObjectName("card")
            line_index, column = divmod(i, columns)
            span = columns - column if i == len(tags) - 1 else 1
            grid.addWidget(host, line_index, column, 1, span)
            grid.setRowStretch(line_index, 1)
            box = layout(host, True, (13, 9, 12, 10), 4)
            title = frame(box, gap=10)
            name = self.caption(s, tag)
            title_label = label(title, name, 15, INK, 650)
            title_label.setMaximumWidth(250 if s.focus else 155)
            if name != tag:
                label(title, tag, 12, GRAY, 400, 1)
            else:
                title.addStretch()
            chart = Chart(self, s, tag)
            if s.focus:
                button(
                    title,
                    "",
                    lambda: self.zoom(None),
                    "icon",
                    "refresh",
                    tr("还原范围"),
                )
            if not s.focus:
                button(
                    title,
                    "",
                    lambda tag=tag: self.focus(tag),
                    "icon",
                    "open",
                    tr("放大 / 返回"),
                )
            self.chart_actions(title, chart)
            box.addWidget(chart, 1)
            chart.setMinimumHeight(
                (196 if s.focus else 158)
                + max(0, (len(chart.lines) - 2) // 2) * 25
            )
            self.charts.append(chart)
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
        fit = max(1, min(4, (self.w.scroll.width() - 222) // 340))
        default = self.prefs.value("train/columns", 0, type=int)
        return min(fit, opt.get("columns", default) or fit)

    def visible_tags(self, s):
        selected = s.config.get("tags", [])
        return ([t for t in selected if t in s.tags] or s.tags[:4])[:16]

    def filters(self, body, s):
        opt = s.config
        side = frame(body, "card", True, (11, 12, 11, 12), 7)
        side.parentWidget().setFixedWidth(184 if self.compact else 210)
        title = frame(side)
        label(title, tr("实验"), 14, INK, 650)
        title.addStretch()
        badge(title, str(len(self.chosen(s))) + " / " + str(len(s.runs)), 2)
        listbox = QTreeWidget()
        listbox.setHeaderHidden(True)
        listbox.setRootIsDecorated(False)
        listbox.setFixedHeight(30 * min(4, len(s.runs)) + 4)
        tree_style = (
            "QTreeWidget {border:none;outline:none;}QTreeWidget::item {height:29px;padding:0 3px;border-radius:5px;} QTreeWidget::item:hover,QTreeWidget::item:selected {background:rgba(70,105,213,0.09);color:"
            + tone(INK)
            + ";}"
        )
        listbox.setStyleSheet(tree_style)
        listbox.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        listbox.setVerticalScrollMode(QTreeWidget.ScrollPerPixel)
        for run in s.runs:
            item = QTreeWidgetItem(
                [
                    opt.get("aliases", {}).get(
                        run, run if run != "." else s.job.board.name
                    )
                ]
            )
            item.setData(0, Qt.UserRole, run)
            color = self.color(s, run)
            item.setIcon(0, icon("dot", color))
            if run in self.chosen(s):
                chip = QColor(color)
                chip.setAlpha(20)
                item.setBackground(0, chip)
            item.setCheckState(0, Qt.Checked if run in self.chosen(s) else Qt.Unchecked)
            listbox.addTopLevelItem(item)
        listbox.itemChanged.connect(lambda it, _: self.toggle_run(it))
        listbox.itemDoubleClicked.connect(
            lambda it, _: controls.edit_run(self, it.data(0, Qt.UserRole))
        )
        side.addWidget(listbox)
        line(side)
        title = frame(side)
        label(title, tr("显示指标"), 14, INK, 650)
        title.addStretch()
        badge(title, str(len(self.visible_tags(s))) + " / " + str(len(s.tags)), 2)
        search = QLineEdit()
        search.setPlaceholderText(tr("搜索名称或 Tag"))
        side.addWidget(search)
        tree = QTreeWidget()
        tree.setHeaderHidden(True)
        tree.setStyleSheet(tree_style)
        tree.setMinimumHeight(90)
        tree.setIndentation(13)
        tree.setVerticalScrollMode(QTreeWidget.ScrollPerPixel)
        groups = {}
        for tag in s.tags:
            key = tag.split("/")[0] if "/" in tag else tr("其他")
            if key not in groups:
                groups[key] = QTreeWidgetItem(tree, [key])
                groups[key].setExpanded(True)
            item = QTreeWidgetItem(groups[key], [self.caption(s, tag)])
            item.setData(0, Qt.UserRole, tag)
            item.setCheckState(
                0, Qt.Checked if tag in self.visible_tags(s) else Qt.Unchecked
            )

        def match(q):
            for k, g in groups.items():
                for i in range(g.childCount()):
                    it = g.child(i)
                    it.setHidden(
                        q.lower()
                        not in (it.text(0) + " " + it.data(0, Qt.UserRole)).lower()
                    )
                g.setHidden(all(g.child(i).isHidden() for i in range(g.childCount())))
                if q:
                    g.setExpanded(True)

        search.textChanged.connect(match)
        side.addWidget(tree, 1)
        tree.itemChanged.connect(
            lambda it, _: self.toggle_tag(
                it.data(0, Qt.UserRole), it.checkState(0) == Qt.Checked
            )
        )
        line(side)
        label(side, tr("曲线设置"), 14, INK, 650)
        self.axes = choice(
            [("Step", False), (tr("相对时间"), True)], opt.get("elapsed", False)
        )
        self.axes.activated.connect(
            lambda i: self.set_opt("elapsed", self.axes.currentData())
        )
        axis = frame(side)
        label(axis, tr("横轴"), 13, GRAY)
        axis.addWidget(self.axes, 1)
        raw = QCheckBox(tr("叠加原始值"))
        raw.setChecked(opt.get("raw", True))
        raw.toggled.connect(lambda on: self.set_opt("raw", on))
        side.addWidget(raw)
        method = choice(
            [
                ("EMA", "ema"),
                (tr("滑动平均"), "ma"),
                ("PCHIP", "pchip"),
                (tr("原始值"), "none"),
            ],
            opt.get("method", "ema"),
        )
        method.activated.connect(lambda i: self.set_opt("method", method.currentData()))
        side.addWidget(method)
        slider = QSlider(Qt.Horizontal)
        slider.setRange(0, 99)
        slider.setValue(int(opt.get("smooth", 0.6) * 100))
        bar = frame(side)
        bar.addWidget(slider, 1)
        self.amount = label(bar, f"{slider.value() / 100:.2f}", 12, BLUE, 600)
        slider.valueChanged.connect(self.smooth)
        slider.setEnabled(method.currentData() in ("ema", "ma"))

    def smooth(self, value):
        self.current.config["smooth"] = value / 100
        self.amount.setText(f"{value / 100:.2f}")
        self.store(self.current)
        self.refresh_charts()

    def toggle_run(self, it):
        runs = self.chosen(self.current)
        run = it.data(0, Qt.UserRole)
        if it.checkState(0) == Qt.Checked:
            if len(runs) >= 8:
                QMessageBox.information(
                    self.w, tr("实验"), tr("最多同时对比 8 条曲线。")
                )
                self.w.render()
                return
            runs.append(run)
        elif len(runs) > 1:
            runs.remove(run)
        self.set_opt("runs", runs)

    def toggle_tag(self, t, on):
        tags = self.visible_tags(self.current)
        if on and t not in tags:
            if len(tags) >= 16:
                QMessageBox.information(
                    self.w, tr("显示指标"), tr("同时最多显示 16 项指标。")
                )
                self.w.render()
                return
            tags.append(t)
        elif not on and t in tags and len(tags) > 1:
            tags.remove(t)
        self.current.focus = None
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
