"""TensorBoard directories have independent native and browser views."""

import statistics
import time
from dataclasses import dataclass
from html import escape

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QFrame,
    QGridLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QScrollArea,
    QSizePolicy,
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

from . import controls
from .chart import Chart, num, when
from .filters import Filters, check_style, chip
from .instances import Instances
from .model import stats
from .notebook import native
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


PAGE_SIZE = 16


@dataclass
class MetricScope:
    tags: list[str]
    shared: list[str]
    run_count: int


@dataclass
class SavedMetrics:
    kind: str
    runs: list[str]
    tags: list[str]
    mode: str
    path: str | None
    start: int
    query: str
    tree_offset: int
    grid_offset: int


class MetricCaption(QLabel):
    """Keep the differentiating suffix visible when tiles share a row."""

    def __init__(self, name, tag):
        super().__init__()
        self.name = name
        self.setAccessibleName(tag)
        self.setToolTip(f"<span>{escape(tag)}</span>")
        self.setTextFormat(Qt.PlainText)
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.setStyleSheet(f"font-size:15px;color:{tone(INK)};font-weight:650")

    def resizeEvent(self, event):
        self.setText(
            self.fontMetrics().elidedText(self.name, Qt.ElideMiddle, self.width())
        )
        super().resizeEvent(event)


