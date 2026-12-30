"""Qt controls and plots. No web view or external font dependencies."""

from i18n import tr

import time
from bisect import bisect_left
from functools import lru_cache
from pathlib import Path

from PySide6.QtCore import QEvent, QObject, QPointF, QRectF, QSize, Qt
from PySide6.QtGui import (
    QColor,
    QFont,
    QIcon,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
)
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QStyle,
    QStyleOptionButton,
    QVBoxLayout,
    QWidget,
)

from curves import cubics, segment

INK = "#17253C"
GRAY = "#687992"
BLUE = "#3759DB"
TEAL = "#008E82"
VIOLET = "#7652D8"
RED = "#BB3D49"
CSS = """
* {font-family:"Microsoft YaHei UI","Noto Sans CJK SC","WenQuanYi Micro Hei","Segoe UI",sans-serif;font-size:13px;color:#192842;}
QMainWindow, QDialog {background:#F4F6FA;}
QListWidget#notifications {background:transparent;border:none;outline:0;}
QTreeWidget#profileTable {border:1px solid #DFE5EF;border-radius:9px;outline:0;}
QTreeWidget#profileTable::item {min-height:37px;padding:2px 4px;}
QTreeWidget#profileTable::item:hover {background:#EDF2FF;}
QListWidget#settingsList {background:white;border:1px solid #DFE5EF;border-radius:12px;padding:6px;outline:0;}
QListWidget#settingsList::item {padding:9px 8px;border-radius:7px;}
QListWidget#settingsList::item:selected {background:#E9EFFF;color:#304EC4;font-weight:600;}
QMessageBox QPushButton {min-width:70px;}
QFrame#settingGroup {background:#F6F8FC;border:1px solid #DFE5EF;border-radius:11px;}
QFrame#logpaper {background:#FFFFFF;border:1px solid #DFE5EF;border-radius:11px;}
QPlainTextEdit#journal {border:0;padding:8px 12px;background:transparent;font-family:"Cascadia Mono",Consolas,"Microsoft YaHei UI",monospace;font-size:13px;}
QPushButton#stop:hover {background:#F6F8FC;border-color:#AE3540;}
QFrame#sidebar, QFrame#card, QFrame#bar {background:white;}
QFrame#card {border:1px solid #DFE5EF;border-radius:14px;}
QFrame#sidebar {border-right:1px solid #DEE5F0;}
QFrame#bar {border-bottom:1px solid #DFE5EF;}
QFrame#line {background:#E7EBF2;}
QLabel {background:transparent;border:none;}
QPushButton {background:#FFFFFF;border:1px solid #D9E0EC;border-radius:8px;min-height:32px;padding:0 11px;font-weight:500;}
QPushButton:hover {background:#F3F6FC;border-color:#A1B2D8;}
QPushButton:pressed {background:#E0E7FD;}
QPushButton#primary {background:#3759DB;border-color:#3759DB;color:white;font-weight:600;}
QPushButton#primary:hover {background:#2A48C2;}
QPushButton#primary:pressed {background:#203DAA;border-color:#203DAA;}
QPushButton#link, QPushButton#icon {background:transparent;border:1px solid transparent;color:#3759DB;padding:0 7px;}
QPushButton#icon {padding:0 6px;}
QPushButton#link:hover,QPushButton#icon:hover {background:#EDF2FF;}
QPushButton#nav,QPushButton#selected,QPushButton#server,QPushButton#picked {text-align:left;min-height:42px;padding:0 13px;border:none;background:transparent;font-size:14px;}
QPushButton#nav:hover,QPushButton#server:hover {background:#F3F6FB;}
QPushButton#nav:pressed,QPushButton#link:pressed,QPushButton#icon:pressed,QPushButton#server:pressed {background:rgba(81,115,220,0.20);}
QPushButton:focus {border-color:#7894F0;}
QPushButton#selected {background:#E9EFFF;color:#304EC4;font-weight:700;}
QPushButton#server,QPushButton#picked {min-height:36px;font-size:13px;}
QPushButton#picked {background:#EDF2FB;font-weight:600;}
QPushButton#stop {color:#AE3540;}
QPushButton:disabled, QPushButton#primary:disabled, QPushButton#stop:disabled {background:#F0F3F8;color:#8B9BB2;border:1px solid #E1E6EF;}
QPushButton#link:disabled,QPushButton#icon:disabled {color:#8B9BB2;background:transparent;border-color:transparent;}
QPushButton#link:focus,QPushButton#icon:focus {border-color:#7894F0;}
QLineEdit,QSpinBox,QDoubleSpinBox,QComboBox {background:white;border:1px solid #CCD6E4;min-height:32px;padding:0 8px;border-radius:7px;selection-background-color:#3759DB;}
QLineEdit:focus,QSpinBox:focus,QDoubleSpinBox:focus,QComboBox:focus {border:1px solid #5474E9;}
QLineEdit:disabled {background:#F1F4F9;color:#8998B2;}
QComboBox::drop-down {width:24px;border:0;background:transparent;}
QSpinBox::up-button, QSpinBox::down-button, QDoubleSpinBox::up-button, QDoubleSpinBox::down-button {border:none;background:transparent;width:20px;}
QComboBox QAbstractItemView {background:white;selection-background-color:#E8EFFF;selection-color:#162339;padding:4px;}
QListView#remoteFolders {background:#FFFFFF;border:1px solid #CCD6E4;outline:0;padding:0 3px;}
QListView#remoteFolders::item {min-height:30px;padding:0 6px;border-radius:5px;}
QListView#remoteFolders::item:hover {background:#EDF2FF;}
QListView#remoteFolders::item:selected {background:#DFE8FF;color:#173999;}
QPlainTextEdit,QTextEdit#detailFields {background:white;border:1px solid #DDE4F1;border-radius:8px;padding:8px;}
QScrollArea {background:transparent;border:0;}
QScrollBar:vertical {width:9px;background:transparent;margin:0;}
QScrollBar::handle:vertical {background:#CDD6E5;border-radius:4px;min-height:36px;}
QScrollBar::add-line:vertical,QScrollBar::sub-line:vertical {height:0;}
QScrollBar::add-page:vertical,QScrollBar::sub-page:vertical {background:transparent;}

QMenuBar {background:white; padding:0;border-bottom:1px solid #DFE5EF;}
QMenuBar::item {padding:8px 13px;border-radius:4px;}
QMenuBar::item:selected {background:#EDF2FF;}
QSplitter::handle:horizontal {background:#DFE5EF;margin:0 3px;}
QSplitter::handle:vertical {background:#DFE5EF;margin:3px 0;}
QSplitter::handle:hover,QSplitter::handle:pressed {background:#5474E9;}
QMenu {background:white;padding:5px;border:1px solid #D9E0EC;}
QMenu::item {padding:7px 19px;}
QMenu::item:selected {background:#EDF2FF;}
"""
PATHS = {
    "research": "M8 3h8M9 3v7l-6 9q-1 2 2 2h14q3 0 2-2l-6-9V3M7 14h10M10 17h.1m3 1h.1",
    "image": "M4 4h16v16H4zM4 17l5-5 4 4 3-3 4 4M16 8a1.4 1.4 0 1 0 .01 0",
    "layers": "M12 3l10 5-10 5L2 8zM2 12l10 5 10-5M2 16l10 5 10-5",
    "network": "M9 3h6v6H9zM3 16h6v5H3zM15 16h6v5h-6zM12 9v4M6 16v-3h12v3",
    "collapse": "M4 4h16a1 1 0 0 1 1 1v14a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1V5a1 1 0 0 1 1-1ZM9 4v16m7-11-3 3 3 3",
    "expand": "M4 4h16a1 1 0 0 1 1 1v14a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1V5a1 1 0 0 1 1-1ZM9 4v16m5-11 3 3-3 3",
    "filter": "M3 4h18l-7 9v5l-4 2v-7z",
    "git": "M6 8v8M9 5a3 3 0 1 1-6 0 3 3 0 0 1 6 0M9 19a3 3 0 1 1-6 0 3 3 0 0 1 6 0M21 12a3 3 0 1 1-6 0 3 3 0 0 1 6 0M9 5q9 0 9 4m0 6q0 4-9 4",
    "down": "M5 13l7 7 7-7M12 20V4",
    "search": "M17 10a7 7 0 1 1-14 0 7 7 0 0 1 14 0M15 15l6 6",
    "key": "M15 11a5 5 0 1 0-3-3L2 18v4h4v-3h3v-3h2l4-5zM17 6h.1",
    "code": "M8 6l-6 6 6 6M16 6l6 6-6 6M14 4l-4 16",
    "trash": "M3 6h18M9 6V3h6v3M5 6l1 15h12l1-15M10 10v7M14 10v7",
    "closeNotice": "M6 6l12 12M6 18 18 6",
    "user": "M16 7a4 4 0 1 1-8 0 4 4 0 1 1 8 0M4 21v-2a5 5 0 0 1 5-5h6a5 5 0 0 1 5 5v2",
    "linkState": "M10 14l4-4M8 11l-3 3a4 4 0 0 0 5 6l4-4M16 13l3-3a4 4 0 0 0-5-6l-4 4",
    "broom": "M21 3l-8 8M10 8l6 6-2 2-6-6zM8 10c-1 4-3 6-6 7 3 3 7 4 10 4l2-5M6 19l2-2M9 20l1-2",
    "bell": "M18 8a6 6 0 0 0-12 0c0 7-3 7-3 9h18c0-2-3-2-3-9M10 20a2 2 0 0 0 4 0",
    "settings": "M10 2h4l.6 2.4 2 .9 2.2-1.2 2.5 3-1.4 2.2.6 1.5 2 .8v3l-2 .6-.8 1.7 1.1 2-2.8 2.6-2.1-1.1-1.7.6-.6 2H10l-.7-2-1.9-.7-2.2 1.1-2.6-2.7 1.2-2.1-.8-1.8-2-.7v-3.3l2-.6.8-1.9-1-2.1 2.6-2.7 2.1 1.1 1.9-.7z M15.5 12a3.5 3.5 0 1 0-7 0 3.5 3.5 0 1 0 7 0",
    "radar": "M12 2a10 10 0 1 0 10 10 M12 6a6 6 0 1 0 6 6 M12 12l8-8 M12 11a1 1 0 1 0 .1 0",
    "up": "M5 11l7-7 7 7M12 4v16",
    "right": "M4 12h16m-7-7 7 7-7 7",
    "left": "M20 12H4m7-7-7 7 7 7",
    "controls": "M3 7h4m4 0h10M3 17h10m4 0h4M7 4h4v6H7zM13 14h4v6h-4z",
    "tasks": "M4 5h4v4H4z M4 15h4v4H4z M12 7h8M12 17h8",
    "terminal": "M3 4h18v16H3z M7 9l3 3-3 3m6 0h4",
    "files": "M3 8h17l-4-4M21 16H4l4 4",
    "archive": "M3 4h18v5H3zM5 9v11h14V9M10 13h4",
    "theme": "M17 3a9 9 0 1 0 4 12 8 8 0 0 1-4-12z",
    "save": "M4 4h13l3 3v13H4zM8 4v6h8V4M9 20v-6h6v6",
    "gpu": "M5 5h14v14H5z M9 9h6v6H9z M9 2v3m6-3v3M9 19v3m6-3v3M2 9h3m-3 6h3m14-6h3m-3 6h3",
    "chart": "M3 3v17h18 M7 15l4-5 4 2 6-8",
    "add": "M12 5v14M5 12h14",
    "all": "M3 3h7v7H3z M14 3h7v7h-7z M3 14h7v7H3z M14 14h7v7h-7z",
    "log": "M5 3h14v18H5z M9 8h6m-6 4h6m-6 4h4",
    "play": "M6 4l13 8-13 8z",
    "pause": "M6 6h12v12H6z",
    "open": "M13 4h7v7M20 4L10 14M10 5H4v15h15v-6",
    "edit": "M4 20l4-1L20 7l-3-3L5 16z M14 7l3 3",
    "refresh": "M20 11a8 8 0 1 0-2 6M20 4v7h-7",
    "server": "M3 4h18v6H3z M3 14h18v6H3z M7 7h1m-1 10h1",
    "power": "M12 3v9M7 6a8 8 0 1 0 10 0",
    "folder": "M3 5h7l2 2h9v12H3z",
    "bolt": "M13 2L4 14h7l-1 8 10-13h-8z",
    "chevronRight": "M9 6l6 6-6 6",
    "chevronDown": "M6 9l6 6 6-6",
    "dot": "M12 8a4 4 0 1 1-.01 0",
    "more": "M5 12h.1M12 12h.1M19 12h.1",
    "copy": "M8 8h12v13H8zM4 16V3h12",
    "mini": "M3 4h18v16H3zM11 11h7v6h-7z",
    "help": "M12 2a10 10 0 1 1-.01 0 M9 9a3 3 0 1 1 5 2.2c-1.2 1-2 1.3-2 2.8 M12 17h.01",
    "clock": "M12 7v5l3 2 M12 3a9 9 0 1 1-.01 0",
}


