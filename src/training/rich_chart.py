"""Lightweight Qt tiles backed by immutable summaries and a shared preview pool."""

from bisect import bisect_left
import time
from PySide6.QtCore import (
    QPointF,
    QRectF,
    Qt,
    QTimer,
    QSignalBlocker,
    QBuffer,
    QIODevice,
)
from PySide6.QtGui import QColor, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import QComboBox, QFrame, QSlider, QWidget

from i18n import tr
from visual import BLUE, GRAY, INK, RED, button, label, layout, frame, tone
from .rich_data import at, tag_text, KINDS, TYPES


def text(p, rect, s, color=INK, size=12, bold=False, align=Qt.AlignLeft):
    font = p.font()
    font.setPixelSize(size)
    font.setBold(bold)
    p.setFont(font)
    p.setPen(QColor(tone(color)))
    string = p.fontMetrics().elidedText(
        str(s).replace("\n", "  "), Qt.ElideRight, int(max(0, rect.width()))
    )
    p.drawText(rect, align | Qt.AlignVCenter, string)


def records(studio, source, tag):
    rows = []
    sources = studio.sources or [source]
    for i, src in enumerate(sources):
        for rank, run in enumerate(studio.chosen(src)):
            if not (series := src.rich.get((run, tag))):
                continue
            title = src.config.get("aliases", {}).get(run, run)
            if len(sources) > 1 or title == ".":
                title = src.job.board.name + (" / " + title if title != "." else "")
            color = (
                studio.color(src, run)
                if len(sources) == 1 or rank
                else studio.source_color(src)
            )
            rows.append((rank, i, title, color, src, run, series))
    return [r[2:] for r in sorted(rows, key=lambda v: v[:2])[:8]]


def step_range(studio):
    low, high = None, None
    for src in studio.sources:
        runs = set(studio.chosen(src))
        for collection in (src.points, src.rich):
            for (run, _), values in collection.items():
                if run in runs and values:
                    low = values[0][0] if low is None else min(low, values[0][0])
                    high = values[-1][0] if high is None else max(high, values[-1][0])
    return low or 0, high or 0


class StepBar(QFrame):
    def __init__(self, studio, src):
        super().__init__()
        self.studio, self.src = studio, src
        self.setObjectName("card")
        box = layout(self, False, (10, 3, 10, 3), 6)
        self.name = label(box, "", 13, BLUE, 600)
        self.name.setMinimumWidth(105)
        button(box, "", lambda: self.move(-1), "icon", "left", tr("上一个采样点"))
        self.slide = QSlider(Qt.Horizontal)
        self.slide.setAccessibleName(tr("联动 Step"))
        self.slide.setMinimumWidth(60)
        self.slide.valueChanged.connect(self.change)
        box.addWidget(self.slide, 1)
        button(box, "", lambda: self.move(1), "icon", "right", tr("下一个采样点"))
        self.latest = button(box, tr("最新"), lambda: self.set(None), "link", "refresh")
        self.bounds()

    def bounds(self):
        self.low, self.high = step_range(self.studio)
        with QSignalBlocker(self.slide):
            self.slide.setRange(0, min(1_000_000_000, self.high - self.low))
        self.sync()

    def set(self, value):
        self.src.cursor = value
        self.studio.link()

    def move(self, d):
        now = self.high if self.src.cursor is None else self.src.cursor
        steps = []
        for source in self.studio.sources:
            for run in self.studio.chosen(source):
                for tag in self.studio.visible_tags(self.src):
                    seq = source.points.get((run, tag)) or source.rich.get((run, tag))
                    if not seq:
                        continue
                    i = bisect_left(seq, now if d < 0 else now + 1, key=lambda x: x[0])
                    i -= int(d < 0)
                    if 0 <= i < len(seq):
                        steps.append(seq[i][0])
        if steps:
            self.set(max(steps) if d < 0 else min(steps))

    def change(self, value):
        self.set(
            self.low
            + round(value * (self.high - self.low) / max(1, self.slide.maximum()))
        )

    def sync(self):
        mark = self.high if self.src.cursor is None else self.src.cursor
        self.name.setText(f"Step  {mark:,}")
        self.latest.setEnabled(self.src.cursor is not None)
        with QSignalBlocker(self.slide):
            self.slide.setValue(
                round(
                    (mark - self.low)
                    * self.slide.maximum()
                    / max(1, self.high - self.low)
                )
            )


