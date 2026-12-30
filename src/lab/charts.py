"""Lightweight native plots. The plot owns only the visible, bounded samples."""

import math
import time
from bisect import bisect_left

from PySide6.QtCore import Qt, QPointF, QRectF, Signal
from PySide6.QtGui import QPainter, QColor, QPen, QPainterPath, QLinearGradient
from PySide6.QtWidgets import QWidget, QSizePolicy
from i18n import tr
from visual import INK, GRAY, tone
from .analysis import pretty, finite


def shade(color, alpha=255):
    c = QColor(tone(color))
    c.setAlpha(alpha)
    return c


def tick(x):
    if abs(x) >= 1e6:
        return f"{x / 1e6:.3g}M"
    if abs(x) >= 1e4:
        return f"{x / 1000:.3g}k"
    return f"{x:.4g}"


def clock_tick(value, left, right):
    """Show dates at midnight and seconds when adjacent ticks can share a minute."""
    try:
        span = right - left
        current = time.localtime(value)
        if span >= 30 * 86400:
            return time.strftime("%Y-%m-%d", current)
        clock = "%H:%M:%S" if span < 300 else "%H:%M"
        if span >= 86400 or time.localtime(left)[:3] != time.localtime(right)[:3]:
            clock = "%m-%d " + clock
        return time.strftime(clock, current)
    except (ValueError, OverflowError, OSError):
        return tick(value)


def fmt(p, size=11, weight=400):
    f = p.font()
    f.setPixelSize(size)
    f.setWeight(f.Weight(weight))
    p.setFont(f)


def text(p, rect, value, color=GRAY, alignment=Qt.AlignLeft):
    p.setPen(shade(color))
    p.drawText(
        rect,
        alignment | Qt.AlignVCenter,
        p.fontMetrics().elidedText(value, Qt.ElideRight, max(1, int(rect.width()))),
    )


