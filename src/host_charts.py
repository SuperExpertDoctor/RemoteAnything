"""Network time series and filesystem usage, shared by live panels and snapshots."""

from i18n import tr

import time

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath
from PySide6.QtWidgets import QScrollArea, QWidget

import visual
from preferences import split_layout
from telemetry import NetworkStatus, rate
from visual import BLUE, GRAY, INK, TEAL, VIOLET, Plot, badge, frame, label, line


def capacity(value):
    for unit in ("B", "KiB", "MiB", "GiB", "TiB", "PiB"):
        if value < 1024 or unit == "PiB":
            return f"{value:.1f} {unit}"
        value /= 1024


def disk_parts(row):
    path, free, total, *used = row
    free = min(total, max(0, free))
    used = min(total - free, max(0, used[0])) if used else total - free
    return path, used, free, total - used - free, total


class DiskBars(QWidget):
    row_height = 48

    def __init__(self):
        super().__init__()
        self.rows = []
        self.setMouseTracking(True)
        self.setMinimumWidth(410)

    def update_rows(self, disks):
        rows = [disk_parts(d) for d in disks if d[2] > 0]
        if self.rows != rows:
            self.rows = rows
            self.setFixedHeight(max(1, len(rows)) * self.row_height)
            self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        if not self.rows:
            p.setPen(QColor(visual.tone(GRAY)))
            p.drawText(self.rect(), Qt.AlignCenter, tr("暂无磁盘数据"))
        font = QFont(self.font())
        font.setPixelSize(12)
        p.setFont(font)
        for idx, (name, used, free, reserved, total) in enumerate(self.rows):
            y = idx * self.row_height
            if y > event.rect().bottom() or y + self.row_height < event.rect().top():
                continue
            w = self.width() - 6
            detail = tr("已用 {0}     可用 {1}     共 {2}").format(
                capacity(used), capacity(free), capacity(total)
            )
            if reserved and w > 620:
                detail += tr("     预留 {0}").format(capacity(reserved))
            detail_w = p.fontMetrics().horizontalAdvance(detail)
            p.setPen(QColor(visual.tone(GRAY)))
            p.drawText(QRectF(0, y, w, 21), Qt.AlignRight | Qt.AlignVCenter, detail)
            p.setPen(QColor(visual.tone(INK)))
            left = p.fontMetrics().elidedText(
                name, Qt.ElideMiddle, max(24, w - detail_w - 80)
            )
            p.drawText(
                QRectF(1, y, w - detail_w - 6, 21),
                Qt.AlignLeft | Qt.AlignVCenter,
                f"{left}    {used * 100 / total:.1f}%",
            )
            track = QPainterPath()
            track.addRoundedRect(QRectF(1, y + 26, w - 1, 12), 6, 6)
            p.fillPath(track, QColor("#52617C" if visual.DARK else "#DFE5EF"))
            p.save()
            p.setClipPath(track)
            split = (w - 1) * used / total
            p.fillRect(QRectF(1, y + 26, split, 12), QColor(visual.tone(BLUE)))
            p.fillRect(
                QRectF(1 + split, y + 26, (w - 1) * free / total, 12),
                QColor(visual.tone(TEAL)),
            )
            p.restore()
        p.end()


def network_header(card):
    line(card)
    head = frame(card, gap=10)
    badge(head, tr("网络"), 2)
    label(head, tr("非回环网卡合计"), 12, GRAY, stretch=1, wrap=True)
    indicator = label(head, "")
    indicator.setObjectName("networkStatus")
    indicator.setAlignment(Qt.AlignCenter)
    indicator.setMinimumHeight(26)
    return indicator