class Studio(Service):
    def __init__(self, w):
        super().__init__(w)
        self.manager = Instances(self)
        self.website = None
        self.media = self.steps = self.inspector = None
        self.kinds = set()
        self.type_index = {}
        self.sources = []
        self.charts = []
        self.watch = None
        self.table = None
        self.page = 0
        self.last_width = 0
        self.compact = self.narrow = False
        self.viewing = False
        self.fill_page = False
        self.mode_key = None
        self.links = False
        self.limit = 2000
        self.active_key = None
        self.status_label = None
        self.pager = self.previous_metrics = self.next_metrics = self.metric_range = (
            None
        )
        self.filters = self.pane = self.grid = self.empty_metrics = self.metric_page = (
            None
        )
        self.filters_hidden = self.prefs.value("split/filtersHidden", False, type=bool)
        self.page_source = None

    def release(self, node):
        if self.media:
            self.media.clear()
        if self.website and self.website.job in node.jobs:
            self.website.dispose()
            self.website = None
        self.selected.pop(node, None)
        if hasattr(node, "notebook"):
            del node.notebook
        super().release(node)

    def clear(self):
        if self.website:
            self.website.dispose()
            self.website = None
        self.reset_page()
        super().clear()

    def release_website(self):
        if self.website and self.website.isHidden():
            self.website.dispose()
            self.website = None

    def reset_page(self):
        if self.media:
            self.media.suspend()
        self.steps = None
        self.type_index = {}
        self.kinds = set()
        if self.website:
            self.website.hide()
            self.website.setParent(self.w)
            QTimer.singleShot(0, self.w, self.release_website)
        self.manager.reset()
        self.sources = []
        self.comparing.clear()
        self.current = None
        if self.page_source and self.filters and isValid(self.filters):
            self.filters.remember(self.page_source)
            if self.pane and isValid(self.pane):
                self.page_source.grid_offset = self.pane.verticalScrollBar().value()
        self.pager = self.previous_metrics = self.next_metrics = self.metric_range = (
            None
        )
        self.filters = self.pane = self.grid = self.page_source = None
        self.empty_metrics = self.metric_page = None
        self.filter_button = None
        self.viewing = False
        self.fill_page = False
        self.charts = []
        self.status_label = self.table = self.watch = self.summary = self.amount = None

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
        if self.media and self.viewing and self.type_index:
            hidden = self.w.isMinimized() or not self.w.isVisible()
            if hidden and not self.media.suspended:
                self.media.suspend()
                for c in self.charts:
                    if isValid(c) and hasattr(c, "pause"):
                        c.pause()
            elif not hidden and self.media.suspended:
                self.media.resume()
                self.refresh_charts()
        if self.filters and isValid(self.filters) and self.filters.isVisible():
            height = self.w.scroll.viewport().height()
            if getattr(self.filters, "last_height", 0) != height:
                self.filters.last_height = height
                self.filters.fit_sections()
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
        if self.kind_of(tag) != "scalar":
            from .rich_data import KINDS, tag_text

            leaf = tag_text(tag).split("/")[-1]
            return leaf + " · " + tr(KINDS[self.kind_of(tag)])
        return src.config.get("styles", {}).get(tag, {}).get("name") or tr(
            TAGS.get(tag.lower(), tag)
        )

    def chosen(self, src):
        runs = src.runs
        chosen = [
            r
            for r in dict.fromkeys(src.config.get("runs", runs[:2]))
            if r in src.tags_by_run
        ]
        return chosen or runs[:1]

    def color(self, src, run, index=None):
        if index is None:
            index = src.runs.index(run)
        return src.config.get("colors", {}).get(run) or COLORS[index % len(COLORS)]

    def palette(self, i):
        return COLORS[i % len(COLORS)]

    def source_color(self, src):
        return self.palette(
            next((i for i, (_, j) in enumerate(self.manager.jobs) if j is src.job), 0)
        )

    def kind_of(self, tag):
        return self.type_index.get(tag, "scalar")

    def matching_kind(self, src, tags):
        if src.kind == "all":
            return tags
        kind = "histogram" if src.kind == "distribution" else src.kind
        return [t for t in tags if self.kind_of(t) == kind]

    def catalog(self, src):
        """All possible leaves, so switching runs can keep the mounted tree."""
        tags = (
            sorted({t for x in self.sources for t in x.tags})
            if len(self.sources) > 1
            else src.tags
        )
        return self.matching_kind(src, tags)

    def metric_scope(self, src):
        # Treat the same run name in two log directories as two participants.
        groups = [
            x.tags_by_run[run] for x in self.sources or [src] for run in self.chosen(x)
        ]
        tags = sorted(self.matching_kind(src, set().union(*groups)))
        shared = set.intersection(*groups) if len(groups) > 1 else set()
        return MetricScope(tags, [t for t in tags if t in shared], len(groups))

    def all_tags(self, src):
        return self.metric_scope(src).tags

    def switch_detail(self, tag):
        from .inspect_view import inspect

        inspect(self, self.current, tag)

    def display_options(self):
        from PySide6.QtWidgets import QDialog

        d = QDialog(self.w)
        d.setWindowTitle(tr("曲线设置"))
        controls = layout(d, False, 12, 6)
        self.curve_controls(controls, self.current)
        d.exec()
        d.deleteLater()

    def series(self, src, tag):
        sources = self.sources or [src]
        # Give each directory its first matching run before filling other slots.
        lines = []
        for i, x in enumerate(sources):
            runs = [r for r in self.chosen(x) if x.points.get((r, tag))]
            for rank, run in enumerate(runs):
                name = x.config.get("aliases", {}).get(run, run)
                if len(sources) > 1:
                    prefix = x.node.server.name + " / " if not self.w.filter else ""
                    name = (
                        prefix
                        + x.job.board.name
                        + (" / " + name if name != "." else "")
                    )
                elif name == ".":
                    name = x.job.board.name
                color = (
                    self.source_color(x)
                    if len(sources) > 1 and not rank
                    else self.color(x, run)
                )
                lines.append((rank, i, name, color, x.points[run, tag]))
        out = []
        used = set()
        for _, _, name, color, points in sorted(lines)[:8]:
            if color in used:
                color = next((c for c in COLORS if c not in used), color)
            used.add(color)
            out.append((name, color, points))
        return out

    def save_view(self):
        self.store(self.current)
        self.w.render()

    def set_opt(self, key, value):
        s = self.current
        if key == "tags":
            self.set_manual_tags(s, value)
            self.apply_metrics(s, start=0)
            return
        if key == "runs":
            self.change_runs(s, value)
            return
        s.config[key] = value
        if key == "elapsed":
            s.cursor = s.zoom = None
        self.store(s)
        self.refresh_charts()

    def select(self, n, j):
        if not native(j):
            return
        self.selected[self.w.filter] = j
        self.manager.open_board([(n, j)])

    def switch(self, use_link):
        if use_link:
            self.manager.show_tab(None)
        else:
            book = self.manager.book
            if book:
                token = next(
                    (t for t in reversed(book.entries) if t[0] == "chart"), None
                )
                if token:
                    self.manager.show_tab(token)
                    return
            chosen = [(n, j) for n, j in self.manager.selected() if native(j)]
            if chosen:
                self.manager.open_board(chosen[:8])

    def primary(self, n, j):
        """Keep other comparison directories and let the user return to the old tab."""
        if (
            not self.current
            or j is self.current.job
            or not native(j)
            or (n, j) not in self.manager.jobs
        ):
            return
        chosen = self.manager.selected()
        if (n, j) not in chosen:
            chosen = [
                (n, j) if job is self.current.job else (node, job)
                for node, job in chosen
            ]
        self.selected[self.w.filter] = j
        self.manager.open_board(chosen)

    def prepare(self, nodes):
        """Prune invalid tabs before rendering page-specific actions."""
        jobs = [(n, j) for n in nodes for j in n.jobs]
        self.mode_key = self.manager.bind(jobs)
        return self.manager.book.current is None

    def show(self):
        w = self.w
        self.compact, self.narrow = self.density()
        self.current = None
        self.comparing.clear()
        self.sources = []
        m = self.manager
        jobs = m.jobs
        if not jobs:
            return False
        tab = m.book.current
        self.links = tab is None
        self.fill_page = True
        m.tabs()
        if self.links:
            m.display()
            return True
        if tab[0] == "web":
            from .browser import show_website

            show_website(self, m.lookup[tab[1][0]][1], tab)
            return True
        chosen = m.selected()
        self.selected[w.filter] = m.lookup[m.book.primary.get(tab, tab[1][0])][1]
        for node, job in chosen:
            if src := self.get(node, job):
                self.sources.append(src)
                self.comparing.add(src)
        if len(self.sources) != len(chosen):
            label(w.stack, tr("已达到监视上限，请先关闭其他日志源的提醒。"), color=RED)
            return True
        prior = self.selected.get(w.filter)
        s = next((x for x in self.sources if x.job is prior), self.sources[0])
        self.current = s
        self.type_index = {
            t: v[-1][2]["kind"]
            for source in self.sources
            for (_, t), v in source.rich.items()
            if v
        }
        self.kinds = set(self.type_index.values())
        if any(source.points for source in self.sources):
            self.kinds.add("scalar")
        previous_kind = s.kind
        if self.type_index:
            if self.media is None:
                from .media import MediaPool

                self.media = MediaPool(w)
            # A refresh can rebuild this pane while the main window is in the
            # tray or minimized beneath the desktop mini-window.
            if w.isVisible() and not w.isMinimized():
                self.media.resume()
            else:
                self.media.suspend()
            if s.kind not in self.kinds and not (
                s.kind == "distribution" and "histogram" in self.kinds
            ):
                s.kind = "all"
            if s.config.get("elapsed") and s.kind != "scalar":
                s.cursor = s.zoom = None
            if s.kind != "scalar":
                s.config["elapsed"] = False
        else:
            s.kind = "all"
        if s.kind != previous_kind:
            s.metric_pages = None
            s.grid_offset = 0
        self.comparing.discard(s)
        n, j = s.node, s.job
        self.selected[w.filter] = j
        b = j.board
        self.limit = w.preferences.value("train/limit", 2000, type=int)
        self.viewing = True
        source = frame(w.stack, "card", pad=(12, 6, 12, 6), gap=7)
        combo = QComboBox()
        combo.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        combo.setMinimumContentsLength(4)
        combo.setObjectName("logDirectory")
        combo.setAccessibleName(tr("切换日志目录"))
        # List all running launch tasks on this server, not just the current comparison.
        failures = {x.job for x in self.sources if x.failure}
        folders = []
        from collections import Counter

        names = Counter(
            job.board.name for node, job in jobs if job.board.mode == "launch"
        )
        for pos, (node, job) in enumerate(jobs):
            if not native(job):
                continue
            name = (node.server.name + " / " if not w.filter else "") + job.board.name
            if names[job.board.name] > 1:
                name += "  ·  " + job.board.logdir
            if job in failures:
                name += "  ·  " + tr("读取失败")
            combo.addItem(icon("folder", self.palette(pos)), name)
            folders.append((node, job))
        combo.setCurrentIndex(folders.index((n, j)))
        combo.activated.connect(
            lambda i: self.primary(*folders[i]) if 0 <= i < len(folders) else None
        )
        source.addWidget(combo, 1)
        if not self.compact:
            path = QLineEdit(b.logdir)
            path.setReadOnly(True)
            path.setCursorPosition(len(b.logdir))
            path.setMinimumWidth(20)
            path.setStyleSheet(
                f"QLineEdit{{border:none;background:transparent;color:{tone(GRAY)};}}"
            )
            source.addWidget(path, 1)
        if not self.compact:
            self.watch = chip(source, "")
            self.watch.setAccessibleName(tr("最新 Step"))
        self.status_label = label(source, self.status_text(s), 12, GRAY, 500, 1)
        button(source, "", self.rescan, "icon", "refresh", tr("刷新"))
        button(source, tr("归档") if not self.compact else "",
            lambda:w.archive_experiments([(n,j)]), "link", "archive", tr("归档到本地")).setEnabled(n.active)
        button(
            source, tr("日志设置"), lambda: controls.settings(self), "link", "controls"
        )
        if s.failure:
            bar = frame(w.stack, "card", pad=10)
            label(bar, tr(s.failure), 13, RED, 500, 1, True)
            if s.blocked:
                button(bar, tr("改用本机解析"), self.allow_fallback, "link")
        if not self.catalog(s):
            s.metric_pages = None
            s.focus = None
            empty = frame(w.stack, "card", True, 32, 12)
            empty.addStretch()
            label(empty, b.logdir, 15, BLUE, 600, wrap=True).setAlignment(
                Qt.AlignCenter
            )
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
            if n.active and not j.worker and not j.recovery:
                button(empty, tr("编辑任务"), lambda: w.edit_task(n, j), "link", "edit")
            empty.addStretch()
            w.hint.setText(tr("内置看板通过 SSH 读取标量，切换标签不影响远端服务。"))
            return True
        self.repage(s)
        if s.focus not in self.visible_tags(s) or self.kind_of(s.focus) != "scalar":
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
        if self.type_index:
            from .rich_chart import types

            types(self, s, head)
        else:
            self.curve_controls(head, s)
        head.addStretch()
        if self.type_index and "scalar" in self.kinds:
            button(head, "", self.display_options, "icon", "controls", tr("曲线设置"))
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
        body = frame(row, vertical=True, gap=6 if w.window_dense else 12, stretch=1)
        if s.focus:
            host, chart = self.card(s, s.focus)
            self.charts = [chart]
            body.addWidget(host, 1)
        else:
            self.pager = pager = QFrame()
            bar = layout(pager, False, (0, 0, 0, 0), 6)
            self.metric_range = label(bar, "", 13, GRAY, 500, 1)
            self.previous_metrics = button(
                bar, "", lambda: self.turn_page(-1), "icon", "left", tr("上一页")
            )
            self.metric_page = label(bar, "", 12, INK, 500)
            self.next_metrics = button(
                bar, "", lambda: self.turn_page(1), "icon", "right", tr("下一页")
            )
            body.addWidget(pager)
            self.update_pager(s)
            self.pane = pane = QScrollArea()
            pane.setFrameShape(QFrame.NoFrame)
            pane.setWidgetResizable(True)
            pane.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
            pane.setMinimumHeight(155 if w.window_dense else 236)
            tiles = QFrame()
            self.grid = QGridLayout(tiles)
            self.grid.setSpacing(12)
            self.grid.setContentsMargins(0, 0, 0, 0)
            pane.setWidget(tiles)
            tiles.setAutoFillBackground(False)
            body.addWidget(pane, 1)
            self.empty_metrics = label(body, "", 14, GRAY, stretch=1, wrap=True)
            self.empty_metrics.setAlignment(Qt.AlignCenter)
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
                "QTableWidget {border:none;background:transparent;alternate-background-color:rgba(125,148,196,0.055);selection-background-color:rgba(65,104,210,0.1);} QTableWidget::item{border:0;padding:0 6px;} QHeaderView::section{border:none;padding:5px 6px;font-weight:500;}"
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
        if self.type_index and s.kind != "scalar":
            from .rich_chart import StepBar

            self.steps = StepBar(self, s)
            body.addWidget(self.steps)
            w.hint.setText(tr("按 Step 联动，显示该步或之前最近一次记录。"))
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
            self.repage(self.current)
            self.update_pager(self.current)
            self.arrange(self.current)

    def arrange(self, s):
        """Reflow existing tiles without replacing either scroll area or the filters."""
        tags = self.visible_tags(s)
        if not tags and not self.catalog(s):
            self.w.dirty = True
        self.empty_metrics.setVisible(not tags)
        self.pane.setVisible(bool(tags))
        if not tags:
            self.empty_metrics.setText(
                tr("所选实验没有共有指标")
                if s.metric_mode == "shared"
                else tr("所选实验没有此指标")
            )
        columns = max(1, min(len(tags), self.last_width))
        # Balance short grids (e.g. four metrics in two rows of two).
        rows = max(1, (len(tags) + columns - 1) // columns)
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
        if self.kind_of(tag) != "scalar":
            from .rich_chart import card

            return card(self, s, tag)
        host = QFrame()
        host.setObjectName("card")
        box = layout(host, True, (14, 10, 12, 10), 4)
        title = frame(box, gap=8)
        name = self.caption(s, tag)
        group, sep, leaf = tag.rpartition("/")
        if name == tag and sep:
            name = leaf or tag
        title.addWidget(MetricCaption(name, tag), 1)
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
        if not isinstance(chart, Chart):
            return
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

    def filter_width(self):
        return 214 if self.narrow else 246 if self.compact else 258

    def columns(self):
        opt = self.current.config
        reserved = 0 if self.filters_hidden else self.filter_width() + 12
        fit = max(1, min(4, (self.w.scroll.width() - reserved) // 340))
        default = self.prefs.value("train/columns", 0, type=int)
        return min(fit, opt.get("columns", default) or fit)

    def selected_tags(self, s, scope=None):
        """The complete selection. Only visible_tags is limited to one chart page."""
        scope = scope or self.metric_scope(s)
        if s.metric_mode == "shared" and scope.run_count > 1:
            return scope.shared
        if s.metric_mode in ("all", "shared"):
            return scope.tags
        selected = (
            s.config.get("tags", [])
            if s.kind == "all"
            else s.config.get("by_kind", {}).get(s.kind, [])
        )
        available = scope.tags
        valid = set(available)
        chosen = [t for t in dict.fromkeys(selected) if t in valid]
        if not chosen and self.type_index and s.kind == "all":
            for k in (
                "scalar",
                "video",
                "histogram",
                "image",
                "hparams",
                "text",
                "audio",
            ):
                found = next((t for t in available if self.kind_of(t) == k), None)
                if found:
                    chosen.append(found)
                if len(chosen) == 4:
                    break
        return chosen or available[:4]

    def visible_tags(self, s):
        if s.metric_pages:
            _, tags, start = s.metric_pages
            return list(tags[start : start + PAGE_SIZE])
        return self.selected_tags(s)[:PAGE_SIZE]

    def repage(self, s, start=None, path=None):
        """Rebuild pages from live keys, including additions and deletions on refresh."""
        scope = self.metric_scope(s)
        if s.metric_mode == "shared" and scope.run_count == 1:
            s.metric_mode = "all"
        tags = self.selected_tags(s, scope)
        if start is None and s.metric_pages:
            path, _, start = s.metric_pages
        s.metric_pages = None
        if len(tags) > PAGE_SIZE:
            start = min(max(0, start or 0), len(tags) - 1) // PAGE_SIZE * PAGE_SIZE
            s.metric_pages = path, tuple(tags), start
        return scope

    def curve_controls(self, bar, s):
        opt = s.config
        if not self.compact:
            label(bar, tr("横轴"), 13, INK, 500)
        axes = choice(
            [("Step", False), (tr("相对时间"), True)], opt.get("elapsed", False)
        )
        axes.setEnabled(not self.type_index or s.kind == "scalar")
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
        amount = self.amount = label(bar, f"{slider.value() / 100:.2f}", 13, BLUE, 600)
        self.amount.setMinimumWidth(34)
        slider.valueChanged.connect(self.smooth)

        def smoothing():
            enabled = method.currentData() in ("ema", "ma")
            slider.setEnabled(enabled)
            amount.setText(f"{slider.value() / 100:.2f}" if enabled else "—")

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
        if self.amount and isValid(self.amount):
            self.amount.setText(f"{value / 100:.2f}")
        self.store(self.current)
        self.refresh_charts()

    def toggle_run(self, it):
        s = self.current
        if not s or not s.runs:
            return
        runs = self.chosen(s)
        run = it.data(0, Qt.UserRole)
        if it.checkState(0) == Qt.Checked and run not in runs:
            if len(runs) >= 8:
                QMessageBox.information(
                    self.w, tr("实验"), tr("最多同时对比 8 条曲线。")
                )
                self.filters.sync(self, s)
                return
            runs.append(run)
        elif it.checkState(0) == Qt.Unchecked and run in runs and len(runs) > 1:
            runs.remove(run)
        else:
            self.filters.sync(self, s)
            return
        self.change_runs(s, runs)

    def change_runs(self, s, runs):
        before = self.metric_scope(s)
        picked = self.selected_tags(s, before)
        s.config["runs"] = runs
        after = self.metric_scope(s)
        # An all-metrics view grows with the union. Retain a manual subset
        # while at least one of its series is still present.
        if s.metric_mode == "shared":
            if after.run_count < 2:
                s.metric_mode = "all"
        elif len(picked) == len(before.tags) or set(picked).isdisjoint(after.tags):
            s.metric_mode = "all"
        else:
            allowed = set(after.tags)
            self.set_manual_tags(s, [tag for tag in picked if tag in allowed])
        start = None if picked == self.selected_tags(s, after) else 0
        self.apply_metrics(s, start=start, runs_changed=True)

    def remember_metrics(self, s):
        if s.previous_metrics and s.metric_mode != "manual":
            return
        path, _, start = s.metric_pages or (None, (), 0)
        s.previous_metrics = SavedMetrics(
            s.kind,
            self.chosen(s),
            self.selected_tags(s),
            s.metric_mode,
            path,
            start,
            self.filters.search.text(),
            self.filters.tags.verticalScrollBar().value(),
            self.pane.verticalScrollBar().value() if self.pane else s.grid_offset,
        )

    def restore_metrics(self):
        s = self.current
        if not s or not s.previous_metrics:
            return
        saved = s.previous_metrics
        s.previous_metrics = None
        s.config["runs"] = [r for r in saved.runs if r in s.runs] or self.chosen(s)
        changed_kind = s.kind != saved.kind
        s.kind = saved.kind
        if saved.mode == "manual":
            self.set_manual_tags(s, saved.tags)
        s.metric_mode = saved.mode
        self.filters.search.setText(saved.query)
        self.apply_metrics(
            s,
            start=saved.start,
            path=saved.path,
            runs_changed=True,
            overview=True,
            rebuild=changed_kind,
            offset=saved.grid_offset,
        )
        if self.filters:
            self.filters.restore_tree_position(saved.tree_offset)

    def open_run(self, run):
        s = self.current
        if not s or run not in s.runs:
            return
        self.remember_metrics(s)
        s.config["runs"] = [run]
        s.metric_mode = "all"
        self.filters.search.clear()
        self.apply_metrics(s, start=0, runs_changed=True, overview=True, offset=0)

    def select_all_metrics(self, shared=False):
        s = self.current
        if not s:
            return
        scope = self.metric_scope(s)
        if not (scope.shared if shared else scope.tags):
            return
        self.remember_metrics(s)
        s.metric_mode = "shared" if shared else "all"
        self.filters.search.clear()
        self.apply_metrics(s, start=0, overview=True, offset=0, persist=False)

    @staticmethod
    def set_manual_tags(s, tags):
        s.metric_mode = "manual"
        if s.kind == "all":
            s.config["tags"] = tags
        else:
            s.config.setdefault("by_kind", {})[s.kind] = tags

    def open_metrics(self, tags, path=None, start=0):
        s = self.current
        if not s or not tags:
            return
        available = set(self.all_tags(s))
        tags = [t for t in tags if t in available]
        if not tags:
            self.w.dirty = True
            return
        if not s.previous_metrics:
            self.remember_metrics(s)
        self.set_manual_tags(s, tags)
        self.apply_metrics(
            s, start=start, path=path, overview=path is not None, offset=0
        )

    def apply_metrics(
        self,
        s,
        *,
        start,
        path=None,
        runs_changed=False,
        overview=False,
        rebuild=False,
        offset=None,
        persist=True,
    ):
        scope = self.repage(s, start, path)
        tags = self.visible_tags(s)
        if offset is not None:
            s.grid_offset = offset
            s.cursor = None
            if self.pane:
                self.pane.verticalScrollBar().setValue(offset)
        if persist:
            self.store(s)
        if rebuild or (
            s.focus
            and (
                overview
                or not tags
                or (s.focus not in tags and self.kind_of(tags[0]) != "scalar")
            )
        ):
            s.focus = None
            self.w.render(False)
            return
        self.filters.sync(self, s, scope)
        self.update_pager(s)
        if s.focus and s.focus not in tags:
            s.focus = tags[0]
            previous = self.charts[0].parentWidget()
            body = previous.parentWidget().layout()
            host, chart = self.card(s, s.focus)
            body.replaceWidget(previous, host)
            previous.hide()
            previous.deleteLater()
            self.charts = [chart]
            self.compare()
        elif not s.focus and (not tags or [chart.tag for chart in self.charts] != tags):
            self.arrange(s)
        if runs_changed:
            self.refresh_charts()
        else:
            self.link()
        if self.pane and offset:
            pane = self.pane
            QTimer.singleShot(
                0, pane, lambda: pane.verticalScrollBar().setValue(offset)
            )

    def turn_page(self, direction):
        s = self.current
        if s and s.metric_pages:
            path, _, start = s.metric_pages
            self.apply_metrics(
                s,
                start=start + direction * PAGE_SIZE,
                path=path,
                offset=0,
                persist=False,
            )

    def update_pager(self, source):
        if not self.pager:
            return
        pages = source.metric_pages
        self.pager.setVisible(bool(pages))
        if not pages:
            return
        path, tags, start = pages
        last = min(len(tags), start + PAGE_SIZE)
        if source.metric_mode == "all":
            name = tr("全部指标")
        elif source.metric_mode == "shared":
            name = tr("共有指标")
        else:
            name = tr("已选指标") if path is None else path or tr("其他")
        name = self.metric_range.fontMetrics().elidedText(
            name, Qt.ElideMiddle, 86 if self.narrow else 148
        )
        self.metric_range.setText(f"{name}   ·   {start + 1}–{last} / {len(tags)}")
        page = start // PAGE_SIZE + 1
        total = (len(tags) + PAGE_SIZE - 1) // PAGE_SIZE
        self.metric_page.setText(
            f"{page} / {total}"
            if self.narrow
            else tr("第 {0} / {1} 页").format(page, total)
        )
        self.previous_metrics.setEnabled(start > 0)
        self.next_metrics.setEnabled(last < len(tags))

    def toggle_tag(self, t, on):
        s = self.current
        if t is None or not s or t not in self.all_tags(s):
            return
        tags = self.selected_tags(s)
        start = s.metric_pages[2] if s.metric_pages else 0
        if on and t not in tags:
            tags.append(t)
            new_start = (len(tags) - 1) // PAGE_SIZE * PAGE_SIZE
        elif not on and t in tags and len(tags) > 1:
            tags.remove(t)
            new_start = min(start, (len(tags) - 1) // PAGE_SIZE * PAGE_SIZE)
        else:
            self.filters.sync(self, s)
            return
        self.set_manual_tags(s, tags)
        self.apply_metrics(s, start=new_start, offset=0 if start != new_start else None)

    def pin(self, t):
        self.set_opt(
            "tags", [t] + [tag for tag in self.selected_tags(self.current) if tag != t]
        )

    def rescan(self):
        self.current.blocked = False
        for x in self.sources:
            x.next = 0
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
        if self.kind_of(t) != "scalar":
            return self.switch_detail(t)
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
        if self.media:
            self.media.seek(self.current.key, x)
        if self.watch and isValid(self.watch):
            participants = [(src, set(self.chosen(src))) for src in self.sources]
            latest = max(
                (
                    points[-1][0]
                    for src, runs in participants
                    for collection in (src.points, src.rich)
                    for (run, _), points in collection.items()
                    if run in runs and points
                ),
                default=0,
            )
            self.watch.setText(
                (("Step" if self.compact else tr("最新 Step")) + f"  {latest:,}")
                if x is None
                else when(x) if self.current.config.get("elapsed") else f"Step {x:,}"
            )
        if self.steps and isValid(self.steps):
            self.steps.sync()
        for chart in self.charts:
            if isValid(chart):
                if hasattr(chart, "sync_step"):
                    chart.sync_step()
                else:
                    chart.update()
        if self.inspector and isValid(self.inspector):
            self.inspector.linked()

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
                else "SFTP" if s.backend == "sftp" else tr("离线缓存")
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
        if self.steps and isValid(self.steps):
            self.steps.bounds()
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
                    else f"{val:,}" if k in ("step", "hit") else num(val)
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
