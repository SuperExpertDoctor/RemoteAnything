"""Frozen multi-level headers and cells; only paint the visible area."""

from __future__ import annotations

import bisect
import math

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QPainter, QPen
from PySide6.QtWidgets import QAbstractScrollArea, QFrame, QSizePolicy

from i18n import tr
from visual import BLUE, GRAY, INK, TEAL, VIOLET

from ..charts import fmt, shade, text
from .model import SHORT, STATS
from .reports import Layout, spans


def groups(entries, levels):
    result = []
    for i in range(levels):
        items = list(spans(entries, i))
        result.append(([j for j, _, _ in items], items))
    return result


class Grid(QAbstractScrollArea):
    inspect = Signal(object)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAccessibleName(tr("多维统计表"))
        self.setFrameShape(QFrame.NoFrame)
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Expanding)
        self.setMinimumSize(120, 115)
        self.setStyleSheet(
            "QAbstractScrollArea{background:transparent;border:0}QScrollBar:horizontal{height:10px;background:transparent}QScrollBar::handle:horizontal{background:#A5B7D6;min-width:24px;border-radius:4px}QScrollBar::sub-line:horizontal,QScrollBar::add-line:horizontal{width:0}"
        )
        self.viewport().setAutoFillBackground(False)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setMouseTracking(True)
        self.data = None
        self.paper = False
        self.point = None
        self.message = tr("正在读取实验数据…")

    def busy(self, message):
        # Keep stable scroll positions and the last frame until fresh cells arrive.
        if self.data is None:
            self.show_message(message)

    def show_message(self, message):
        self.message = message
        self.data = None
        self.verticalScrollBar().setRange(0, 0)
        self.horizontalScrollBar().setRange(0, 0)
        self.viewport().update()

    def set_result(self, result, plan, paper=False):
        self.data = Layout(result, plan)
        self.paper = paper
        a = self.data
        if not a.rows or not a.cols:
            self.show_message(tr("筛选后没有匹配的运行，请调整分层或筛选条件。"))
            return
        self.xgroups = groups(a.cols, len(a.top))
        self.ygroups = groups(a.rows, len(a.left))
        self.point = None
        self.fit()
        self.viewport().update()

    def fit(self):
        a = self.data
        if not a:
            return
        width, height = self.viewport().width(), self.viewport().height()
        packed = width < 710
        self.simple = len(a.left) > max(2, width // 170)
        self.levels = 1 if self.simple else len(a.left)
        self.row_width = min(
            148 if self.simple else 116,
            max(65, int(width * (0.29 if len(a.cols) > 4 else 0.34) / self.levels)),
        )
        self.left = self.row_width * self.levels
        self.head_h = min(
            28 if height < 420 else 34 if not packed else 29,
            max(20, int((height - 65) / len(a.top))),
        )
        self.top = self.head_h * len(a.top)
        self.join_top = self.top > height * 0.45 and len(a.top) > 2
        if self.join_top:
            self.top = 64
        self.pm = a.plan.style == "pm"
        digits = max(m.digits for m in a.plan.metrics)
        self.col_width = max(
            96 if width > 1000 else 89,
            (width - self.left) / len(a.cols),
            (119 + digits * 14) if self.pm else 76 + digits * 7,
        )
        lines = (
            1
            if a.plan.style in ("pm", "split")
            else max(len(m.stats) for m in a.plan.metrics)
        )
        rh = max(
            32,
            16 * lines + 7 if height < 425 else 18 * lines + 12,
            44 if self.simple else 0,
        )
        self.row_height = max(
            rh, min(74 if self.paper else 79, (height - self.top) / len(a.rows))
        )
        for bar, full, view, step in (
            (
                self.verticalScrollBar(),
                self.row_height * len(a.rows),
                height - self.top,
                self.row_height,
            ),
            (
                self.horizontalScrollBar(),
                self.col_width * len(a.cols),
                width - self.left,
                self.col_width,
            ),
        ):
            bar.setPageStep(max(1, view))
            bar.setSingleStep(max(10, int(step / 2)))
            bar.setRange(0, max(0, math.ceil(full - view - 0.001)))

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self.fit()

    def scrollContentsBy(self, dx, dy):
        self.viewport().update()

    def cell_rect(self, i, j):
        return QRectF(
            self.left + j * self.col_width - self.horizontalScrollBar().value(),
            self.top + i * self.row_height - self.verticalScrollBar().value(),
            self.col_width,
            self.row_height,
        )

    def index_at(self, point):
        if not self.data or point.x() < self.left or point.y() < self.top:
            return None
        y = int(
            (point.y() - self.top + self.verticalScrollBar().value()) / self.row_height
        )
        x = int(
            (point.x() - self.left + self.horizontalScrollBar().value())
            / self.col_width
        )
        return (y, x) if y < len(self.data.rows) and x < len(self.data.cols) else None

    def mouseMoveEvent(self, e):
        p = self.index_at(e.position())
        if p != self.point:
            self.point = p
            self.viewport().setCursor(Qt.PointingHandCursor if p else Qt.ArrowCursor)
            self.viewport().update()

    def leaveEvent(self, e):
        self.point = None
        self.viewport().update()
        super().leaveEvent(e)

    def mouseReleaseEvent(self, e):
        p = self.index_at(e.position())
        if p and e.button() == Qt.LeftButton:
            self.point = p
            self.inspect.emit(self.data.at(*p)[0])
        else:
            super().mouseReleaseEvent(e)

    def keyPressEvent(self, e):
        if not self.data:
            return super().keyPressEvent(e)
        y, x = self.point or (0, 0)
        if e.key() in (Qt.Key_Return, Qt.Key_Enter, Qt.Key_Space):
            self.inspect.emit(self.data.at(y, x)[0])
            return
        transitions = {
            Qt.Key_Down: (1, 0),
            Qt.Key_Up: (-1, 0),
            Qt.Key_Left: (0, -1),
            Qt.Key_Right: (0, 1),
        }
        if e.key() not in transitions:
            return super().keyPressEvent(e)
        dy, dx = transitions[e.key()]
        i = max(0, min(len(self.data.rows) - 1, y + dy))
        j = max(0, min(len(self.data.cols) - 1, x + dx))
        self.point = i, j
        rect = self.cell_rect(i, j)
        for bar, lo, hi, limit in (
            (
                self.horizontalScrollBar(),
                rect.left() - self.left,
                rect.right(),
                self.viewport().width(),
            ),
            (
                self.verticalScrollBar(),
                rect.top() - self.top,
                rect.bottom(),
                self.viewport().height(),
            ),
        ):
            bar.setValue(bar.value() + int(min(0, lo) + max(0, hi - limit)))
        self.viewport().update()

    def paintEvent(self, event):
        p = QPainter(self.viewport())
        try:
            p.setRenderHint(QPainter.Antialiasing)
            if not self.data:
                fmt(p, 14)
                p.setPen(shade(GRAY))
                p.drawText(
                    self.viewport().rect().adjusted(12, 5, -12, -5),
                    Qt.AlignCenter | Qt.TextWordWrap,
                    self.message,
                )
                return
            self.paint_grid(p)
        finally:
            p.end()

    def paint_grid(self, p):
        a = self.data
        w, h = self.viewport().width(), self.viewport().height()
        start_x = self.horizontalScrollBar().value()
        start_y = self.verticalScrollBar().value()
        x1 = int(start_x / self.col_width)
        y1 = int(start_y / self.row_height)
        x2 = min(len(a.cols), math.ceil((w - self.left + start_x) / self.col_width))
        y2 = min(len(a.rows), math.ceil((h - self.top + start_y) / self.row_height))
        p.setClipRect(QRectF(self.left, self.top, w - self.left, h - self.top))
        for i in range(y1, y2):
            for j in range(x1, x2):
                pos, key = a.at(i, j)
                m = a.plan.metrics[pos[2]]
                self.paint_cell(
                    p,
                    self.cell_rect(i, j),
                    a.result.cells[pos],
                    m,
                    [key] if key else m.stats,
                    self.point == (i, j),
                )
        p.setClipRect(QRectF(self.left, 0, w - self.left, self.top))
        if self.join_top:
            for j in range(x1, x2):
                r = self.cell_rect(0, j)
                self.head(
                    p,
                    QRectF(r.x(), 0, r.width(), self.top),
                    " / ".join(a.cols[j].labels),
                    True,
                    split=True,
                )
        else:
            for level, (starts, items) in enumerate(self.xgroups):
                first = max(0, bisect.bisect_right(starts, x1) - 1)
                for n in range(first, len(items)):
                    s, t, v = items[n]
                    if s >= x2:
                        break
                    rect = QRectF(
                        self.cell_rect(0, s).left(),
                        level * self.head_h,
                        (t - s) * self.col_width,
                        self.head_h,
                    )
                    self.head(p, rect, v, level == 0)
        p.setClipRect(QRectF(0, self.top, self.left, h - self.top))
        if self.simple:
            for i in range(y1, y2):
                rect = self.cell_rect(i, 0)
                self.head(
                    p,
                    QRectF(0, rect.y(), self.left, rect.height()),
                    " / ".join(a.rows[i].labels),
                    False,
                    True,
                    True,
                )
        else:
            for level, (starts, items) in enumerate(self.ygroups):
                first = max(0, bisect.bisect_right(starts, y1) - 1)
                for n in range(first, len(items)):
                    s, t, v = items[n]
                    if s >= y2:
                        break
                    rect = QRectF(
                        level * self.row_width,
                        self.cell_rect(s, 0).top(),
                        self.row_width,
                        (t - s) * self.row_height,
                    )
                    self.head(p, rect, v, not level, True)
        p.setClipRect(QRectF(0, 0, self.left, self.top))
        for i, v in enumerate([" / ".join(a.left)] if self.simple else a.left):
            self.head(
                p,
                QRectF(i * self.row_width, 0, self.row_width, self.top),
                v,
                True,
                split=self.simple,
            )
        p.setClipping(False)
        if self.paper:
            p.setPen(QPen(shade(INK), 1.4))
            for y in (1, self.top, self.cell_rect(len(a.rows) - 1, 0).bottom() - 1):
                if y >= self.top - 1 or y == 1:
                    p.drawLine(QPointF(0, y), QPointF(w, y))

    def head(self, p, r, value, main, side=False, split=False):
        if not self.paper:
            p.fillRect(r, shade(GRAY, 9 if side else 24 if main else 12))
        p.setPen(QPen(shade(GRAY, 49), 0.8))
        p.drawLine(r.bottomLeft(), r.bottomRight())
        if not self.paper:
            p.drawLine(r.topRight(), r.bottomRight())
        area = r.intersected(p.clipBoundingRect()).adjusted(5, 1, -5, -1)
        if area.width() < 18 or area.height() < 12:
            return
        fmt(p, 13 if main else 12, 600 if main else 450)
        if split and " / " in value:
            a, b = value.rsplit(" / ", 1)
            text(p, area.adjusted(0, 0, 0, -18), a, GRAY, Qt.AlignCenter)
            text(p, area.adjusted(0, 18, 0, 0), b, INK, Qt.AlignCenter)
        else:
            if (
                area.height() > 30
                and p.fontMetrics().horizontalAdvance(value) > area.width()
            ):
                rect = QRectF(r).adjusted(4, 1, -4, -1)
                if (
                    rect.width() > area.width() + 4
                    and rect.width() < self.viewport().width() * 0.45
                ):
                    area = rect
                elif area.height() >= 32 and len(value) < 64:
                    fmt(p, 11, 600 if main else 450)
                    flags = Qt.AlignCenter | Qt.TextWrapAnywhere
                    if (
                        p.fontMetrics()
                        .boundingRect(area.toRect(), flags, value)
                        .height()
                        <= area.height()
                    ):
                        p.setPen(shade(INK if main or side else GRAY))
                        p.drawText(area, flags, value)
                        return
            text(p, area, value, INK if main or side else GRAY, Qt.AlignCenter)

    def paint_cell(self, p, r, c, m, keys, hover):
        highlight = keys[0] in c.best
        if not self.paper:
            p.setPen(QPen(shade(GRAY, 42), 0.8))
            p.drawLine(r.bottomLeft(), r.bottomRight())
            p.drawLine(r.topRight(), r.bottomRight())
        bg = (
            BLUE
            if hover
            else "#C87A1C"
            if c.status == "conflict"
            else TEAL
            if highlight and not self.paper
            else None
        )
        if bg:
            p.setPen(Qt.NoPen)
            p.setBrush(shade(bg, 24))
            p.drawRoundedRect(r.adjusted(4, 3, -4, -3), 6, 6)
            p.setBrush(Qt.NoBrush)
        if not c.stats:
            fmt(p, 12, 550)
            title = (
                tr("{0} 条曲线").format(len(c.options))
                if c.status == "conflict"
                else tr("区间无点")
                if c.status == "range"
                else "—"
            )
            text(
                p,
                r.adjusted(4, 0, -4, 0),
                title,
                "#C87A1C" if c.status == "conflict" else GRAY,
                Qt.AlignCenter,
            )
        if self.pm and c.stats:
            fmt(p, 13, 680 if highlight else 500)
            line = (
                m.format("avg", c.stats.get("avg"))
                + " ± "
                + m.format("sd", c.stats.get("sd"))
            )
            text(
                p,
                r.adjusted(3, 1, -3, -1),
                line,
                TEAL if highlight and not self.paper else INK,
                Qt.AlignCenter,
            )
        for n, k in enumerate(keys if c.stats and not self.pm else ()):
            best = k in c.best
            y = r.center().y() + (n - (len(keys) - 1) / 2) * 17
            fmt(p, 12 if n else 14, 680 if best else 450 if n else 550)
            prefix = SHORT.get(k, tr(STATS[k])) + "  " if n else ""
            text(
                p,
                QRectF(r.x() + 4, y - 9, r.width() - 8, 18),
                prefix + m.format(k, c.stats.get(k)),
                TEAL if best and not self.paper else GRAY if n and not best else INK,
                Qt.AlignCenter,
            )
        if c.pinned:
            p.setBrush(shade(VIOLET))
            p.setPen(Qt.NoPen)
            p.drawEllipse(r.topRight() + QPointF(-8, 8), 3, 3)
            p.setBrush(Qt.NoBrush)
