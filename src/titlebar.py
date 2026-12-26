"""A single menu and title row with system move and resize operations."""

from i18n import tr
from PySide6.QtCore import QEvent, Qt
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import QAbstractButton, QApplication, QMenuBar, QWidget

from visual import INK, layout, tone


class CaptionButton(QAbstractButton):
    def __init__(self, role, callback):
        super().__init__()
        self.role = role
        self.setFixedSize(46, 34)
        self.setAttribute(Qt.WA_Hover)
        self.setFocusPolicy(Qt.NoFocus)
        self.clicked.connect(callback)
        self.describe(role)

    def describe(self, name):
        self.setAccessibleName(name)
        self.setAccessibleDescription(tr(name))
        self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        fg = QColor(tone(INK))
        if self.underMouse() or self.isDown():
            if self.role == "关闭":
                p.fillRect(
                    self.rect(), QColor("#B62938" if self.isDown() else "#D92D40")
                )
                fg = QColor("white")
            else:
                bg = QColor(fg)
                bg.setAlpha(42 if self.isDown() else 23)
                p.fillRect(self.rect(), bg)
        p.setPen(QPen(fg, 1))
        p.translate(self.width() // 2, self.height() // 2)
        if self.role == "最小化":
            p.drawLine(-5, 0, 5, 0)
        elif self.role == "关闭":
            p.setRenderHint(QPainter.Antialiasing)
            p.drawLine(-5, -5, 5, 5)
            p.drawLine(-5, 5, 5, -5)
        elif self.window().isMaximized():
            p.drawRect(-5, -3, 8, 8)
            p.drawLine(-3, -5, 5, -5)
            p.drawLine(5, -5, 5, 3)
            p.drawLine(-3, -5, -3, -4)
            p.drawLine(4, 3, 5, 3)
        else:
            p.drawRect(-5, -5, 10, 10)
        p.end()


class ResizeHandle(QWidget):
    def __init__(self, window, edges, cursor):
        super().__init__(window)
        self.edges = edges
        self.setCursor(cursor)

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.window().windowHandle().startSystemResize(self.edges)


class TitleBar(QMenuBar):
    def __init__(self, window):
        super().__init__(window)
        self.setNativeMenuBar(False)
        self.drag_origin = None
        controls = QWidget(self)
        row = layout(controls, gap=0)
        self.minimize = CaptionButton("最小化", window.showMinimized)
        self.maximize = CaptionButton("最大化", self.toggle_size)
        self.close_button = CaptionButton("关闭", window.close)
        for button in (self.minimize, self.maximize, self.close_button):
            row.addWidget(button)
        self.setCornerWidget(controls, Qt.TopRightCorner)
        self.handles = [
            ResizeHandle(window, edge, cursor)
            for edge, cursor in (
                (Qt.TopEdge, Qt.SizeVerCursor),
                (Qt.BottomEdge, Qt.SizeVerCursor),
                (Qt.LeftEdge, Qt.SizeHorCursor),
                (Qt.RightEdge, Qt.SizeHorCursor),
                (Qt.TopEdge | Qt.LeftEdge, Qt.SizeFDiagCursor),
                (Qt.BottomEdge | Qt.RightEdge, Qt.SizeFDiagCursor),
                (Qt.TopEdge | Qt.RightEdge, Qt.SizeBDiagCursor),
                (Qt.BottomEdge | Qt.LeftEdge, Qt.SizeBDiagCursor),
            )
        ]
        window.installEventFilter(self)
        self.align_menu()

    def align_menu(self):
        # At 1x, rounding the Chinese font baseline places the ink one pixel
        # above the icon. Keep the same hit area when correcting that offset.
        self.setStyleSheet(
            "QMenuBar::item {padding:9px 13px 7px 13px;}"
            if self.devicePixelRatioF() == 1
            else ""
        )

    def eventFilter(self, obj, event):
        if event.type() == QEvent.DevicePixelRatioChange:
            self.align_menu()
        if obj is self.window() and event.type() in (
            QEvent.Resize,
            QEvent.WindowStateChange,
            QEvent.Show,
        ):
            full = obj.isMaximized() or obj.isFullScreen()
            self.maximize.describe("还原" if full else "最大化")
            width, height = obj.width(), obj.height()
            for handle in self.handles:
                edges = handle.edges
                side = bool(edges & (Qt.LeftEdge | Qt.RightEdge))
                end = bool(edges & (Qt.TopEdge | Qt.BottomEdge))
                pad = 8 if side and end else 4
                x = width - pad if edges & Qt.RightEdge else 0
                y = height - pad if edges & Qt.BottomEdge else 0
                handle.setGeometry(x, y, pad if side else width, pad if end else height)
                handle.setVisible(not full)
                if not full:
                    handle.raise_()
        return super().eventFilter(obj, event)

    def toggle_size(self):
        w = self.window()
        if w.isMaximized() or w.isFullScreen():
            w.showNormal()
        else:
            w.showMaximized()

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton and not self.actionAt(
            event.position().toPoint()
        ):
            self.drag_origin = event.position().toPoint()
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self.drag_origin is not None and event.buttons() & Qt.LeftButton:
            if (
                event.position().toPoint() - self.drag_origin
            ).manhattanLength() >= QApplication.startDragDistance():
                self.drag_origin = None
                self.window().windowHandle().startSystemMove()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        self.drag_origin = None
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.LeftButton and not self.actionAt(
            event.position().toPoint()
        ):
            self.drag_origin = None
            self.toggle_size()
            event.accept()
            return
        super().mouseDoubleClickEvent(event)