def types(studio, s, box):
    options = [
        kind
        for kind in TYPES
        if kind in studio.kinds
        or kind == "all"
        or (kind == "distribution" and "histogram" in studio.kinds)
    ]
    if s.kind not in options:
        s.kind = "all"

    def choose(k):
        if k == s.kind:
            return
        s.kind = k
        s.focus = None
        s.grid_offset = 0
        s.metric_pages = None
        studio.w.render(False)

    if studio.compact or len(options) > 7 and studio.w.scroll.width() < 1040:
        combo = QComboBox()
        for k in options:
            combo.addItem(tr(TYPES[k]), k)
        combo.setCurrentIndex(options.index(s.kind))
        combo.currentIndexChanged.connect(lambda: choose(combo.currentData()))
        combo.setAccessibleName(tr("指标类型"))
        box.addWidget(combo)
    else:
        for k in options:
            b = button(box, tr(TYPES[k]), lambda k=k: choose(k), "link")
            b.setCheckable(True)
            b.setChecked(k == s.kind)
            b.setStyleSheet(
                "QPushButton{padding:0 7px;} QPushButton:checked{font-weight:600;color:"
                + tone(BLUE)
                + ";background:rgba(65,98,225,0.12);}"
            )
            b.setAutoExclusive(True)


def actual(rows, step):
    return [
        (name, color, src, run, at(data, step)) for name, color, src, run, data in rows
    ]


