"""Interactive linked plots with actual observations and optional display filters."""

import math
from PySide6.QtCore import Qt, QRectF, QPointF
from PySide6.QtGui import QLinearGradient, QColor, QPen, QPainter, QPainterPath, QFont
from PySide6.QtWidgets import QWidget, QMenu, QApplication
from i18n import tr
from visual import INK, GRAY, tone
from curves import cubics
from .model import downsample, finite_segments, nearest, smooth
from .export import export


def num(v):
    return f"{v:.5g}"


def when(seconds):
    hours, rem = divmod(max(0, int(seconds)), 3600)
    return f"{hours}:{rem // 60:02d}:{rem % 60:02d}"


class Chart(QWidget):
    def __init__(self, studio, src, tag):
        super().__init__()
        self.studio, self.src, self.tag = studio, src, tag
        self.start = None
        self.setMinimumSize(225, 158)
        self.setFocusPolicy(Qt.ClickFocus)
        self.setCursor(Qt.CrossCursor)
        self.chartbox = None
        self.sync()

    def sync(self):
        self.options = opt = self.src.config
        self.lines = self.studio.series(self.src, self.tag)
        self.style = style = opt.get("styles", {}).get(self.tag, {})
        self.title = self.studio.caption(self.src, self.tag)
        self.high = style.get(
            "high",
            not any(
                t in self.tag.lower()
                for t in ("loss", "err", "perplex", "wer", "mae", "rmse")
            ),
        )
        self.elapsed = opt.get("elapsed", False)
        self.mult = style.get("scale", 1)
        self.digits = style.get("digits", 5)
        self.unit = style.get("unit", "")
        self.prepare()
        self.update()

    def prepare(self):
        opt = self.options
        lo = math.inf
        hi = -math.inf
        tmin, tmax = lo, hi
        self.prepared = []
        for name, color, values in self.lines:
            for group in finite_segments(values, self.elapsed, self.mult):
                tmin = min(tmin, group[0][0])
                tmax = max(tmax, group[-1][0])
                smooth_type = opt.get("method", "ema")
                if self.tag.lower().split("/")[-1] in ("lr", "learning_rate"):
                    smooth_type = "none"
                filtered = smooth(group, smooth_type, opt.get("smooth", 0.6))
                if self.src.zoom:
                    left, right = self.src.zoom
                    indexes = [
                        i for i, (x, y) in enumerate(group) if left <= x <= right
                    ]
                    if not indexes:
                        continue
                    group = group[indexes[0] : indexes[-1] + 1]
                    filtered = filtered[indexes[0] : indexes[-1] + 1]
                lo = min(lo, min(v for t, v in group), min(v for t, v in filtered))
                hi = max(hi, max(v for t, v in group), max(v for t, v in filtered))

                def reduce(a):
                    return downsample(
                        a, self.studio.limit, opt.get("sampling", "minmax")
                    )

                if (
                    opt.get("raw", True)
                    and smooth_type in ("ema", "ma")
                    and opt.get("smooth", 0.6) > 0
                ):
                    self.prepared.append((color, reduce(group), True, False))
                self.prepared.append(
                    (color, reduce(filtered), False, smooth_type == "pchip")
                )
        if tmin > tmax:
            tmin, tmax = 0, 1
        if lo > hi:
            lo, hi = 0, 1
        self.left, self.right = self.src.zoom or (tmin, tmax)
        if self.right <= self.left:
            self.right = self.left + 1
        margin = max((hi - lo) * 0.1, abs(lo) * 0.001, 1e-12)
        self.low, self.highY = lo - margin, hi + margin
        if lo >= 0 and hi > 0:
            self.low = max(0, self.low)
            if hi <= 1 and "acc" in self.tag.lower():
                self.highY = min(1.0, self.highY)
        if self.highY <= self.low:
            self.highY = self.low + 1
        if self.style.get("fixed"):
            self.low, self.highY = self.style["min"], self.style["max"]

    def real(self, values):
        if (
            not self.elapsed
            and getattr(self.studio, "steps", None)
            and self.src.cursor is not None
        ):
            from .rich_data import at

            return at(values, self.src.cursor) or (self.src.cursor, 0, float("nan"))
        return (
            values[-1]
            if self.src.cursor is None
            else nearest(values, self.src.cursor, self.elapsed)
        )

    def readout(self, name, values):
        step, t, v = self.real(values)
        if not math.isfinite(v):
            return name + "  —"
        text = f"{v * self.mult:.{self.digits}g}" + self.unit
        actual = t - values[0][1] if self.elapsed else step
        if self.src.cursor is not None and abs(actual - self.src.cursor) > 0.00001:
            text += " @" + (when(actual) if self.elapsed else str(step))
        return name + "  " + text

    def paintEvent(self, e):
        p = QPainter(self)
        try:
            self.paint(p, self.width(), self.height(), False)
        finally:
            p.end()

    def paint(self, p, w, h, paper):
        p.setRenderHint(QPainter.Antialiasing)
        fg = QColor(INK if paper else tone(INK))
        info = QColor(GRAY if paper else tone(GRAY))
        dark = not paper and tone(INK) != INK

        def series_ink(color):
            ink = QColor(color)
            if dark and ink.lightness() < 175:
                ink.setHsl(ink.hslHue(), ink.hslSaturation(), 175)
            return ink

        font = QFont(self.font())
        size = self.options.get("fontsize", 15) if paper else 12
        if paper and self.options.get("font"):
            font.setFamily(self.options["font"])
        font.setPixelSize(size)
        p.setFont(font)

        def text(x, y, width, s, color, flags=Qt.AlignLeft):
            p.setPen(color)
            p.drawText(
                QRectF(x, y, width, size + 9),
                flags | Qt.AlignVCenter,
                p.fontMetrics().elidedText(s, Qt.ElideRight, max(0, int(width))),
            )

        top = 0
        if paper:
            text(28, 12, w - 50, self.title + "   /   " + self.tag, fg)
            top = 44
        # Reserve space for observations first, even with very long run paths.
        number_font = QFont(font)
        number_font.setPixelSize(16)
        number_font.setWeight(QFont.DemiBold)
        per = max(1, min(len(self.lines), max(2 if w >= 295 else 1, w // 210)))
        stride = w / per
        if stride < 186 and not paper:
            number_font.setPixelSize(14)
        if not paper and self.lines:
            stride = min(
                stride,
                max(
                    196,
                    max(
                        p.fontMetrics().horizontalAdvance(n) + 124
                        for n, _, _ in self.lines
                    ),
                ),
            )
        for i, (name, color, values) in enumerate(self.lines):
            x = 3 + i % per * stride
            y = top + (i // per) * (size + 10)
            ink = series_ink(color)
            p.setPen(Qt.NoPen)
            p.setBrush(ink)
            p.drawEllipse(QPointF(x + 4, y + size / 2 + 4), 4, 4)
            p.setBrush(Qt.NoBrush)
            if paper:
                text(x + 16, y, stride - 22, name, fg)
                continue
            value = self.readout(name, values)[len(name) + 2 :]
            p.setFont(number_font)
            value_width = p.fontMetrics().horizontalAdvance(value)
            if value_width > stride - 65:
                p.setFont(font)
                value_width = p.fontMetrics().horizontalAdvance(value)
            fit = p.font()
            p.setFont(font)
            name_width = max(
                28,
                min(
                    stride - value_width - 31,
                    p.fontMetrics().horizontalAdvance(name) + 2,
                ),
            )
            text(x + 15, y, name_width, name, info)
            p.setFont(fit)
            text(x + 21 + name_width, y, stride - name_width - 25, value, ink)
            p.setFont(font)
        top += math.ceil(len(self.lines) / per) * (size + 10) + 17
        bottom = h - (52 if paper else 29)
        labels = [f"{self.low + (self.highY - self.low) * i / 3:.3g}" for i in range(4)]
        left = max(p.fontMetrics().horizontalAdvance(s) for s in labels) + 12
        right = w - 10
        if bottom < top + 15 or right < left + 10:
            return
        area = QRectF(left, top, right - left, bottom - top)
        if not paper:
            self.chartbox = area

        def xy(x, y):
            return QPointF(
                left + (x - self.left) / (self.right - self.left) * area.width(),
                bottom - (y - self.low) / (self.highY - self.low) * area.height(),
            )

        grid = QColor(info)
        grid.setAlpha(65)
        for i, val in enumerate(labels):
            y = bottom - i / 3 * area.height()
            if self.options.get("grid", True):
                p.setPen(QPen(grid, 1, Qt.DashLine))
                p.drawLine(QPointF(left, y), QPointF(right, y))
            text(0, y - size / 2 - 4, left - 7, val, info, Qt.AlignRight)
        count = max(2, min(5, int(area.width() / (86 if self.elapsed else 63))))
        for i in range(count + 1):
            t = self.left + (self.right - self.left) * i / count
            val = (
                when(t)
                if self.elapsed
                else f"{t:,.0f}" if self.right - self.left >= count else num(t)
            )
            x = left + area.width() * i / count
            text(
                max(left, min(right - 84, x - 42)),
                bottom + 6,
                84,
                val,
                info,
                (
                    Qt.AlignLeft
                    if not i
                    else Qt.AlignRight if i == count else Qt.AlignHCenter
                ),
            )
        if paper:
            text(
                0,
                h - 25,
                w,
                self.options.get("axis", "")
                or (tr("相对时间") if self.elapsed else "Step"),
                fg,
                Qt.AlignHCenter,
            )
        p.save()
        p.setClipRect(area.adjusted(-4, -4, 4, 4))
        for color, points, raw, curve in self.prepared:
            pen = series_ink(color)
            pen.setAlpha(60 if raw else 255)
            p.setPen(
                QPen(
                    pen,
                    1 if raw else self.options.get("width", 2),
                    Qt.SolidLine,
                    Qt.RoundCap,
                    Qt.RoundJoin,
                )
            )
            path = QPainterPath(xy(*points[0]))
            if curve:
                for a, b, c in cubics(points):
                    path.cubicTo(xy(*a), xy(*b), xy(*c))
            else:
                for pair in points[1:]:
                    path.lineTo(xy(*pair))
            if not paper and not raw and len(self.lines) <= 2 and len(points) > 1:
                # Anchor a subtle fill to each uninterrupted series separately.
                fill = QPainterPath(path)
                fill.lineTo(xy(*points[-1]).x(), bottom)
                fill.lineTo(xy(*points[0]).x(), bottom)
                fill.closeSubpath()
                shade = QLinearGradient(0, top, 0, bottom)
                ink = QColor(color)
                ink.setAlpha(25)
                shade.setColorAt(0, ink)
                ink.setAlpha(2)
                shade.setColorAt(1, ink)
                p.fillPath(fill, shade)
            p.drawPath(path)
            if not raw and (len(points) == 1 or self.src.cursor is None):
                p.setBrush(pen)
                p.drawEllipse(xy(*points[-1]), 2.4, 2.4)
                p.setBrush(Qt.NoBrush)
        if not paper and self.src.cursor is not None:
            x = xy(self.src.cursor, self.low).x()
            p.setPen(QPen(info, 1, Qt.DashLine))
            p.drawLine(QPointF(x, top), QPointF(x, bottom))
            for name, color, values in self.lines:
                step, t, v = self.real(values)
                if math.isfinite(v):
                    p.setPen(QPen(QColor("white"), 1.2))
                    p.setBrush(series_ink(color))
                    p.drawEllipse(
                        xy(t - values[0][1] if self.elapsed else step, v * self.mult),
                        4,
                        4,
                    )
        if self.start is not None and not paper:
            p.fillRect(
                QRectF(
                    self.start, top, self.end - self.start, area.height()
                ).normalized(),
                QColor(60, 110, 245, 42),
            )
        p.restore()
        if not self.prepared:
            text(
                left,
                top + 15,
                right - left,
                tr("所选区间暂无数据"),
                info,
                Qt.AlignCenter,
            )

    def xvalue(self, x):
        u = max(0, min(1, (x - self.chartbox.left()) / self.chartbox.width()))
        return self.left + (self.right - self.left) * u

    def mousePressEvent(self, e):
        if e.button() != Qt.LeftButton or not self.chartbox:
            return
        self.setFocus()
        if e.modifiers() & Qt.ShiftModifier:
            self.start = self.end = e.position().x()
        else:
            self.select(e)

    def select(self, e):
        if not self.lines:
            return
        values = self.lines[0][2]
        s, t, v = nearest(values, self.xvalue(e.position().x()), self.elapsed)
        self.src.cursor = t - values[0][1] if self.elapsed else s
        self.studio.link()

    def mouseMoveEvent(self, e):
        if e.buttons() & Qt.LeftButton and self.chartbox:
            if self.start is None:
                self.select(e)
            else:
                self.end = e.position().x()
                self.update()

    def mouseReleaseEvent(self, e):
        if self.start is not None:
            x, y = sorted((self.xvalue(self.start), self.xvalue(self.end)))
            self.start = None
            if y - x > 1e-6:
                self.studio.zoom((x, y))
            else:
                self.update()

    def mouseDoubleClickEvent(self, e):
        self.studio.zoom(None)

    def keyPressEvent(self, e):
        if e.key() == Qt.Key_Escape:
            self.studio.zoom(None)
        else:
            super().keyPressEvent(e)

    def wheelEvent(self, e):
        if not self.chartbox or not e.angleDelta().y():
            return e.ignore()
        x = self.xvalue(e.position().x())
        if e.angleDelta().y() < 0 and not self.src.zoom:
            return e.ignore()
        k = 0.7 if e.angleDelta().y() > 0 else 1.42
        if k < 1 and (self.right - self.left) < 1e-4:
            return
        self.studio.zoom((max(0, x - (x - self.left) * k), x + (self.right - x) * k))

    def contextMenuEvent(self, e):
        self.menu(e.globalPos())

    def menu(self, pos):
        m = QMenu(self)
        m.addAction(tr("放大 / 返回"), lambda: self.studio.focus(self.tag))
        m.addAction(tr("恢复完整范围"), lambda: self.studio.zoom(None))
        m.addAction(tr("置顶当前指标"), lambda: self.studio.pin(self.tag))
        m.addAction(tr("隐藏当前指标"), lambda: self.studio.toggle_tag(self.tag, False))
        m.addSeparator()
        m.addAction(
            tr("复制当前数值"),
            lambda: QApplication.clipboard().setText(
                "\n".join(self.readout(n, p) for n, c, p in self.lines)
            ),
        )
        m.addAction(
            tr("复制图表"), lambda: QApplication.clipboard().setPixmap(self.grab())
        )
        sub = m.addMenu(tr("导出保留区间"))
        for fmt in ("csv", "xlsx", "tex", "png", "svg", "pdf"):
            sub.addAction(fmt.upper(), lambda checked=False, f=fmt: export(self, f))
        m.addSeparator()
        m.addAction(tr("指标与图表样式"), lambda: self.studio.style(self.tag))
        m.addAction(tr("指标提醒"), lambda: self.studio.rules(self.tag))
        m.exec(pos)
        m.deleteLater()
