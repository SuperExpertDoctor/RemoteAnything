"""Detail views share the live dashboard's selected runs, cache and training step."""

import csv
import math
import json
from PySide6.QtCore import Qt, QRectF, QPointF, QSignalBlocker, QTimer
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import (
    QDialog,
    QComboBox,
    QHeaderView,
    QAbstractItemView,
    QTableWidget,
    QTableWidgetItem,
    QPlainTextEdit,
    QWidget,
    QFileDialog,
)
from adaptive import details
from i18n import tr
from visual import GRAY, BLUE, INK, button, frame, label, layout
from .chart import Chart
from .rich_data import at, tag_text, KINDS
from .rich_chart import RichChart, StepBar, text, records


def fmt(v):
    return f"{v:.6g}" if isinstance(v, float) else str(v) if v is not None else "—"


def numeric(x):
    return type(x) in (float, int) and math.isfinite(x)


class Coordinates(QWidget):
    def __init__(self):
        super().__init__()
        self.selected = None
        self.values = []
        self.setMinimumHeight(145)

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        try:
            self.axes(p)
        finally:
            p.end()

    def axes(self, p):
        values = self.values
        if not values:
            return
        usable = []
        for key in self.fields:
            nums = [row[key] for _, _, row in values if numeric(row.get(key))]
            if nums:
                usable.append((key, min(nums), max(nums)))
        if len(usable) < 2:
            text(
                p,
                QRectF(self.rect()),
                tr("需要至少两个数值字段"),
                GRAY,
                align=Qt.AlignCenter,
            )
            return
        limit = max(2, self.width() // 96)
        if len(usable) > limit:
            usable = usable[: limit - 1] + usable[-1:]
        span = self.width() / len(usable)
        for i, (key, lo, hi) in enumerate(usable):
            x = (i + 0.5) * span
            top = 45
            bottom = self.height() - 28
            rect = QRectF(x - span / 2, 0, span - 5, 22)
            text(p, rect, key, INK, 12, True, Qt.AlignCenter)
            text(p, rect.translated(0, 21), fmt(hi), GRAY, 11, align=Qt.AlignCenter)
            text(p, rect.translated(0, bottom), fmt(lo), GRAY, 11, align=Qt.AlignCenter)
            p.setPen(QPen(QColor(125, 145, 176, 130), 1))
            p.drawLine(QPointF(x, top), QPointF(x, bottom))
        for name, clr, row in sorted(values, key=lambda v: v[0] == self.selected):
            previous = None
            color = QColor(clr)
            active = name == self.selected
            color.setAlpha(255 if active else 99)
            p.setPen(QPen(color, 2.6 if active else 1.4))
            for i, (key, lo, hi) in enumerate(usable):
                value = row.get(key)
                if not numeric(value):
                    previous = None
                    continue
                x = (i + 0.5) * span
                r = (value - lo) / (hi - lo) if hi != lo else 0.5
                point = QPointF(x, bottom - (bottom - top) * r)
                if previous:
                    p.drawLine(previous, point)
                p.drawEllipse(point, 2.3, 2.3)
                previous = point


class Inspector(QDialog):
    def __init__(self, studio, src, tag):
        super().__init__(studio.w)
        self.studio, self.src, self.tag = studio, src, tag
        self.chart = self.tile = self.table = self.notes = self.scalar = None
        self.setSizeGripEnabled(True)
        self.kind = kind = studio.kind_of(tag)
        title = tr(
            {"video": "同步回放", "hparams": "超参数对比"}.get(kind, KINDS[kind])
        )
        self.setWindowTitle(title)
        screen = self.screen().availableGeometry()
        self.resize(
            min(1160, int(screen.width() * 0.87)), min(810, int(screen.height() * 0.88))
        )
        self.box = box = layout(self, True, 15, 10)
        head = frame(box, gap=6)
        label(head, title, 18, INK, 650)
        label(head, tag_text(tag), 12, GRAY, 400, 1)
        self.tags = sorted({t for s in studio.sources for r, t in s.points})
        if kind in ("hparams", "video") and self.tags:
            self.scalar = QComboBox()
            self.scalar.setMinimumContentsLength(8)
            self.scalar.setSizeAdjustPolicy(
                QComboBox.AdjustToMinimumContentsLengthWithIcon
            )
            self.scalar.addItems(self.tags)
            self.scalar.setAccessibleName(tr("对比指标"))
            self.scalar.setMaximumWidth(350)
            head.addWidget(self.scalar, 1)
            self.scalar.currentIndexChanged.connect(self.select_chart)
        if kind == "hparams":
            button(head, tr("导出 CSV"), self.save, "link", "folder")
        if kind == "hparams":
            self.setup_table()
        elif kind == "text":
            self.notes = QPlainTextEdit()
            self.notes.setReadOnly(True)
            box.addWidget(self.notes, 1)
        else:
            view = frame(box, "card", True, 12, 5, stretch=3)
            self.tile = RichChart(studio, src, tag, True)
            if kind == "histogram":
                controls = frame(view)
                button(controls, tr("切换直方图 / 分布"), self.tile.toggle, "link")
                controls.addStretch()
            view.addWidget(self.tile, 1)
            if kind in ("video", "image", "audio") and len(self.tile.rows) > 1:
                labels = frame(view)
                self.picks = []
                for i in range(1 if kind == "audio" else 2):
                    selector = QComboBox()
                    selector.setMinimumContentsLength(6)
                    selector.setSizeAdjustPolicy(
                        QComboBox.AdjustToMinimumContentsLengthWithIcon
                    )
                    selector.addItems([r[0] for r in self.tile.rows])
                    selector.setCurrentIndex(i)
                    selector.currentIndexChanged.connect(self.update_pair)
                    labels.addWidget(selector, 1)
                    self.picks.append(selector)
                self.update_pair()
            if self.scalar:
                lower = frame(box, "card", True, 10, 4, stretch=2)
                self.chart = Chart(studio, src, self.scalar.currentText())
                lower.addWidget(self.chart, 1)
                self.diff = label(lower, "", 12, BLUE, 500, 1, True)
                self.select_chart()
        self.step = StepBar(studio, src)
        box.addWidget(self.step)
        self.linked()

    def update_pair(self):
        self.tile.picks = [s.currentIndex() for s in self.picks]
        self.tile.sync_step()
        if self.chart:
            self.select_chart()

    def select_chart(self):
        if self.chart:
            self.chart.tag = self.scalar.currentText()
            self.chart.sync()
            self.chart.lines = [
                (name, color, source.points[run, self.chart.tag])
                for name, color, source, run, _ in self.tile.current()
                if (run, self.chart.tag) in source.points
            ]
            self.chart.prepare()
            self.chart.update()
        if hasattr(self, "step"):
            self.linked()

    def setup_table(self):
        self.table = table = QTableWidget()
        table.setMinimumHeight(120)
        table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        table.setSelectionBehavior(QAbstractItemView.SelectRows)
        table.setSelectionMode(QAbstractItemView.SingleSelection)
        table.setAlternatingRowColors(True)
        table.setShowGrid(False)
        table.verticalHeader().hide()
        table.horizontalHeader().setSectionResizeMode(QHeaderView.Interactive)
        table.horizontalHeader().setMinimumSectionSize(64)
        table.horizontalHeader().setStretchLastSection(True)
        table.itemSelectionChanged.connect(self.pick_row)
        self.box.addWidget(table, 2)
        group = frame(self.box, "card", True, 12, 6, stretch=3)
        label(group, tr("超参数关系"), 14, INK, 650)
        self.axes = Coordinates()
        group.addWidget(self.axes, 1)
        self.notes = QPlainTextEdit()
        self.notes.setReadOnly(True)
        self.notes.setMaximumHeight(95)
        group.addWidget(self.notes)
        self.link_timer = QTimer(self)
        self.link_timer.setSingleShot(True)
        self.link_timer.timeout.connect(self.populate)
        self.populate()

    def pick_row(self):
        i = self.table.currentRow()
        if i < 0 or not self.table.item(i, 0):
            return
        name = self.table.item(i, 0).text()
        self.axes.selected = name
        self.axes.update()
        self.notes.setPlainText(self.notes_by_run.get(name, ""))

    def populate(self):
        selected = self.axes.selected
        fields = set()
        runs = []
        metric = self.scalar.currentText() if self.scalar else ""
        self.notes_by_run = {}
        for name, color, src, run, seq in records(self.studio, self.src, self.tag):
            item = at(seq, self.src.cursor)
            if not item:
                continue
            vals = dict(item[2]["payload"])
            fields.update(vals)
            if metric:
                point = at(src.points.get((run, metric)), self.src.cursor)
                vals["↗ " + metric] = point[2] if point else None
            runs.append((name, color, vals))
            notes = []
            for (r, tag), items in src.rich.items():
                if (
                    r == run
                    and items
                    and items[-1][2]["kind"] == "text"
                    and (v := at(items, self.src.cursor))
                ):
                    notes.append(v[2]["payload"]["text"][:1024])
                    if len(notes) >= 4:
                        break
            self.notes_by_run[name] = (
                name
                + "    "
                + "  ·  ".join(notes or [json.dumps(vals, ensure_ascii=False)])
            )
        self.axes.fields = fields = sorted(fields)[:64] + (
            ["↗ " + metric] if metric else []
        )
        self.axes.values = runs
        self.axes.update()
        t = self.table
        t.setMaximumHeight(max(120,min(318,54+len(runs)*34)))
        with QSignalBlocker(t):
            t.setSortingEnabled(False)
            t.clear()
            t.setColumnCount(len(fields) + 1)
            t.setHorizontalHeaderLabels([tr("实验")] + fields)
            t.setRowCount(len(runs))
            for i, (name, color, row) in enumerate(runs):
                it = QTableWidgetItem(name)
                it.setForeground(QColor(color))
                t.setItem(i, 0, it)
                for j, k in enumerate(fields, 1):
                    v = row.get(k)
                    item = QTableWidgetItem()
                    item.setData(Qt.DisplayRole, v if numeric(v) else fmt(v))
                    item.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                    t.setItem(i, j, item)
            t.resizeColumnsToContents()
            for c in range(len(fields) + 1):
                t.setColumnWidth(c, min(280, t.columnWidth(c) + 15))
            t.setSortingEnabled(True)
            if runs:
                t.selectRow(
                    next(
                        (
                            i
                            for i in range(t.rowCount())
                            if t.item(i, 0).text() == selected
                        ),
                        0,
                    )
                )
            else:
                self.notes.setPlainText(tr("该步暂无记录"))
        self.pick_row()

    def save(self):
        path, _ = QFileDialog.getSaveFileName(
            self, tr("导出 CSV"), "hparams.csv", "CSV (*.csv)"
        )
        if not path:
            return
        t = self.table

        def clean(s):
            return "'" + s if s.lstrip().startswith(("=", "+", "-", "@")) else s

        try:
            with open(path, "w", newline="", encoding="utf-8-sig") as f:
                writer = csv.writer(f)
                writer.writerow(
                    [
                        clean(t.horizontalHeaderItem(j).text())
                        for j in range(t.columnCount())
                    ]
                )
                for i in range(t.rowCount()):
                    writer.writerow(
                        [clean(t.item(i, j).text()) for j in range(t.columnCount())]
                    )
        except OSError as e:
            details(self, tr("导出失败"), str(e))

    def linked(self):
        if self.studio.current is not self.src:
            return
        self.step.sync()
        if self.table is not None:
            self.link_timer.start(48)
        elif self.kind == "text":
            rows = []
            for name, _, _, _, seq in records(self.studio, self.src, self.tag):
                point = at(seq, self.src.cursor)
                if point:
                    rows.append(
                        f"{name}   ·   Step {point[0]}\n\n"
                        + point[2]["payload"]["text"]
                    )
            self.notes.setPlainText(
                "\n\n──────────────\n\n".join(rows) or tr("该步暂无记录")
            )
        if self.tile:
            self.tile.sync_step()
        if self.chart:
            self.chart.update()
            vals = []
            for name, _, series in self.chart.lines:
                pt = at(series, self.src.cursor)
                if pt:
                    vals.append(pt[2])
            self.diff.setText(
                tr("差值（左 − 右）") + "   " + fmt(vals[0] - vals[1])
                if len(vals) == 2
                else "—"
            )


def inspect(studio, src, tag):
    if studio.inspector is not None:
        return
    dialog = studio.inspector = Inspector(studio, src, tag)
    try:
        dialog.exec()
    finally:
        studio.inspector = None
        dialog.deleteLater()