class Canvas(QWidget):
    def __init__(self, owner):
        super().__init__()
        self.owner = owner
        self.setMinimumSize(148, 116)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setRenderHint(QPainter.SmoothPixmapTransform)
        try:
            self.draw(p, self.width(), self.height())
        finally:
            p.end()

    def draw(self, p, w, h):
        c = self.owner
        if not c.rows:
            text(
                p,
                QRectF(6, 4, w - 12, h - 8),
                tr("所选实验没有此指标"),
                GRAY,
                align=Qt.AlignCenter,
            )
            return
        rows = c.current()
        split = (
            c.kind in ("video", "image", "audio")
            and c.wide
            and w < 580
            and len(rows) > 1
        )
        for i, (name, color, src, run, sample) in enumerate(rows):
            width = w if split else w / len(rows)
            height = h / len(rows) if split else h
            x, y = (0, i * height) if split else (i * width, 0)
            if not c.wide and c.kind == "histogram":
                y = 0
            mark = "—" if sample is None else str(sample[0])
            suffix = "" if c.kind == "histogram" and len(rows) > 2 else "    " + mark
            text(
                p,
                QRectF(x + 2, y, width - 8, 23),
                "●  " + name + suffix,
                color,
                11,
                True,
            )
            rect = QRectF(x + 2, y + 27, max(1, width - 9), max(1, height - 34))
            if c.kind == "histogram":
                continue
            p.save()
            p.setClipRect(rect)
            if sample is None:
                text(p, rect, tr("该步暂无记录"), GRAY, align=Qt.AlignCenter)
            elif c.kind in ("video", "image", "audio"):
                p.setPen(Qt.NoPen)
                p.setBrush(QColor(90, 119, 170, 15))
                p.drawRoundedRect(rect, 7, 7)
                media = c.preview(src, sample)
                if not media:
                    text(p, rect, tr("正在读取…"), GRAY, align=Qt.AlignCenter)
                elif media.error:
                    text(p, rect, tr(media.error), RED, align=Qt.AlignCenter)
                elif c.kind == "audio":
                    text(
                        p,
                        rect,
                        f"WAV · {media.milliseconds/1000:.2f} s",
                        BLUE,
                        16,
                        True,
                        Qt.AlignCenter,
                    )
                elif (img := media.frame(c.position)) is not None:
                    target = QRectF(img.rect())
                    scale = min(
                        rect.width() / target.width(), rect.height() / target.height()
                    )
                    target.setSize(target.size() * scale)
                    target.moveCenter(rect.center())
                    p.drawImage(target, img)
                    if media.partial:
                        text(
                            p,
                            QRectF(rect.x() + 4, rect.bottom() - 24, 120, 20),
                            tr("片段预览"),
                            "#EC9C39",
                            11,
                        )
            else:
                data = sample[2]["payload"]
                if c.kind == "hparams":
                    for j, (k, v) in enumerate(sorted(data.items())):
                        if 26 * j > rect.height():
                            break
                        text(
                            p,
                            QRectF(x + 3, rect.y() + 26 * j, width * 0.64 - 4, 24),
                            k,
                            GRAY,
                            12,
                        )
                        text(
                            p,
                            QRectF(
                                x + width * 0.64,
                                rect.y() + 26 * j,
                                width * 0.36 - 6,
                                24,
                            ),
                            v,
                            INK,
                            12,
                            True,
                            Qt.AlignRight,
                        )
                else:
                    font = p.font()
                    font.setPixelSize(13)
                    font.setBold(False)
                    p.setFont(font)
                    p.setPen(QColor(tone(INK)))
                    p.drawText(
                        rect,
                        Qt.AlignLeft | Qt.AlignTop | Qt.TextWrapAnywhere,
                        data["text"],
                    )
            p.restore()
        if c.kind == "histogram":
            self.hist(p, w, h, rows)

    def hist(self, p, w, h, rows):
        c = self.owner
        dist = c.distribution
        series = (
            [
                (color, [(s[0], s[2]["payload"]) for s in values])
                for _, color, _, _, values in c.rows[:4]
            ]
            if dist
            else []
        )
        active = [(clr, s[2]["payload"]) for _, clr, _, _, s in rows if s]
        if not dist and not active:
            text(
                p,
                QRectF(0, 26, w, h - 30),
                tr("该步暂无记录"),
                GRAY,
                align=Qt.AlignCenter,
            )
            return
        if dist:
            x0 = min(s[0][0] for _, s in series)
            x1 = max(s[-1][0] for _, s in series)
            y0 = min(v["q"][0] for _, s in series for _, v in s)
            y1 = max(v["q"][-1] for _, s in series for _, v in s)
        else:
            x0 = min(v["low"] for _, v in active)
            x1 = max(v["high"] for _, v in active)
            y0 = 0
            y1 = max(max(s["bins"]) for _, s in active) * 1.08
        if x0 == x1:
            x0, x1 = x0 - 0.5, x1 + 0.5
        if y0 == y1:
            y0, y1 = y0 - 0.5, y1 + 0.5
        if not (0 < x1 - x0 < float("inf") and 0 < y1 - y0 < float("inf")):
            return
        chart = QRectF(48, 34, w - 64, h - 60)

        def x(v):
            return chart.left() + (v - x0) / (x1 - x0) * chart.width()

        def y(v):
            return chart.bottom() - (v - y0) / (y1 - y0) * chart.height()

        for i in range(4):
            v = y0 + (y1 - y0) * (i / 3)
            p.setPen(QPen(QColor(125, 147, 180, 66), 1, Qt.DashLine))
            p.drawLine(QPointF(chart.left(), y(v)), QPointF(chart.right(), y(v)))
            text(
                p,
                QRectF(0, y(v) - 10, 43, 20),
                f"{v:.3g}" if dist else f"{v:.1%}",
                GRAY,
                10,
                align=Qt.AlignRight,
            )
            u = x0 + (x1 - x0) * (i / 3)
            text(
                p,
                QRectF(x(u) - 28, chart.bottom() + 4, 54, 20),
                f"{u:,.0f}" if dist else f"{u:.3g}",
                GRAY,
                10,
                align=Qt.AlignCenter,
            )
        p.save()
        p.setClipRect(chart)
        if not dist:
            for color, v in active:
                lo, hi = v["low"], v["high"]
                if hi == lo:
                    lo, hi = lo - 0.5, hi + 0.5
                dx = (x(hi) - x(lo)) / 32
                shade = QColor(color)
                shade.setAlpha(145)
                for j, ratio in enumerate(v["bins"]):
                    p.fillRect(
                        QRectF(
                            x(lo) + j * dx,
                            y(ratio),
                            max(0.7, dx - 0.8),
                            chart.bottom() - y(ratio),
                        ),
                        shade,
                    )
        else:
            for color, points in series:
                curves = [
                    [QPointF(x(k), y(v["q"][i])) for k, v in points] for i in range(5)
                ]
                for j, alpha in ((0, 30), (1, 53)):
                    shade = QColor(color)
                    shade.setAlpha(alpha)
                    p.setPen(Qt.NoPen)
                    p.setBrush(shade)
                    p.drawPolygon(QPolygonF(curves[j] + curves[4 - j][::-1]))
                p.setPen(QPen(QColor(color), 1.8))
                if len(points) == 1:
                    p.drawEllipse(curves[2][0], 3, 3)
                else:
                    p.drawPolyline(QPolygonF(curves[2]))
            if c.src.cursor is not None:
                p.setPen(QPen(QColor(tone(GRAY)), 1, Qt.DashLine))
                p.drawLine(
                    QPointF(x(c.src.cursor), chart.top()),
                    QPointF(x(c.src.cursor), chart.bottom()),
                )
        p.restore()

    def mousePressEvent(self, event):
        c = self.owner
        if not c.distribution or not c.rows:
            return
        vals = [r[0] for *_, seq in c.rows for r in seq]
        if not vals:
            return
        k = min(vals) + (max(vals) - min(vals)) * (event.position().x() - 48) / max(
            1, self.width() - 64
        )
        c.src.cursor = min(vals, key=lambda v: abs(v - k))
        c.studio.link()


