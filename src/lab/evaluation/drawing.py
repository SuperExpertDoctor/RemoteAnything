"""Shared vector drawing for the interactive report and its printable version."""

from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QFont, QPainterPath, QPen, QColor

from visual import INK, GRAY, TEAL, BLUE, VIOLET, tone
from i18n import tr
from .model import raw

COLORS = (TEAL, BLUE, VIOLET)


def ramp(color, alpha=255, printable=False):
    c = QColor(color if printable else tone(color))
    c.setAlpha(alpha)
    return c


def text(
    p,
    r,
    caption,
    px=13,
    color=INK,
    bold=False,
    align=Qt.AlignLeft,
    printing=False,
    *,
    elide=Qt.ElideMiddle,
):
    p.save()
    font = QFont(p.font())
    font.setPixelSize(px)
    font.setWeight(QFont.DemiBold if bold else QFont.Normal)
    p.setFont(font)
    p.setPen(ramp(color, 255, printing))
    p.drawText(
        r,
        align | Qt.AlignVCenter,
        p.fontMetrics().elidedText(str(caption), elide, max(0, round(r.width()))),
    )
    p.restore()


def chart(p, r, view, col, step, color, axes=False, printing=False):
    """A gap in the underlying observations remains a gap, including in a sparkline."""
    data = view.trace(col)
    samples = [y for x, y in data if y is not None]
    if not samples or r.width() <= 10 or r.height() <= 8:
        if axes:
            text(
                p, r, tr("暂无读数"), 12, GRAY, align=Qt.AlignCenter, printing=printing
            )
        return
    hi, lo = max(samples), min(samples)
    start, end = view.steps[0], view.steps[-1]
    pen = ramp(color, 255, printing)
    plot = r.adjusted(
        62 if axes else 4, 12 if axes else 4, -20 if axes else -4, -23 if axes else -4
    )
    if plot.width() < 1 or plot.height() < 1:
        return

    def xval(s):
        return plot.left() + plot.width() * (
            (s - start) / (end - start) if end != start else 0.5
        )

    def yval(v):
        return plot.bottom() - plot.height() * (
            (v - lo) / (hi - lo) if hi > lo else 0.5
        )

    p.save()
    p.setClipRect(r)
    if axes:
        for v in [lo, (lo + hi) / 2, hi] if hi != lo else [hi]:
            y = yval(v)
            p.setPen(QPen(ramp(GRAY, 52, printing), 1, Qt.DashLine))
            p.drawLine(QPointF(plot.left(), y), QPointF(plot.right(), y))
            value = f"{v:.4g}" + (
                "%" if col.base or view.data.units.get(col.tag) == "%" else ""
            )
            text(
                p,
                QRectF(r.left(), y - 10, 55, 20),
                value,
                11,
                GRAY,
                False,
                Qt.AlignRight,
                printing,
            )
        for s in dict.fromkeys([start, end]):
            x = xval(s)
            text(
                p,
                QRectF(
                    max(r.left(), min(x - 39, r.right() - 78)),
                    plot.bottom() + 3,
                    78,
                    20,
                ),
                str(s),
                11,
                GRAY,
                False,
                Qt.AlignCenter,
                printing,
            )
        p.setPen(QPen(ramp(color, 102, printing), 1, Qt.DashLine))
        p.drawLine(QPointF(xval(step), plot.top()), QPointF(xval(step), plot.bottom()))
    path = QPainterPath()
    dots = []
    last = None
    for i, (s, v) in enumerate(data):
        if v is None:
            last = None
            continue
        pt = QPointF(xval(s), yval(v))
        if last is None:
            path.moveTo(pt)
        else:
            path.lineTo(pt)
        if len(data) <= 15 or (
            last is None and (i + 1 == len(data) or data[i + 1][1] is None)
        ):
            dots.append(pt)
        last = pt
    p.setPen(QPen(pen, 2 if axes else 1.55, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
    p.setBrush(Qt.NoBrush)
    p.drawPath(path)
    p.setBrush(pen)
    p.setPen(Qt.NoPen)
    for pt in dots:
        radius = 2.7 if axes else 1.8
        p.drawEllipse(pt, radius, radius)
    current = view.number(col, step)
    if current is not None:
        pt = QPointF(xval(step), yval(current))
        p.setPen(QPen(ramp("#FFFFFF", 255, printing), 1.2))
        radius = 4.7 if axes else 3.35
        p.drawEllipse(pt, radius, radius)
    p.restore()


def outcome(p, r, view, step, index, printing=False):
    amounts = view.outcomes(step, index)
    if not amounts:
        text(
            p,
            r,
            tr("缺少同一步的计数或总量为零"),
            12,
            GRAY,
            align=Qt.AlignCenter,
            printing=printing,
        )
        return
    colors = [
        ramp(TEAL, 255, printing),
        ramp(BLUE, 185, printing),
        ramp(GRAY, 54, printing),
    ]
    total = sum(amounts)
    # Each unit represents one observation. Larger or fractional totals use a proportional bar.
    if 1 <= total <= 144 and all(float(x).is_integer() for x in amounts):
        rows = 1 if total < 20 else 2 if total < 45 else 3 if total < 80 else 4
        ncol = (int(total) + rows - 1) // rows
        dx, dy = min(r.width() / ncol, 22), (r.height() - 22) / rows
        for i in range(int(total)):
            idx = 0 if i < amounts[0] else 1 if i < sum(amounts[:2]) else 2
            rect = QRectF(
                r.left() + (i % ncol) * dx,
                r.top() + i // ncol * dy,
                dx - 2,
                max(2, min(13, dy - 2)),
            )
            p.setPen(Qt.NoPen)
            p.setBrush(colors[idx])
            p.drawRoundedRect(rect, 2, 2)
    else:
        x = r.left()
        for val, color in zip(amounts, colors):
            w = r.width() * val / total
            p.fillRect(QRectF(x, r.top() + r.height() * 0.25, w, 13), color)
            x += w
    labels = [tr("成功"), tr("达到未成功"), tr("未达到")]
    for i, (name, val) in enumerate(zip(labels, amounts)):
        x = r.left() + r.width() * (0, 0.28, 0.691)[i]
        w = r.width() * (0.28, 0.411, 0.309)[i]
        p.fillRect(QRectF(x, r.bottom() - 13, 7, 7), colors[i])
        text(
            p,
            QRectF(x + 10, r.bottom() - 19, w - 10, 19),
            name + " " + raw(val),
            11,
            INK,
            False,
            Qt.AlignLeft,
            printing,
        )
