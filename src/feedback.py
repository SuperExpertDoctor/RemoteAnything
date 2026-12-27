"""Small native progress indicators. Timers only run while visible."""

import time

from PySide6.QtCore import QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import QFrame, QWidget

from i18n import tr
from visual import BLUE, INK, button, label, layout, tone


class BusyRing(QWidget):
    def __init__(self, size=26, color=None, parent=None):
        super().__init__(parent)
        self.setFixedSize(size, size)
        self.color = color
        self.timer = QTimer(self)
        self.timer.setInterval(32)
        self.timer.timeout.connect(self.update)
        self.setAccessibleName(tr("正在加载"))

    def showEvent(self, event):
        super().showEvent(event)
        self.timer.start()

    def hideEvent(self, event):
        self.timer.stop()
        super().hideEvent(event)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        ink = QColor(self.color or tone(BLUE))
        faint = QColor(ink)
        faint.setAlpha(50)
        width = max(1.7, self.width() / 10)
        ring = QRectF(self.rect()).adjusted(width, width, -width, -width)
        p.setPen(QPen(faint, width))
        p.drawEllipse(ring)
        pen = QPen(ink, width)
        pen.setCapStyle(Qt.RoundCap)
        p.setPen(pen)
        p.drawArc(ring, -int(time.monotonic() * 432 % 360) * 16, 103 * 16)
        p.end()


class LoadingPanel(QFrame):
    def __init__(self, text, retry=None, terminal=False):
        super().__init__()
        self.setObjectName("loadingPanel")
        if terminal:
            self.setStyleSheet("QFrame#loadingPanel {background:#0F192E;}")
        else:
            self.setObjectName("card")
        box = layout(self, True, 20, 13)
        box.addStretch()
        self.ring = BusyRing(30, "#86ACFF" if terminal else None)
        box.addWidget(self.ring, 0, Qt.AlignHCenter)
        self.message = label(
            box, text, 14, "#D6E4FF" if terminal else INK, 500, wrap=True
        )
        self.message.setAlignment(Qt.AlignCenter)
        self.retry = None
        if retry:
            self.retry = button(box, tr("重试"), retry, "primary", "refresh")
            box.setAlignment(self.retry, Qt.AlignHCenter)
            self.retry.hide()
        box.addStretch()

    def show_status(self, text, failed=False):
        self.message.setText(text)
        self.ring.setVisible(not failed)
        if self.retry:
            self.retry.setVisible(failed)
        self.show()
        self.raise_()