class RichChart(QFrame):
    def __init__(self, studio, src, tag, wide=False, text_head=None):
        super().__init__()
        self.studio, self.src, self.tag = studio, src, tag
        self.kind = studio.kind_of(tag)
        self.wide = wide
        self.position = self.duration = 0
        self.rows = []
        self.lines = []
        self.signature = None
        self.overview = layout(self, True, gap=4)
        self.rate = self.audio = self.player = None
        self.play = None
        self.tick = QTimer(self)
        self.tick.timeout.connect(self.advance)
        self.distribution = (
            src.kind == "distribution"
            or src.kind != "histogram"
            and src.preview_mode.get(tag, False)
        ) and self.kind == "histogram"
        if self.kind == "text":
            from .text_view import TextView
            self.canvas = TextView(studio,src,tag,text_head or frame(self.overview),compact=not wide)
        else:
            self.canvas = Canvas(self)
        self.overview.addWidget(self.canvas, 1)
        if self.kind == "histogram":
            self.legend = label(self.overview, "", 11, GRAY)
            self.sync_legend()
        if self.kind in ("video", "audio"):
            bar = frame(self.overview, gap=4)
            self.play = button(bar, tr("播放"), self.pause_or_play, "link")
            self.slider = QSlider(Qt.Horizontal)
            self.slider.setAccessibleName(tr("回放进度"))
            self.slider.setRange(0, 0)
            self.slider.valueChanged.connect(self.seek)
            bar.addWidget(self.slider, 1)
            self.duration_text = label(bar, "", 11, GRAY)
            if self.kind == "video":
                self.rate = QComboBox()
                for value in (0.5, 1, 1.5, 2):
                    self.rate.addItem(f"{value:g}×", value)
                self.rate.setCurrentIndex(1)
                self.rate.setMaximumWidth(82)
                bar.addWidget(self.rate)
            self.play.setEnabled(False)
        self.setMinimumHeight(204 if wide else 158)
        studio.media.changed.connect(self.media_ready)
        self.sync()

    def sync_legend(self):
        self.legend.setText(
            tr("中位数 · P25–75 / P10–90")
            if self.distribution
            else tr("分桶占比 · 同一 Step")
        )

    def toggle(self):
        self.distribution = not self.distribution
        self.src.preview_mode[self.tag] = self.distribution
        self.sync_legend()
        self.canvas.update()

    def sync(self):
        self.rows = records(self.studio, self.src, self.tag)
        self.sync_step()

    def current(self):
        cap = {"video": 2 if self.wide else 1, "audio": 1, "histogram": 4}.get(
            self.kind, 2
        )
        return actual(
            [
                self.rows[i]
                for i in getattr(self, "picks", range(cap))
                if 0 <= i < len(self.rows)
            ],
            self.src.cursor,
        )

    def sync_step(self):
        if self.kind == "text":
            self.canvas.set_records(actual(self.rows,self.src.cursor))
            return
        signature = tuple(
            (id(src), run, s[0] if s else None, s[2]["payload"].get("crc") if s else "")
            for _, _, src, run, s in self.current()
        )
        if signature != self.signature:
            self.signature = signature
            self.stop()
            self.position = self.duration = 0
            if self.play:
                self.play.setEnabled(False)
                self.slider.setRange(0, 0)
                self.duration_text.clear()
            if self.isVisible():
                self.media_ready()
        self.canvas.update()

    def preview(self, src, sample):
        return self.studio.media.find(src, sample[2]["payload"], priority=self.wide)

    def media_ready(self):
        if not self.isVisible() or self.visibleRegion().isEmpty():
            return
        if self.play:
            clips = [self.preview(src, s) for _, _, src, _, s in self.current() if s]
            self.duration = max([m.milliseconds for m in clips if m] + [0])
            self.play.setEnabled(self.duration > 0)
            self.slider.setRange(0, self.duration)
            self.timer_text()
        self.canvas.update()

    def timer_text(self):
        self.duration_text.setText(
            f"{self.position/1000:.1f} / {self.duration/1000:.1f} s"
        )

    def seek(self, value):
        self.position = value
        if self.player:
            self.player.setPosition(value)
        self.timer_text()
        self.canvas.update()

    def pause_or_play(self):
        if self.tick.isActive():
            self.pause()
            return
        if self.position >= self.duration:
            self.seek(0)
        if self.kind == "audio":
            if not self.player:
                from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer

                _, _, src, _, s = self.current()[0]
                if not s or not (item := self.preview(src, s)):
                    return
                self.audio = QBuffer(self)
                self.audio.setData(item.raw)
                self.audio.open(QIODevice.ReadOnly)
                self.player = QMediaPlayer(self)
                self.speaker = QAudioOutput(self.player)
                self.player.setAudioOutput(self.speaker)
                self.player.setSourceDevice(self.audio)
            self.player.setPosition(self.position)
            self.player.play()
        self.last = time.monotonic()
        self.tick.start(35)
        self.play.setText(tr("暂停"))

    def advance(self):
        if (
            not self.isVisible()
            or self.visibleRegion().isEmpty()
            or self.window().isMinimized()
        ):
            self.pause()
            return
        now = time.monotonic()
        rate = self.rate.currentData() if self.rate else 1
        self.position = min(
            self.duration, self.position + int((now - self.last) * 1000 * rate)
        )
        self.last = now
        with QSignalBlocker(self.slider):
            self.slider.setValue(self.position)
        self.timer_text()
        self.canvas.update()
        if self.position >= self.duration:
            self.pause()

    def pause(self):
        self.tick.stop()
        if self.player:
            self.player.pause()
        if self.play:
            self.play.setText(tr("播放"))

    def stop(self):
        self.pause()
        if self.player:
            self.player.stop()
            self.player.deleteLater()
            self.audio.deleteLater()
            self.player = self.audio = None

    def hideEvent(self, event):
        self.stop()
        super().hideEvent(event)

    def showEvent(self, event):
        super().showEvent(event)
        QTimer.singleShot(0, self, self.media_ready)