@lru_cache(maxsize=256)
def icon(name, color=GRAY, size=18):
    color = tone(color)
    fill = color if name == "dot" else "none"
    width = 3.5 if name == "more" else 1.8
    svg = f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24"><path fill="{fill}" stroke="{color}" stroke-width="{width}" stroke-linecap="round" stroke-linejoin="round" d="{PATHS[name]}"/></svg>'
    pm = QPixmap(size * 2, size * 2)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    QSvgRenderer(svg.encode()).render(p)
    p.end()
    pm.setDevicePixelRatio(2)
    return QIcon(pm)


def layout(parent, vertical=False, pad=0, gap=8):
    box = (QVBoxLayout if vertical else QHBoxLayout)(parent)
    box.setContentsMargins(*((pad,) * 4 if isinstance(pad, int) else pad))
    box.setSpacing(gap)
    return box


def frame(box, kind="", vertical=False, pad=0, gap=8, stretch=0):
    f = QFrame()
    f.setObjectName(kind)
    box.addWidget(f, stretch)
    return layout(f, vertical, pad, gap)


def label(box, text, size=13, color=INK, weight=400, stretch=0, wrap=False):
    w = QLabel()
    w.setTextFormat(Qt.PlainText)
    w.setText(text)
    w.setWordWrap(wrap)
    w.setProperty("ink", color)
    w.setStyleSheet(f"font-size:{size}px;color:{tone(color)};font-weight:{weight}")
    if stretch:
        w.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        w.setAccessibleName(text)
    box.addWidget(w, stretch)
    return w


