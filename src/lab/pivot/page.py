"""Desktop statistical designer. Work items own immutable inputs, never a live widget."""

from __future__ import annotations

import copy
import csv
import io
import statistics
import threading
import uuid
from dataclasses import dataclass, field
from pathlib import Path

from PySide6.QtCore import QIODevice, QSaveFile, Qt, QTimer
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QFileDialog,
    QGridLayout,
    QInputDialog,
    QMenu,
    QMessageBox,
    QSizePolicy,
    QWidget,
)

from i18n import language, tr
from visual import (
    BLUE,
    GRAY,
    INK,
    RED,
    TEAL,
    button,
    frame,
    label,
    layout,
    line,
)

from .. import archive
from ..controls import choice, scroller
from ..editor import Groups
from . import reports
from .dialogs import Detail, FieldDialog, MetricDialog
from .dimensions import DimensionDialog
from .engine import Cache, compute
from .fields import DropZone, Fields
from .grid import Grid
from .model import AXES, PRESETS, Metric, Plan, field_title, new_plan, presets
from .sources import read_archives, read_csv


# Keep the first-use preview and the downloadable UTF-8 template in sync.
EXAMPLE = (("A", (0.60, 0.75, 0.90)), ("B", (0.75, 0.80, 0.85)))
COLUMNS = ("run_id", "tag", "step", "value", "model")


def example_rows():
    for model, values in EXAMPLE:
        for step, value in enumerate(values, 1):
            yield (f"run_{model}", "eval/score", step * 100, f"{value:.2f}", model)


def write_example(path):
    buffer = io.StringIO(newline="")
    writer = csv.writer(buffer)
    writer.writerow((*COLUMNS, "benchmark", "env", "task", "lr", "seed"))
    for row in example_rows():
        writer.writerow((*row, "SMAC", "3m", "win", "0.001", "42"))
    raw = buffer.getvalue().encode("utf-8-sig")
    file = QSaveFile(str(path))
    if (
        not file.open(QIODevice.WriteOnly)
        or file.write(raw) != len(raw)
        or not file.commit()
    ):
        raise OSError(file.errorString())


@dataclass
class State:
    keys: list = field(default_factory=list)
    plan: Plan | None = None
    data: object = None
    cache: Cache = field(default_factory=Cache)
    undo: list = field(default_factory=list)
    redo: list = field(default_factory=list)
    paper: bool = False
    notice: str = ""

    def evict(self):
        self.cache = Cache()
        if self.data and not self.data.csv:
            self.data = None


def narrow(lab):
    return lab.width() < 1110 or language() == "en" and lab.width() < 1250


def open_dialog(d):
    d.setAttribute(Qt.WA_DeleteOnClose)
    d.open()