def set_network_status(indicator, status):
    # Theme is part of the key so switching appearance repaints a persistent card.
    key = (status.kind, visual.DARK)
    if indicator.property("statusTheme") != key:
        fg, bg = {
            "online": ("#58E3C8", "#143E3B") if visual.DARK else ("#006B5C", "#DFF7EF"),
            "waiting": ("#A7C2FF", "#233958") if visual.DARK else ("#3459BD", "#E8EFFF"),
            "warning": ("#FFD385", "#473721") if visual.DARK else ("#915006", "#FFF1D9"),
            "offline": ("#FFADAB", "#492C36") if visual.DARK else ("#A12B36", "#FFE9EB"),
            "neutral": ("#BDCEE9", "#283752") if visual.DARK else ("#50627E", "#EEF2F7"),
        }[status.kind]
        indicator.setStyleSheet(
            f"font-size:12px;font-weight:600;color:{fg};background:{bg};"
            "border-radius:13px;padding:4px 11px"
        )
        indicator.setProperty("statusTheme", key)
    indicator.setText("●  " + status.text)
    indicator.setAccessibleName(status.text)


def offline_network(card, state):
    tone = {
        "连接中": "waiting",
        "重连中": "warning",
        "连接失败": "offline",
    }.get(state, "neutral")
    set_network_status(network_header(card), NetworkStatus("SSH " + tr(state), tone))


class HostCharts:
    def __init__(self, card, w=None):
        self.status = network_header(card)
        charts = frame(card, gap=16)
        self.series = []
        for text, arrow, color in [
            (tr("接收"), "down", TEAL),
            (tr("发送"), "up", VIOLET),
        ]:
            inset = (0, 0, 10, 0) if arrow == "down" else (10, 0, 0, 0)
            side = frame(charts, vertical=True, pad=inset, stretch=1)
            header = frame(side, gap=7)
            glyph = label(header, "")
            glyph.setPixmap(visual.icon(arrow, color).pixmap(17, 17))
            glyph.setFixedSize(24, 24)
            glyph.setAlignment(Qt.AlignCenter)
            tint = visual.tone(color)
            glyph.setStyleSheet(f"background:#24{tint[1:]};border-radius:7px")
            name = label(header, text, 13, GRAY, 600)
            header.addStretch()
            speed = label(header, "—", 17, color, 650)
            plot = Plot(color)
            plot.setFixedHeight(118)
            side.addWidget(plot)
            self.series.append((text, name, speed, plot))
        if w is not None:
            split_layout(w, "network", charts, [460, 460])
        line(card)
        head = frame(card)
        badge(head, tr("存储"), 2)
        self.count = label(head, "", 13, GRAY, 500, 1)
        label(head, tr("● 已用"), 12, BLUE, 600)
        label(head, tr("● 可用"), 12, TEAL, 600)
        self.reserved = label(head, tr("● 预留"), 12, GRAY, 600)
        self.viewport = QScrollArea()
        self.viewport.setWidgetResizable(True)
        self.bars = DiskBars()
        self.viewport.setWidget(self.bars)
        self.bars.setAutoFillBackground(False)
        card.addWidget(self.viewport)

    def refresh(self, network, disks, status, interval, seconds, when=None):
        set_network_status(self.status, status)
        end = time.time() if when is None else when
        visible = [r for r in network if end - seconds <= r[0] <= end]
        for idx, (title, name, speed, plot) in enumerate(self.series, 1):
            peak = max((s[idx] or 0 for s in visible), default=0)
            scale = 1
            for unit in ("B/s", "KiB/s", "MiB/s", "GiB/s"):
                if peak / scale < 1024 or unit == "GiB/s":
                    break
                scale *= 1024
            name.setText(title + "  ·  " + unit)
            value = visible[-1][idx] if visible and status.show_speed else None
            speed.setText(rate(value))
            values = [
                (s[0], None if s[idx] is None else s[idx] / scale) for s in visible
            ]
            plot.series(
                values,
                1,
                max(5, interval * 2.6),
                seconds,
                peak * 1.15 / scale,
                " " + unit,
                end=end,
            )
        self.bars.update_rows(disks)
        rows = self.bars.rows
        self.count.setText(tr("{0} 个文件系统").format(len(rows)))
        self.reserved.setVisible(any(d[3] > 0 for d in rows))
        self.viewport.setFixedHeight(max(1, min(4, len(rows))) * self.bars.row_height)