class FittedName(QObject):
    """Elide display text only, keeping the original name for accessibility."""

    def __init__(self, target, name=""):
        super().__init__(target)
        target.setProperty("verbatim", True)
        target.installEventFilter(self)
        self.set_name(name)

    def set_name(self, name):
        target = self.parent()
        target.setAccessibleName(name)
        self.fit(target)

    @staticmethod
    def fit(target):
        button = isinstance(target, QPushButton)
        space = target.contentsRect().width() - 2
        if button:
            option = QStyleOptionButton()
            target.initStyleOption(option)
            content = target.style().subElementRect(
                QStyle.SE_PushButtonContents, option, target
            )
            space = content.width() - 2
            if not target.icon().isNull():
                space -= target.iconSize().width() + 6
        elif target.indent() > 0:
            space -= target.indent()
        title = target.fontMetrics().elidedText(
            target.accessibleName(), Qt.ElideMiddle, max(0, space)
        )
        target.setText(title.replace("&", "&&") if button else title)

    def eventFilter(self, target, event):
        if event.type() in (QEvent.Resize, QEvent.Show, QEvent.FontChange, QEvent.StyleChange):
            self.fit(target)
        return False


def button(box, text, callback, kind="", glyph=None, tip="", color=None):
    b = QPushButton(text)
    b.setObjectName(kind)
    b.setCursor(Qt.PointingHandCursor)
    b.setAutoDefault(False)
    if glyph:
        ink = color or (
            "white"
            if kind == "primary"
            else BLUE if kind in ("link", "selected") else GRAY
        )
        b.setIcon(icon(glyph, ink))
        b.setIconSize(QSize(19, 19) if kind in ("nav", "selected") else QSize(16, 16))
    if tip:
        b.setAccessibleName(tip)
    b.clicked.connect(lambda checked=False: callback())
    box.addWidget(b)
    return b