class Page(QWidget):
    def __init__(self, lab):
        super().__init__()
        self.lab = lab
        if not lab.pivot_state:
            lab.pivot_state = State([k for k in lab.selected if k in lab.stored])
        self.state = lab.pivot_state
        self.result = None
        self.started = False
        self.dead = False
        self.task = None
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Ignored)
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.setInterval(45)
        self.timer.timeout.connect(self.calculate)
        self.wrap = layout(self, True, 0, 9)
        self.landing = QWidget()
        self.empty = layout(self.landing, True, 0, 10)
        self.wrap.addWidget(self.landing, 1)
        self.studio = QWidget()
        self.wrap.addWidget(self.studio, 1)
        body = layout(self.studio, False, 0, 10)
        self.palette = Fields(self)
        body.addWidget(self.palette)
        right = frame(body, vertical=True, gap=9, stretch=1)
        self.zones = frame(right, "card", True, (8, 5, 8, 5), 0)
        matrix = QGridLayout()
        matrix.setSpacing(1)
        self.zones.addLayout(matrix)
        self.drop = {}
        for n, k in enumerate(AXES):
            self.drop[k] = DropZone(self, k)
            matrix.addWidget(self.drop[k], n // 2, n % 2)
        matrix.setColumnStretch(0, 1)
        matrix.setColumnStretch(1, 1)
        bar = frame(right, gap=4)
        self.show_fields = button(
            bar, "", self.field_menu, "icon", "layers", tr("字段库")
        )
        self.title = label(bar, "", 14, INK, 650, 1)
        button(bar, "", self.rename, "icon", "edit", tr("修改表名"))
        self.back = button(
            bar, "", lambda: self.history(False), "icon", "left", tr("撤销")
        )
        self.next = button(
            bar, "", lambda: self.history(True), "icon", "right", tr("重做")
        )
        self.preset = button(bar, tr("快速布局"), self.preset_menu, "link", "all")
        self.swap_button = button(bar, "", self.swap, "icon", "files", tr("交换行列"))
        self.settings = button(
            bar, "", self.display_menu, "icon", "controls", tr("表格显示")
        )
        self.mode = choice(
            bar, tr("论文表格"), self.toggle_paper, self.state.paper, glyph="log"
        )
        self.panel = frame(right, "card", True, (12, 8, 12, 7), 5, stretch=1)
        self.menu_bar = frame(self.panel, gap=5)
        self.metric_title = label(self.menu_bar, "", 13, INK, 650, 1)
        self.info = label(self.menu_bar, "", 12, GRAY, stretch=1)
        self.edit_btn = button(self.menu_bar, tr("曲线统计"), self.metrics, "", "chart")
        self.grid = Grid()
        self.grid.inspect.connect(self.inspect)
        self.panel.addWidget(self.grid, 1)
        self.caption = label(self.panel, "", 12, GRAY, wrap=True)
        line(self.panel)
        status = frame(self.panel, gap=4)
        self.status = label(status, "", 12, TEAL, stretch=1)
        self.issues = button(
            status, "", self.review, "link", "filter", tr("查看待选择与缺失")
        )
        self.best = label(status, tr("同行最优"), 12, TEAL, 600)
        for shortcut, fn in (
            (QKeySequence.StandardKey.Undo, lambda: self.history(False)),
            (QKeySequence.StandardKey.Redo, lambda: self.history(True)),
            (QKeySequence.StandardKey.Save, self.save_as),
            (QKeySequence.StandardKey.Copy, self.copy),
        ):
            sc = QShortcut(
                QKeySequence(shortcut),
                self.grid if shortcut == QKeySequence.StandardKey.Copy else self,
            )
            sc.setContext(Qt.WidgetWithChildrenShortcut)
            sc.activated.connect(fn)
        self.studio.hide()

    @property
    def plan(self):
        return self.state.plan

    @property
    def dataset(self):
        return self.state.data

    def buttons(self, header):
        self.message = label(header, "", 12, GRAY, stretch=1)
        self.choose_btn = button(header, tr("选择实验"), self.sources, "", "layers")
        self.save_btn = button(header, tr("保存方案"), self.save_as, "", "save")
        self.export_btn = button(
            header, tr("导出表格"), self.export_menu, "primary", "down"
        )
        self.more = button(header, "", self.more_menu, "icon", "more", tr("更多操作"))
        for b, t in [
            (self.choose_btn, "选择实验"),
            (self.save_btn, "保存方案"),
            (self.export_btn, "导出表格"),
        ]:
            b.setAccessibleName(tr(t))
            b.setVisible(self.dataset is not None)
        self.fit()

    def fit(self):
        if not hasattr(self, "save_btn"):
            return
        compact = self.width() < 900
        self.palette.setFixedWidth(215 if self.width() > 1210 else 183)
        self.palette.setVisible(not self.state.paper and not compact)
        self.zones.parentWidget().setVisible(not self.state.paper)
        self.show_fields.setVisible(compact and not self.state.paper)
        self.save_btn.setText("" if compact else tr("保存方案"))
        self.choose_btn.setText("" if self.width() < 670 else tr("选择实验"))
        self.export_btn.setText(tr("导出") if compact else tr("导出表格"))
        self.best.setVisible(not compact and bool(self.plan and self.plan.highlight))
        self.info.setVisible(self.width() >= 735)
        self.preset.setVisible(not self.state.paper)
        self.preset.setText("" if compact else tr("快速布局"))
        self.preset.setAccessibleName(tr("快速布局"))
        self.swap_button.setVisible(not self.state.paper)
        self.mode.setText(tr("返回制表") if self.state.paper else tr("论文表格"))
        self.mode.setChecked(self.state.paper)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.fit()

    def retire(self):
        self.dead = True
        self.timer.stop()
        if self.task:
            self.task.set()

    def refresh(self):
        if self.started or self.dead:
            return
        self.started = True
        self.save_btn.setEnabled(False)
        self.export_btn.setEnabled(False)
        if self.dataset is not None:
            self.rebuild()
        elif self.state.keys:
            self.load(self.state.keys, self.plan)
        else:
            self.welcome()

    def welcome(self, error=""):
        from visual import clear

        clear(self.empty)
        self.studio.hide()
        self.landing.show()
        _, box = scroller(self.empty)
        lead = frame(box, "card", True, 18, 10)
        label(lead, tr("从实验曲线创建多维统计表"), 18, INK, 650, wrap=True)
        label(
            lead,
            error
            or tr(
                "选择本地归档，按任务、模型与超参数排列行列。每个数值可追溯到一次运行的一条曲线。"
            ),
            13,
            RED if error else GRAY,
            wrap=True,
        )
        row = frame(lead)
        entries = self.archives()
        if entries:
            button(row, tr("选择实验"), self.sources, "primary", "layers")
        else:
            button(row, tr("导入目录"), self.lab.import_local, "primary", "folder")
        button(row, tr("导入长表"), self.csv_file, "", "folder")
        button(row, tr("打开方案"), self.load_json, "", "open")
        row.addStretch()
        if self.lab.live:
            button(lead, tr("从服务器归档"), self.lab.archive_jobs, "link", "archive")
        recent = frame(box, "card", True, 16, 8)
        header = frame(recent)
        label(header, tr("实验归档"), 15, INK, 650, 1)
        if entries:
            button(header, tr("导入目录"), self.lab.import_local, "link", "folder")
        else:
            label(
                recent,
                tr(
                    "请先导入 TensorBoard 目录，或导入带 run_id、tag、step、value 的 CSV 长表。"
                ),
                13,
                GRAY,
                wrap=True,
            )
            self.example(box)
        for k, r in list(entries.items())[:8]:
            line(recent)
            row = frame(recent)
            label(row, r["name"], 14, INK, 600, 1)
            label(row, r.get("origin") or tr("本地导入"), 12, GRAY, stretch=1)
            label(row, tr("{0} 次运行").format(r.get("runs", 0)), 12, GRAY)
            button(row, tr("制表"), lambda key=k: self.load([key]), "link", "all")
        if self.lab.book.get("tables"):
            saved = frame(box, "card", True, 16, 5)
            label(saved, tr("已保存的统计表"), 15, INK, 650)
            for t in self.lab.book["tables"]:
                button(
                    saved,
                    t["name"].replace("&", "&&"),
                    lambda item=t: self.lab.open_table(item),
                    "server",
                    "all",
                )

    def example(self, box):
        card = frame(box, "card", True, 16, 8)
        top = frame(card)
        label(top, tr("CSV 格式示例"), 15, INK, 650, 1)
        button(top, tr("保存示例 CSV"), self.save_example, "", "save")
        label(
            card,
            tr("每行一个采样点。前四列为必填项，模型、任务和超参数可作为行列维度。"),
            13,
            GRAY,
            wrap=True,
        )
        head = frame(card, "settingGroup", False, 8)
        for key in COLUMNS:
            label(head, key, 13, GRAY, 550, 3 if key == "tag" else 2)
        for index, values in enumerate(example_rows()):
            if index == 3:
                line(card)
            row = frame(card, pad=8)
            color = BLUE if index < 3 else TEAL
            for key, value in zip(COLUMNS, values):
                emph = key in ("model", "value")
                label(
                    row,
                    str(value),
                    13,
                    color if emph else INK,
                    600 if emph else 400,
                    3 if key == "tag" else 2,
                )
        line(card)
        for (name, values), color in zip(EXAMPLE, (BLUE, TEAL)):
            row = frame(card, pad=6)
            label(row, tr("模型") + " " + name, 13, color, 650, 2)
            label(
                row, tr("均值") + f"   {statistics.mean(values):.2f}", 13, INK, 550, 3
            )
            label(
                row,
                tr("样本方差") + f"   {statistics.variance(values):.4f}",
                13,
                INK,
                550,
                4,
            )

    def save_example(self):
        path = QFileDialog.getSaveFileName(
            self, tr("保存示例 CSV"), "example.csv", "CSV (*.csv)"
        )[0]
        if path:
            try:
                write_example(path)
            except OSError as e:
                QMessageBox.warning(self, tr("保存失败"), tr(str(e)))

    def archives(self):
        return {
            k: r
            for k, r in self.lab.entries(True).items()
            if not self.lab.project or r.get("project", "") == self.lab.project
        }

    def sources(self, reuse=False):
        entries = self.archives()
        if not entries:
            self.lab.import_local()
            return
        d = Groups(
            self, entries, [k for k in self.state.keys if k in entries], "选择实验归档"
        )
        try:
            if d.exec():
                keys = list(d.keys)
                p = None
                if reuse and self.plan:
                    p = copy.deepcopy(self.plan)
                    p.sources = keys
                    p.versions = {}
                    p.pins = {}
                    p.id = ""
                    p.overrides = {}
                    for m in p.metrics:
                        m.tags = {k: v for k, v in m.tags.items() if k in keys}
                self.load(keys, p)
        finally:
            d.deleteLater()

    def load(self, keys, plan=None, filename=None):
        if self.dead:
            return
        self.timer.stop()
        if self.task:
            self.task.set()
        token = self.task = threading.Event()
        self.message.setText(tr("正在读取实验数据…"))
        root = self.lab.root
        names = {k: v["name"] for k, v in self.lab.entries(True).items()}
        if not self.dataset:
            self.studio.hide()
            self.landing.show()
            if not self.empty.count():
                label(self.empty, tr("正在读取实验数据…"), 13, GRAY)

        def read():
            data = (
                read_csv(filename, cancel=token)
                if filename
                else read_archives(root, keys, token, names)
            )
            if plan and list(data.sources) != plan.sources:
                raise ValueError("长表内容与所保存的方案不一致")
            return data

        def ready(data):
            if self.dead or token.is_set():
                return
            old = plan and plan.versions and plan.versions != data.versions
            if (
                old
                and QMessageBox.question(
                    self,
                    tr("归档已更新"),
                    tr("归档版本有变化。使用最新数据重新计算并清除手动绑定？"),
                )
                != QMessageBox.Yes
            ):
                self.message.clear()
                if not self.dataset:
                    self.welcome()
                return
            p = copy.deepcopy(plan) if plan else new_plan(data)
            if old:
                p.pins.clear()
            p.versions = dict(data.versions)
            self.state.data = data
            self.state.keys = list(data.sources)
            self.state.plan = p
            self.state.undo.clear()
            self.state.redo.clear()
            self.state.paper = False
            notices = []
            if data.skipped:
                notices.append(tr("已跳过 {0} 个无效点").format(data.skipped))
            if data.warnings:
                notices.append(tr("部分归档含读取提示，请核对原始日志"))
            self.state.notice = "  ·  ".join(notices)
            self.rebuild()

        def fail(msg):
            if self.dead or token.is_set():
                return
            self.message.setText(tr("读取失败"))
            if self.dataset:
                QMessageBox.warning(self, tr("读取失败"), tr(msg))
            else:
                self.welcome(tr(msg))

        if not self.lab.w.ops.submit(
            ("pivot-source", uuid.uuid4().hex), read, ready, fail, owner=self
        ):
            fail("请稍后重试")

    def csv_file(self, plan=None):
        file = QFileDialog.getOpenFileName(
            self, tr("导入曲线长表"), "", "CSV / TSV (*.csv *.tsv)"
        )[0]
        if file:
            self.load([], plan, Path(file))

    def rebuild(self):
        if self.dead or self.dataset is None:
            return
        self.landing.hide()
        self.studio.show()
        for b in (self.choose_btn, self.save_btn, self.export_btn):
            b.show()
        p = self.plan
        self.title.setText(p.name)
        self.save_btn.setEnabled(True)
        self.fit()
        self.back.setEnabled(bool(self.state.undo))
        self.next.setEnabled(bool(self.state.redo))
        self.palette.populate()
        for zone in self.drop.values():
            zone.populate()
        self.metric_title.setText(
            p.metrics[0].title
            if len(p.metrics) == 1
            else tr("{0} 项指标 / 区间").format(len(p.metrics))
        )
        m = p.metrics[0]
        self.info.setText(
            m.scope()
            if len(p.metrics) == 1
            else "  ·  ".join(m.title for m in p.metrics)
        )
        self.caption.setText(
            (reports.conditions(p) + "  ·  " if self.state.paper and p.pick else "")
            + (
                "    /    ".join(
                    m.title
                    + " · "
                    + m.scope()
                    + " · "
                    + ", ".join(m.stat_title(k) for k in m.stats)
                    for m in p.metrics
                )
                if self.state.paper
                else "    ·    ".join(m.stat_title(k) for k in m.stats)
                if len(p.metrics) == 1
                else tr("各指标独立计算。点击单元格查看来源和统计区间。")
            )
        )
        self.caption.setMaximumHeight(54)
        self.message.setText(
            self.state.notice
            or (
                self.dataset.filename
                if self.dataset.csv
                else tr("{0} 组实验").format(len(self.dataset.sources))
            )
        )
        if self.task:
            self.task.set()
        self.result = None
        self.grid.busy(tr("正在计算…"))
        self.issues.hide()
        self.export_btn.setEnabled(False)
        self.status.setText(tr("正在计算…"))
        self.timer.start()

    def calculate(self):
        if self.dead:
            return
        token = self.task = threading.Event()
        data = self.dataset
        p = self.plan
        cache = self.state.cache

        def ready(result):
            if self.dead or token.is_set():
                return
            self.result = result
            self.grid.set_result(result, p, self.state.paper)
            self.export_btn.setEnabled(bool(result.cells))
            c = result.counts
            n = c["missing"] + c["range"]
            self.issues.setVisible(bool(c["conflict"] or n))
            self.issues.setText(tr("待选择 {0}  ·  缺失 {1}").format(c["conflict"], n))
            self.status.setText(
                tr("单曲线 {0}  ·  共 {1} 格").format(c["one"], len(result.cells))
            )

        def fail(msg):
            if self.dead or token.is_set():
                return
            self.grid.show_message(tr(msg))
            self.status.setText(tr("无法计算，请调整字段或重新读取"))

        if not self.lab.w.ops.submit(
            ("pivot-query", uuid.uuid4().hex),
            lambda: compute(data, p, token, cache),
            ready,
            fail,
            owner=self,
        ):
            fail("请稍后重试")

    def apply(self, p):
        if self.dead or p == self.plan:
            return
        if p.style == "pm" and any(m.stats != ["avg", "sd"] for m in p.metrics):
            p.style = "stack"
        try:
            p.validate()
        except ValueError as e:
            self.message.setText(tr(str(e)))
            return
        self.state.undo.append(self.plan)
        while (
            len(self.state.undo) > 30
            or len(self.state.undo) > 1
            and sum(
                len(h.pins)
                + sum(len(v) for v in h.overrides.values())
                + sum(len(v) for v in h.pick.values())
                for h in self.state.undo
            )
            > 65000
        ):
            self.state.undo.pop(0)
        self.state.redo.clear()
        self.state.plan = p
        self.rebuild()

    def history(self, forward):
        state = self.state
        source, target = (
            (state.redo, state.undo) if forward else (state.undo, state.redo)
        )
        if source:
            target.append(state.plan)
            state.plan = source.pop()
            self.rebuild()

    def move_field(self, key, zone, index=None, value=None):
        if not self.plan or not self.dataset or self.dead:
            return
        if value is None and zone == "layers":
            value = self.plan.pick.get(key) or self.dataset.values(key, self.plan)
            value = value[0]
        p = copy.deepcopy(self.plan)
        p.move(key, zone, index, value)
        self.apply(p)

    def swap(self):
        p = copy.deepcopy(self.plan)
        p.rows, p.cols = p.cols, p.rows
        p.pins.clear()
        self.apply(p)

    def configure(self, k, dest=None):
        open_dialog(FieldDialog(self, k, dest))

    def add_field(self, zone):
        menu = QMenu(self)
        menu.addAction(tr("编辑运行维度"), self.edit_runs)
        menu.addSeparator()
        for k in self.dataset.dimensions(self.plan):
            menu.addAction(
                field_title(k).replace("&", "&&"), lambda f=k: self.configure(f, zone)
            )
        self.popup(menu, self.drop[zone])

    def toggle_tag(self, tag):
        p = copy.deepcopy(self.plan)
        if any(m.tag == tag for m in p.metrics):
            p.metrics = [m for m in p.metrics if m.tag != tag]
            if not p.metrics:
                self.palette.populate()
                self.metrics()
                return
        elif len(p.metrics) < 16:
            p.metrics.append(
                Metric(tag, goal="min" if "loss" in tag.lower() else "max")
            )
        else:
            self.palette.populate()
            self.message.setText(tr("一张表最多配置 16 项指标或区间"))
            return
        self.apply(p)

    def edit_runs(self):
        open_dialog(DimensionDialog(self))

    def metrics(self, index=0, pos=None):
        open_dialog(MetricDialog(self, index, pos))

    def inspect(self, pos):
        if self.result and pos in self.result.cells:
            open_dialog(Detail(self, pos))

    def review(self):
        if not self.result:
            return
        d = QDialog(self)
        d.setWindowTitle(tr("待选择与缺失"))
        d.resize(620, 460)
        box = layout(d, True, 14, 7)
        from ..controls import cell, table

        issues = [(pos, c) for pos, c in self.result.cells.items() if c.status != "one"]
        if len(issues) > 500:
            label(box, tr("仅显示前 500 格，可从主表逐格查看。"), 12, GRAY)
        t = table(box, [tr("维度"), tr("指标"), tr("状态")], heights=36)
        t.setColumnWidth(1, 165)
        t.setColumnWidth(2, 115)
        t.setRowCount(min(500, len(issues)))
        for n, ((i, j, k), c) in enumerate(issues[:500]):
            cell(t, n, 0, " / ".join(self.result.rows[i] + self.result.cols[j]))
            cell(t, n, 1, self.plan.metrics[k].title)
            cell(
                t,
                n,
                2,
                tr(
                    {"conflict": "待选择", "range": "区间无点", "missing": "缺失"}[
                        c.status
                    ]
                ),
                BLUE,
            )

        def show(i, *_):
            d.accept()
            self.inspect(issues[i][0])

        t.cellClicked.connect(show)
        button(box, tr("关闭"), d.reject)
        open_dialog(d)

    def field_menu(self):
        d = QDialog(self)
        d.setWindowTitle(tr("字段库"))
        d.resize(370, 550)
        b = layout(d, True, 10, 4)
        fields = Fields(self)
        b.addWidget(fields, 1)
        fields.populate()
        button(b, tr("完成"), d.accept, "primary")
        fields.items.itemClicked.connect(lambda _: d.accept())
        fields.tags.itemClicked.connect(lambda _: d.accept())
        open_dialog(d)

    def rename(self):
        title, ok = QInputDialog.getText(
            self, tr("修改表名"), tr("表格名称"), text=self.plan.name
        )
        if ok and title.strip():
            p = copy.deepcopy(self.plan)
            p.name = title.strip()[:100]
            self.apply(p)

    def toggle_paper(self):
        self.state.paper = not self.state.paper
        self.rebuild()

    def preset_menu(self):
        menu = QMenu(self)
        for k, p in presets(self.dataset, self.plan).items():
            menu.addAction(tr(PRESETS[k]), lambda q=p: self.apply(q))
        menu.addSeparator()
        menu.addAction(
            tr("复制并调整统计区间"),
            lambda: (
                open_dialog(MetricDialog(self, 0, duplicate=True))
                if len(self.plan.metrics) < 16
                else self.metrics()
            ),
        )
        self.popup(menu, self.preset)

    def display_menu(self):
        menu = QMenu(self)

        def set_option(k, v):
            p = copy.deepcopy(self.plan)
            setattr(p, k, v)
            if len(p.metrics) == 1 and p.axis == "row" and p.style == "stack":
                if k == "axis":
                    p.style = "split"
                else:
                    p.axis = "column"
            self.apply(p)

        for k, options in (
            ("style", [("stack", "同格显示"), ("split", "独立表头")]),
            ("axis", [("column", "按列排列统计量"), ("row", "按行排列统计量")]),
        ):
            for v, title in options:
                a = menu.addAction(
                    tr(title), lambda name=k, value=v: set_option(name, value)
                )
                a.setCheckable(True)
                a.setChecked(
                    getattr(self.plan, k) == v
                    or k == "style"
                    and v == "stack"
                    and self.plan.style == "pm"
                )
            menu.addSeparator()
        a = menu.addAction(
            tr("突出同行最优"), lambda: set_option("highlight", not self.plan.highlight)
        )
        a.setCheckable(True)
        a.setChecked(self.plan.highlight)
        self.popup(menu, self.settings)

    def popup(self, menu, anchor):
        menu.setAttribute(Qt.WA_DeleteOnClose)
        menu.popup(anchor.mapToGlobal(anchor.rect().bottomLeft()))

    def save_table(self, name, as_new=False):
        p = copy.deepcopy(self.plan)
        if not p:
            return
        p.name = name.strip()[:100]
        if not p.name:
            return
        if as_new or not p.id:
            p.id = uuid.uuid4().hex
        book = self.lab.book
        old = book.get("tables", [])
        saved = [p.dump()] + [v for v in old if v["id"] != p.id]
        if len(saved) > 100:
            self.message.setText(tr("已达到视图上限，请先移除旧视图。"))
            return
        book["tables"] = saved
        if not self.lab.save():
            book["tables"] = old
            return
        self.state.plan = p
        for previous in self.state.undo + self.state.redo:
            previous.id = p.id
        self.title.setText(p.name)
        self.lab.sidebar()
        self.message.setText(tr("制表方案已保存"))

    def save_as(self, as_new=False):
        if not self.plan or not self.dataset:
            return
        title, ok = QInputDialog.getText(
            self, tr("保存方案"), tr("表格名称"), text=self.plan.name
        )
        if ok:
            self.save_table(title, as_new)

    def delete_table(self):
        if (
            self.plan
            and self.plan.id
            and self.lab.w.ask(tr("删除此统计表方案？实验归档将保留。"))
        ):
            old = self.lab.book.get("tables", [])
            self.lab.book["tables"] = [v for v in old if v["id"] != self.plan.id]
            if self.lab.save():
                self.state.plan.id = ""
                for p in self.state.undo + self.state.redo:
                    p.id = ""
                self.lab.sidebar()
            else:
                self.lab.book["tables"] = old

    def save_json(self):
        path = QFileDialog.getSaveFileName(
            self, tr("导出方案"), "statistics.json", "JSON (*.json)"
        )[0]
        if not path:
            return
        try:
            archive.write_json(
                Path(path),
                {"schema": "RemoteAnything.statistics.1", "table": self.plan.dump()},
            )
        except (OSError, ValueError) as e:
            QMessageBox.warning(self, tr("保存失败"), tr(str(e)))

    def load_json(self):
        path = QFileDialog.getOpenFileName(self, tr("打开方案"), "", "JSON (*.json)")[0]
        if not path:
            return
        try:
            obj = archive.read_json(Path(path))
            if (
                not isinstance(obj, dict)
                or obj.get("schema") != "RemoteAnything.statistics.1"
            ):
                raise ValueError("不支持的制表方案")
            p = Plan.parse(obj.get("table"))
            p.id = ""
            self.open_plan(p)
        except (OSError, ValueError, TypeError, RecursionError) as e:
            QMessageBox.warning(self, tr("读取失败"), tr(str(e)))

    def open_plan(self, p):
        if p.sources[0].startswith("csv:"):
            if self.dataset and self.dataset.sources == p.sources:
                self.state.plan = p
                self.state.undo.clear()
                self.state.redo.clear()
                self.rebuild()
            else:
                self.csv_file(p)
        else:
            self.load(p.sources, p)

    def more_menu(self):
        menu = QMenu(self)
        menu.addAction(tr("导入长表"), lambda: self.csv_file())
        menu.addAction(tr("打开方案"), self.load_json)
        tables = self.lab.book.get("tables", [])
        if tables:
            sub = menu.addMenu(tr("已保存的统计表"))
            for item in tables:
                sub.addAction(
                    item["name"].replace("&", "&&"),
                    lambda t=item: self.lab.open_table(t),
                )
        if self.plan and self.dataset:
            menu.addAction(tr("导出方案"), self.save_json)
            menu.addAction(tr("另存为新视图"), lambda: self.save_as(True))
            menu.addAction(tr("删除方案"), self.delete_table).setEnabled(
                bool(self.plan.id)
            )
            menu.addSeparator()
            menu.addAction(tr("编辑运行维度"), self.edit_runs)
            menu.addAction(tr("更换实验并沿用布局"), lambda: self.sources(True))
            menu.addAction(
                tr("重新读取归档"), lambda: self.load(self.state.keys, self.plan)
            ).setEnabled(not self.dataset.csv)
            menu.addAction(
                tr("还原默认布局"), lambda: self.apply(new_plan(self.dataset))
            )
        self.popup(menu, self.more)

    def copy(self):
        if not self.result or not self.result.cells:
            return
        try:
            QApplication.clipboard().setText(reports.clipboard(self.result, self.plan))
            self.message.setText(tr("已复制，可粘贴到 Excel"))
        except ValueError as e:
            QMessageBox.warning(self, tr("复制"), tr(str(e)))

    def export_menu(self):
        if not self.result or not self.result.cells:
            return
        menu = QMenu(self)
        menu.addAction(tr("复制到 Excel"), self.copy)
        for kind, name in (
            ("xlsx", "Excel 工作簿"),
            ("wide", "数值矩阵 CSV"),
            ("long", "统计明细 CSV"),
            ("points", "原始曲线 CSV"),
            ("pdf", "论文表格 PDF"),
        ):
            menu.addAction(tr(name), lambda k=kind: self.export(k))
        self.popup(menu, self.export_btn)

    def export(self, kind, only=None):
        if not self.result or not self.result.cells:
            return
        ext = kind if kind in ("xlsx", "pdf") else "csv"
        path = QFileDialog.getSaveFileName(
            self, tr("导出表格"), f"statistics-{kind}.{ext}", f"{ext.upper()} (*.{ext})"
        )[0]
        if not path:
            return
        data, p, result, cancel = self.dataset, self.plan, self.result, self.lab.cancel

        def work():
            if kind == "pdf":
                from .paper import pdf

                pdf(Path(path), p, result, cancel)
            else:
                reports.save(path, kind, data, p, result, cancel, only)

        def done(_):
            if not self.dead:
                self.message.setText(tr("导出成功"))

        def failed(error):
            if not self.dead:
                QMessageBox.warning(self, tr("导出失败"), tr(error))

        self.message.setText(tr("正在导出…"))
        if not self.lab.w.ops.submit(
            ("pivot-export", str(Path(path).resolve())), work, done, failed, owner=self
        ):
            self.message.setText(tr("请稍后重试"))