class Plot(QWidget):
    picked = Signal(float)
    hovered = Signal(object)

    def __init__(
        self, curves=(), *, spark=False, spread=True, axis="step", cursor=None
    ):
        super().__init__()
        self.spark = spark
        self.curves = list(curves)
        self.spread = spread
        self.axis = axis
        self.cursor = cursor
        self.marker = None
        self.bounds = None
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.setMinimumHeight(32 if spark else 128)
        self.setMouseTracking(not spark)
        if spark:
            self.setAttribute(Qt.WA_TransparentForMouseEvents)
        else:
            self.setCursor(Qt.CrossCursor)
            self.setAccessibleName(tr("指标趋势"))

    def data(self, curves):
        self.curves = curves
        self.update()

    def _get(self, x):
        if not self.bounds:
            return None
        rect, lo, hi, log = self.bounds
        value = lo + min(1, max(0, (x - rect.left()) / rect.width())) * (hi - lo)
        return 10**value if log else value

    def mouseMoveEvent(self, e):
        self.marker = self._get(e.position().x())
        self.hovered.emit(self.marker)
        self.update()

    def mousePressEvent(self, e):
        x = self._get(e.position().x())
        if x is not None:
            self.picked.emit(x)

    def leaveEvent(self, e):
        self.marker = None
        self.hovered.emit(None)
        self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        try:
            self.paint(p)
        finally:
            p.end()

    def paint(self, p):
        p.setRenderHint(QPainter.Antialiasing)
        fmt(p)
        spark = self.spark
        w, h = self.width(), self.height()
        data = [
            (x, y, sd if self.spread and sd else 0)
            for _, _, series in self.curves
            for x, y, sd, _ in series
            if finite(x) and finite(y)
        ]
        self.bounds = None
        if not data:
            text(
                p,
                QRectF(self.rect()),
                "—" if spark else tr("暂无对应指标"),
                alignment=Qt.AlignCenter,
            )
            return
        left = min(t[0] for t in data)
        right = max(t[0] for t in data)
        log = self.axis == "parameter" and left > 0 and right / left >= 10
        scale = math.log10 if log else lambda v: v
        left, right = scale(left), scale(right)
        top = max(y + sd for _, y, sd in data)
        bottom = min(y - sd for _, y, sd in data)
        gap = (top - bottom) * 0.07 if top > bottom else (abs(top) * 0.05 or 0.5)
        if bottom >= 0 and top > 0:
            bottom = max(0, bottom - gap)
        else:
            bottom -= gap
        top += gap
        if right == left:
            left -= 0.5
            right += 0.5
        pad = 0 if self.axis in ("step", "time") else (right - left) * 0.07
        left -= pad
        right += pad
        if (
            not math.isfinite(right - left)
            or not math.isfinite(top - bottom)
            or top <= bottom
            or left >= right
        ):
            return
        margin = (
            3
            if spark
            else min(
                84,
                max(
                    37,
                    max(
                        p.fontMetrics().horizontalAdvance(tick(v))
                        for v in (top, bottom)
                    )
                    + 8,
                ),
            )
        )
        rect = QRectF(
            margin,
            4 if spark else 11,
            max(1, w - margin - (6 if spark else 22)),
            max(1, h - (8 if spark else 38)),
        )
        self.bounds = rect, left, right, log

        def px(x):
            return rect.left() + rect.width() * (scale(x) - left) / (right - left)

        def py(y):
            return rect.bottom() - rect.height() * (y - bottom) / (top - bottom)

        if not spark:
            steps = 3 if h < 185 else 4
            for i in range(steps + 1):
                y = rect.top() + i * rect.height() / steps
                p.setPen(QPen(shade(GRAY, 50), 1, Qt.DashLine))
                p.drawLine(QPointF(rect.left(), y), QPointF(rect.right(), y))
                text(
                    p,
                    QRectF(0, y - 10, margin - 6, 20),
                    tick(top - i * (top - bottom) / steps),
                    alignment=Qt.AlignRight,
                )
            label_width = 70
            if self.axis == "time":
                label_width = max(
                    label_width,
                    p.fontMetrics().horizontalAdvance(clock_tick(left, left, right))
                    + 8,
                )
            count = min(5, max(1, int(rect.width() / (label_width + 23))))
            for i in range(count + 1):
                x = rect.left() + i * rect.width() / count
                value = left + i * (right - left) / count
                caption = tick(10**value if log else value)
                if self.axis == "time":
                    caption = clock_tick(value, left, right)
                offset = min(max(0, x - label_width / 2), w - label_width)
                text(
                    p,
                    QRectF(offset, rect.bottom() + 4, label_width, 21),
                    caption,
                    alignment=Qt.AlignCenter if i < count else Qt.AlignRight,
                )
        p.save()
        p.setClipRect(rect.adjusted(-5, -5, 5, 5))
        for name, color, rows in self.curves:
            parts = [[]]
            for x, y, sd, _ in rows:
                if not finite(x) or not finite(y):
                    if parts[-1]:
                        parts.append([])
                    continue
                parts[-1].append((px(x), py(y), py(y + (sd or 0)), py(y - (sd or 0))))
            for part in parts:
                if not part:
                    continue
                if self.axis in ("step", "time"):
                    if len(part) > 1 and (self.spread or spark):
                        area = QPainterPath()
                        first = True
                        for x, y, upper, lower in part:
                            v = y if spark else upper
                            if first:
                                area.moveTo(x, v)
                                first = False
                            else:
                                area.lineTo(x, v)
                        for x, y, upper, lower in reversed(part):
                            area.lineTo(x, rect.bottom() if spark else lower)
                        area.closeSubpath()
                        grad = QLinearGradient(0, rect.top(), 0, rect.bottom())
                        grad.setColorAt(0, shade(color, 49))
                        grad.setColorAt(1, shade(color, 8 if spark else 36))
                        p.fillPath(area, grad)
                    path = QPainterPath()
                    path.moveTo(part[0][0], part[0][1])
                    for x, y, _, _ in part[1:]:
                        path.lineTo(x, y)
                    p.setPen(QPen(shade(color), 1.7 if spark else 2.1))
                    p.setBrush(Qt.NoBrush)
                    p.drawPath(path)
                    pt = part[-1]
                    p.setPen(Qt.NoPen)
                    p.setBrush(shade(color))
                    p.drawEllipse(QPointF(pt[0], pt[1]), 2.6, 2.6)
                else:
                    for x, y, u, l in part:
                        if self.spread:
                            p.setPen(QPen(shade(color, 180), 1.5))
                            p.drawLine(QPointF(x, u), QPointF(x, l))
                            for v in (u, l):
                                p.drawLine(QPointF(x - 4, v), QPointF(x + 4, v))
                        p.setPen(QPen(shade(color, 60), 6))
                        p.setBrush(shade(color))
                        p.drawEllipse(QPointF(x, y), 4.5, 4.5)
        cursor = self.marker if self.marker is not None else self.cursor
        if (
            cursor is not None
            and self.axis in ("step", "time")
            and left <= cursor <= right
        ):
            x = px(cursor)
            p.setPen(QPen(shade(GRAY, 168), 1, Qt.DashLine))
            p.drawLine(QPointF(x, rect.top()), QPointF(x, rect.bottom()))
            for _, color, rows in self.curves:
                if rows:
                    i = min(
                        len(rows) - 1, bisect_left(rows, cursor, key=lambda p: p[0])
                    )
                    if i and abs(rows[i - 1][0] - cursor) < abs(rows[i][0] - cursor):
                        i -= 1
                    if finite(rows[i][1]) and (
                        self.axis != "time" or abs(rows[i][0] - cursor) <= 30
                    ):
                        p.setPen(Qt.NoPen)
                        p.setBrush(shade(color))
                        p.drawEllipse(QPointF(px(rows[i][0]), py(rows[i][1])), 3.7, 3.7)
        p.restore()