def card(studio, src, tag):
    host = QFrame()
    host.setObjectName("card")
    box = layout(host, True, (14, 10, 12, 10), 4)
    title = frame(box, gap=3)
    kind = studio.kind_of(tag)
    path = tag_text(tag)
    leaf = path.split("/")[-1]
    if leaf == "text_summary" and "/" in path:
        leaf = path.split("/")[-2]
    name = label(title, tr(KINDS[kind]) if kind == "hparams" else leaf, 15, INK, 650, 1)
    name.setAccessibleName(path)
    chart = RichChart(studio, src, tag, text_head=title)
    if kind == "histogram":

        def toggle():
            chart.toggle()
            switch.setText(tr("直方图" if chart.distribution else "分布"))

        switch = button(
            title, tr("直方图" if chart.distribution else "分布"), toggle, "link"
        )
    elif kind not in ("hparams","text"):
        label(title, tr(KINDS[kind]), 11, GRAY)

    def expand():
        chart.pause()
        from .inspect_view import inspect

        inspect(studio, src, tag)
        if kind == "text":
            from shiboken6 import isValid
            if isValid(chart):
                select = chart.canvas.mode
                select.setCurrentIndex(select.findData(src.preview_mode.get(("text",tag),"auto")))

    button(
        title,
        tr("同步对比") if kind == "video" else tr("对比") if kind == "hparams" else "",
        expand,
        "link",
        "open",
        tr("放大 / 返回"),
    )
    box.addWidget(chart, 1)
    return host, chart