def line(box):
    f = QFrame()
    f.setObjectName("line")
    f.setFixedHeight(1)
    box.addWidget(f)


def check_style(kind):
    assets = Path(__file__).resolve().with_name("assets").as_posix()
    disabled = "#40516D" if DARK else "#CCD6E4"
    return f"""
        {kind}::indicator {{ width: 14px; height: 14px; border: 1px solid #93A4C0; border-radius: 4px; }}
        {kind}::indicator:hover, {kind}::indicator:focus {{ border-color: {tone(BLUE)}; }}
        {kind}::indicator:checked {{ background: {BLUE}; border-color: {BLUE}; image: url("{assets}/check.svg"); }}
        {kind}::indicator:indeterminate {{ background: {BLUE}; border-color: {BLUE}; image: url("{assets}/partial.svg"); }}
        {kind}::indicator:disabled {{ border-color:{disabled}; }}
        {kind}::indicator:checked:disabled, {kind}::indicator:indeterminate:disabled {{ background: {disabled}; }}
    """


def badge_style():
    pairs = (
        ("#53647C", "#EEF2F7", "#C4D1E4", "#2A3850"),
        ("#006D60", "#DEF6EF", "#5DE1C8", "#163E40"),
        ("#304EC4", "#EAF0FF", "#ABC5FF", "#263F68"),
        ("#A33142", "#FDEBED", "#FFADB6", "#4A2939"),
    )
    css = ""
    for code, pair in enumerate(pairs):
        fg, bg = pair[2:] if DARK else pair[:2]
        css += (
            f'QLabel[statusCode="{code}"] {{ color:{fg}; background:{bg};'
            'font-size:12px; font-weight:600; border-radius:6px; padding:4px 9px; }'
        )
    return css


