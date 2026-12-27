"""A compact always-on-top view. Reuses the active session and its sample buffers."""

from itertools import islice
import math
from PySide6.QtCore import Qt, QTimer, QPointF
from PySide6.QtGui import QPainter, QPen, QColor, QPainterPath
from PySide6.QtWidgets import QFrame, QWidget, QComboBox, QSizePolicy
from i18n import tr
from visual import label, button, layout, frame, BLUE, TEAL, GRAY, INK, tone


class Trend(QWidget):
    def __init__(self):
        super().__init__()
        self.values = []
        self.setMinimumHeight(42)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        h, w = self.height() - 9, max(self.width() - 8, 1)
        p.setPen(QPen(QColor(125, 147, 180, 65), 1, Qt.DashLine))
        for i in range(3):
            p.drawLine(2, int(4 + i * h / 2), w + 2, int(4 + i * h / 2))
        known = [v for v in self.values if v is not None and math.isfinite(v)]
        if known:
            lo, hi = min(known), max(known)
            path = QPainterPath()
            last = None
            for i, v in enumerate(self.values):
                if v is None or not math.isfinite(v):
                    last = None
                    continue
                pt = QPointF(
                    4 + i * w / max(1, len(self.values) - 1),
                    4 + h * ((hi - v) / (hi - lo) if hi > lo else 0.5),
                )
                if last is None:
                    path.moveTo(pt)
                else:
                    path.lineTo(pt)
                last = pt
            p.setPen(QPen(QColor(tone(BLUE)), 2))
            p.drawPath(path)
            if last is not None:
                p.drawEllipse(last, 2.5, 2.5)
        p.end()


class Mini(QFrame):
    def __init__(self, w):
        super().__init__(None, Qt.Window | Qt.WindowStaysOnTopHint)
        self.w = w
        self.node = self.source = None
        self.was_maximized = False
        self.setWindowTitle("RemoteAnything")
        self.setWindowIcon(w.windowIcon())
        self.setObjectName("card")
        self.setMinimumSize(310, 192)
        self.resize(395, 234)
        box = layout(self, True, 12, 5)
        head = frame(box)
        self.name = label(head, "", 14, INK, 650, 1)
        self.state = label(head, "", 12, TEAL, 550)
        button(head, tr("主窗口"), self.restore, "link", "open")
        row = frame(box)
        self.options = QComboBox()
        self.options.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.options.setAccessibleName(tr("显示指标"))
        row.addWidget(self.options, 1)
        self.value = label(row, "—", 17, BLUE, 650)
        self.chart = Trend()
        box.addWidget(self.chart, 1)
        self.note = label(box, "", 12, GRAY, 400, 1)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.update_value)
        self.options.currentIndexChanged.connect(self.update_value)

    def display(self, node):
        self.was_maximized = self.w.isMaximized()
        self.node = node
        self.source = None
        self.options.blockSignals(True)
        self.options.clear()
        train = self.w.training
        if (
            self.w.page == 1
            and train.viewing
            and train.current
            and train.current.node is node
        ):
            self.source = src = train.current
            for tag in train.visible_tags(src):
                for run in train.chosen(src):
                    if (run, tag) in src.points:
                        self.options.addItem(tag + " · " + run, ("scalar", run, tag))
        for k in node.devices:
            self.options.addItem(f"GPU {k} · " + tr("利用率"), ("gpu", k, 1))
            self.options.addItem(f"GPU {k} · " + tr("显存占用"), ("gpu", k, 2))
        self.options.addItem(tr("CPU 利用率"), ("cpu", 0, 1))
        self.options.addItem(tr("系统内存"), ("cpu", 0, 2))
        self.options.blockSignals(False)
        self.show()
        self.update_value()
        self.raise_()
        self.timer.start(1000)
        self.w.showMinimized()

    def update_value(self):
        n = self.node
        if n not in self.w.nodes or self.w.closing:
            self.close()
            return
        self.name.setText(
            self.name.fontMetrics().elidedText(
                n.server.name, Qt.ElideMiddle, max(80, self.name.width())
            )
        )
        self.name.setAccessibleName(n.server.name)
        self.state.setText(tr(n.state))
        style = "font-size:12px;font-weight:550;color:" + tone(
            TEAL if n.active else GRAY
        )
        if self.state.styleSheet() != style:
            self.state.setStyleSheet(style)
        choice = self.options.currentData()
        if not choice:
            return
        kind, key, index = choice
        seq = []
        suffix = "%"
        note = ""
        if n.active:
            if kind == "scalar" and self.source and not self.source.cancel.is_set():
                points = self.source.points.get((key, index), [])
                seq = [v for _, _, v in points[-120:]]
                suffix = ""
                if points:
                    note = f"Step {points[-1][0]:,}   ·   {key}"
            elif kind != "scalar":
                obj = n.devices.get(key) if kind == "gpu" else n.cpu
                if obj:
                    seq = list(
                        reversed([x[index] for x in islice(reversed(obj.samples), 120)])
                    )
                    if index == 2:
                        suffix = " GiB"
                    note = tr("最近 {0} 个采样点").format(len(seq))
        v = seq[-1] if seq else None
        self.value.setText(
            f"{v:.5g}{suffix}" if v is not None and math.isfinite(v) else "—"
        )
        self.note.setText(
            self.note.fontMetrics().elidedText(
                note or tr("等待采样"), Qt.ElideMiddle, max(140, self.width() - 30)
            )
        )
        self.chart.values = seq
        self.chart.update()

    def restore(self):
        self.close()

    def closeEvent(self, event):
        self.timer.stop()
        self.source = None
        self.node = None
        self.options.blockSignals(True)
        self.options.clear()
        self.options.blockSignals(False)
        self.chart.values = []
        if not self.w.closing and not self.w.exit_requested:
            self.w.showMaximized() if self.was_maximized else self.w.showNormal()
            self.w.raise_()
            self.w.activateWindow()
        event.accept()


def show_mini(w):
    node = w.filter or next((x for x in w.nodes if x.active), None)
    if not node:
        return
    if not getattr(w, "mini", None):
        w.mini = Mini(w)
    w.mini.display(node)