class Ranking(QWidget):
    def __init__(self, rows, delta=False):
        super().__init__()
        self.rows = rows
        self.delta = delta
        self.setMinimumHeight(80)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)

    def paintEvent(self, e):
        p = QPainter(self)
        try:
            self.paint(p)
        finally:
            p.end()

    def paint(self, p):
        p.setRenderHint(QPainter.Antialiasing)
        w, h = self.width(), self.height()
        field = "delta" if self.delta else "mean"
        values = [r[field] for r in self.rows if r[field] is not None] + [0]
        lower, upper = min(values), max(values)
        if self.delta:
            upper = max(abs(lower), abs(upper))
            lower = -upper
        span = upper - lower or 1
        unit = min(62, h / max(1, len(self.rows)))
        fmt(p, 12, 500)
        for i, r in enumerate(
            sorted(self.rows, key=lambda r: (r[field] is None, -(r[field] or 0)))
        ):
            top = unit * i
            if top + unit > h + 1:
                break
            color = r["color"]
            y = top + max(2, (unit - 29) * 0.5)
            text(
                p,
                QRectF(0, y, w - 78, 19),
                ("◆ " if r["reference"] else "● ") + r["group"].name,
                color,
            )
            v = r[field]
            text(
                p,
                QRectF(w - 80, y, 80, 19),
                pretty(v) if not self.delta or v is None else f"{v:+.4g}",
                INK,
                Qt.AlignRight,
            )
            if unit < 30:
                continue
            p.setPen(Qt.NoPen)
            p.setBrush(shade(GRAY, 28))
            p.drawRoundedRect(QRectF(1, y + 24, w - 2, 6), 3, 3)
            zero = 1 + (w - 2) * (-lower) / span
            if v is not None:
                length = (w - 2) * v / span
                p.setBrush(shade(color, 220))
                p.drawRoundedRect(
                    QRectF(min(zero, zero + length), y + 24, abs(length), 6), 3, 3
                )
            if lower < 0:
                p.setPen(QPen(shade(GRAY, 140), 1))
                p.drawLine(QPointF(zero, y + 21), QPointF(zero, y + 33))