def badge(box, text, code=0):
    w = QLabel()
    w.setTextFormat(Qt.PlainText)
    w.setText(tr(text))
    w.setProperty("statusCode", str(code))
    w.setFixedHeight(25)
    box.addWidget(w)
    return w


def clear(box):
    while box.count():
        item = box.takeAt(0)
        if item.widget():
            item.widget().hide()
            item.widget().deleteLater()
        elif item.layout():
            clear(item.layout())


def envelope(points, pixels):
    if len(points) <= pixels * 2:
        return points
    stride = max(2, len(points) // pixels)
    result = [points[0]]
    for start in range(1, len(points) - 1, stride):
        section = points[start : min(start + stride, len(points) - 1)]
        lo, hi = min(section, key=lambda v: v[1]), max(section, key=lambda v: v[1])
        result.extend(sorted([lo, hi]) if lo != hi else [lo])
    result.append(points[-1])
    return result


class Plot(QWidget):
    def __init__(self, color, scalar=False):
        super().__init__()
        self.color = color
        self.scalar = scalar
        self.traces = None
        self.setMinimumHeight(118 if not scalar else 108)
        self.setMouseTracking(True)
        self.data = []
        self._paths = {}
        self._series_key = None
        self.pointer = None
        self.unit = ""
        self.low = 0
        self.high = 100
        self.start = 0
        self.end = 1
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)

    def series(self, samples, column, gap, seconds, top, unit, end=None):
        now = time.time() if end is None else end
        signature = (
            id(samples),
            samples[-1] if len(samples) else None,
            len(samples),
            seconds,
            gap,
            top,
            unit,
            column,
        )
        if self._series_key == signature and 0 <= now - self.end < min(gap, 4):
            return
        self._series_key = signature
        self.unit = unit
        self.high = max(1, top)
        self.end = now
        self.start = self.end - seconds
        valid = [p for p in samples if self.start <= p[0] <= self.end]
        self.data = segment(valid, column, gap)
        self.update()

    def scalar_data(self, points):
        values = sorted(dict(points).items())
        self.data = [values] if values else []
        if values:
            self.start, self.end = values[0][0], max(values[0][0] + 1, values[-1][0])
            ys = [p[1] for p in values]
            self.low, self.high = min(ys), max(ys)
            if self.low == self.high:
                d = max(0.01, abs(self.low) * 0.05)
                self.low -= d
                self.high += d
        self.update()

    def mouseMoveEvent(self, event):
        self.pointer = event.position().x()
        self.pointer_y = event.position().y()
        self.update()

    def leaveEvent(self, event):
        self.pointer = None
        self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        f = QFont(self.font())
        if self.traces == []:
            self._paths = {}
            f.setPixelSize(13)
            p.setFont(f)
            p.setPen(QColor(tone(GRAY)))
            x, y = self.width() // 2, self.height() // 2
            tint = QColor(tone(self.color))
            tint.setAlpha(18)
            p.setBrush(tint)
            p.setPen(Qt.NoPen)
            p.drawEllipse(QPointF(x, y - 15), 23, 23)
            icon("chart", self.color, 23).paint(p, x - 11, y - 27, 23, 23)
            p.setPen(QColor(tone(GRAY)))
            p.drawText(
                QRectF(0, y + 14, self.width(), 24),
                Qt.AlignCenter,
                getattr(self, "empty_text", tr("暂无监视数据")),
            )
            p.end()
            return
        f.setPixelSize(11)
        p.setFont(f)
        left = 57 if self.scalar else 46 if self.unit.endswith("/s") else 36
        right = max(left + 10, self.width() - 6)
        top, bottom = 18, self.height() - 24

        def xy(x, y):
            return QPointF(
                left + (x - self.start) * (right - left) / (self.end - self.start),
                bottom - (y - self.low) * (bottom - top) / (self.high - self.low),
            )

        def fmt(x):
            if self.scalar:
                return f"{x:.3g}"
            return f"{x:.0f}" if self.high >= 100 else f"{x:.1f}"

        def tick(x):
            if self.scalar:
                return f"{x:.0f}"
            return time.strftime("%H:%M:%S", time.localtime(max(0, x)))

        for i in range(3):
            y = top + (bottom - top) * i / 2
            p.setPen(QPen(QColor("#384a66" if DARK else "#E3E9F2"), 1, Qt.DashLine))
            p.drawLine(QPointF(left, y), QPointF(right, y))
            p.setPen(QColor("#9CADE0" if DARK else "#77879F"))
            val = self.high - (self.high - self.low) * i / 2
            p.drawText(
                QRectF(0, y - 9, left - 7, 18),
                Qt.AlignRight | Qt.AlignVCenter,
                fmt(val),
            )
        for i in range(3):
            if self.scalar and self.end - self.start < 2 and i == 1:
                continue
            t = self.start + (self.end - self.start) * i / 2
            ax = [Qt.AlignLeft, Qt.AlignHCenter, Qt.AlignRight][i]
            p.drawText(
                QRectF(left, bottom + 4, right - left, 18),
                ax | Qt.AlignVCenter,
                tick(t),
            )
        closest = None
        groups = (
            self.traces
            if self.traces is not None
            else [("", self.color, g) for g in self.data]
        )
        paths = {}
        for tag, ink, group in groups:
            color = QColor(tone(ink))
            grad = QLinearGradient(0, top, 0, bottom)
            soft = QColor(color)
            soft.setAlpha(43 if self.traces is None else 18)
            grad.setColorAt(0, soft)
            soft.setAlpha(2)
            grad.setColorAt(1, soft)
            key = (id(group), right, bottom, self.start, self.end, self.low, self.high)
            cached = self._paths.get(key)
            if cached and cached[0] is group:
                path = cached[1]
            else:
                path = QPainterPath(xy(*group[0]))
                if self.scalar:
                    for point in group[1:]:
                        path.lineTo(xy(*point))
                else:
                    for a, b, c in cubics(envelope(group, max(80, int(right - left)))):
                        path.cubicTo(xy(*a), xy(*b), xy(*c))
            paths[key] = group, path
            fill = QPainterPath(path)
            fill.lineTo(xy(group[-1][0], self.low))
            fill.lineTo(xy(group[0][0], self.low))
            fill.closeSubpath()
            p.fillPath(fill, grad)
            p.strokePath(
                path, QPen(color, 2.1, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
            )
            p.setPen(Qt.NoPen)
            p.setBrush(color)
            if len(group) <= 28:
                for point in group:
                    p.drawEllipse(xy(*point), 2, 2)
            p.drawEllipse(xy(*group[-1]), 3.4, 3.4)
            if self.pointer is not None:
                target = self.start + (self.pointer - left) * (
                    self.end - self.start
                ) / (right - left)
                i = bisect_left(group, target, key=lambda pt: pt[0])
                near = min(
                    group[max(0, i - 1) : i + 1], key=lambda pt: abs(pt[0] - target)
                )
                dist = abs(xy(*near).x() - self.pointer)
                if tag:
                    dist += abs(xy(*near).y() - self.pointer_y)
                if closest is None or dist < closest[0]:
                    closest = (dist, near, color, tag)
        self._paths = paths
        if closest:
            x, y = closest[1]
            color, tag = closest[2:]
            pt = xy(x, y)
            p.setPen(QPen(color, 1, Qt.DashLine))
            p.drawLine(QPointF(pt.x(), top), QPointF(pt.x(), bottom))
            p.setBrush(color)
            p.drawEllipse(pt, 4, 4)
            caption = (
                ("Step " if self.scalar else tag)
                + tick(x)
                + "    "
                + (f"{y:.6g}" if self.scalar else f"{y:.2f}")
                + self.unit
            )
            p.setPen(color)
            p.drawText(
                QRectF(1, 0, self.width() - 4, 15),
                Qt.AlignRight | Qt.AlignVCenter,
                caption,
            )
        p.end()


DARK = False


def tone(col):
    if not DARK:
        return col
    return {
        INK: "#EBF1FC",
        GRAY: "#ACBCD3",
        BLUE: "#93ABFF",
        VIOLET: "#BBA1FF",
        TEAL: "#45D5C4",
        RED: "#FF99A4",
    }.get(col, col)
