"""Browser-style tabs. SSH workers belong to nodes, not to the visible panel."""

from i18n import tr

from dataclasses import dataclass, field

from PySide6.QtCore import QSignalBlocker, Qt
from PySide6.QtWidgets import (
    QApplication,
    QSizePolicy,
    QTabBar,
    QToolButton,
    QWidget,
    QHBoxLayout,
)

from manager import state_color
from visual import BLUE, button, frame, icon


@dataclass
class ViewState:
    page: int = 0
    seconds: int = 60
    scrolls: list = field(default_factory=lambda: [0] * 8)


class SessionTabs(QTabBar):
    def __init__(self, window, outer):
        super().__init__()
        self.w = window
        self.active = None
        self.states = {}
        row = frame(outer, "bar", pad=(12, 5, 12, 5), gap=7)
        self.manager = button(
            row,
            tr(" 服务器管理"),
            window.manage,
            "manager",
            "server",
            tr("返回服务器管理"),
            BLUE,
        )
        self.manager.setCheckable(True)
        self.setMovable(True)
        self.setUsesScrollButtons(True)
        self.setElideMode(Qt.ElideMiddle)
        self.setExpanding(False)
        self.setDrawBase(False)
        self.press = None
        self.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        row.addWidget(self)
        button(row, "", window.new_connection, "icon", "add", tr("新建 SSH 连接"))
        row.addStretch()
        self.currentChanged.connect(self.changed)
        self.tabBarClicked.connect(self.clicked)
        self.tabCloseRequested.connect(self.close_tab)
        self.hide()

    def mousePressEvent(self, event):
        index = self.tabAt(event.position().toPoint())
        self.press = None
        if (
            index >= 0
            and event.button() == Qt.LeftButton
            and self.active == self.tabData(index)
            and self.active not in (None, "records", "fleet")
        ):
            self.press = (self.active, event.position())
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event):
        press, self.press = self.press, None
        super().mouseReleaseEvent(event)
        if (
            press
            and self.active == press[0]
            and (press[1] - event.position()).manhattanLength()
            < QApplication.startDragDistance()
        ):
            self.w.rename_server(press[0])

    def clicked(self, index):
        # Clicking the last focused tab while in the manager emits no currentChanged.
        if index >= 0 and self.active is None and index == self.currentIndex():
            self.changed(index)

    def changed(self, index):
        if index >= 0:
            self.w.activate(self.tabData(index))

    def index(self, key):
        return next((i for i in range(self.count()) if self.tabData(i) == key), -1)

    def remember(self):
        if self.active in self.states:
            w = self.w
            current = self.states[self.active]
            current.page = w.page
            current.seconds = w.seconds
            current.scrolls[w.page] = w.scroll.verticalScrollBar().value()

    def focus_key(self, key):
        self.active = key
        self.manager.setChecked(key is None)
        self.setProperty("paused", key is None)
        self.style().unpolish(self)
        self.style().polish(self)
        if key is not None:
            self.ensure(key)
            with QSignalBlocker(self):
                self.setCurrentIndex(self.index(key))

    def ensure(self, key):
        if key in self.states:
            return
        self.states[key] = ViewState(page=5 if key == "records" else 0)
        with QSignalBlocker(self):
            index = self.addTab("")
            self.setTabData(index, key)
            holder = QWidget(self)
            holder.setFixedSize(46, 30)
            row = QHBoxLayout(holder)
            row.setContentsMargins(8, 3, 14, 3)
            close = QToolButton(holder)
            row.addWidget(close)
            close.setObjectName("tabClose")
            close.setFixedSize(24, 24)
            close.setText("×")
            close.setToolTip(tr("关闭标签页，SSH 保持连接"))
            close.clicked.connect(lambda: self.close_tab(self.index(key)))
            self.setTabButton(index, QTabBar.RightSide, holder)
            self.describe(index, key)
        self.show()

    def describe(self, i, key):
        if key in ("fleet", "records"):
            text, glyph = (
                (tr("全部监视"), "all")
                if key == "fleet"
                else (tr("存档管理"), "archive")
            )
            self.setTabText(i, text)
            self.setTabIcon(i, icon(glyph, BLUE))
            return
        s = key.server
        self.setTabText(i, s.name.replace("&", "&&"))
        self.setTabToolTip(
            i, tr("{0}  ·  {1}  ·  点击当前标签重命名").format(s.display, tr(key.state))
        )
        self.setTabIcon(i, icon("dot", state_color(key), 15))

    def sync(self):
        nodes = set(self.w.nodes)
        for i in reversed(range(self.count())):
            key = self.tabData(i)
            if key not in ("fleet", "records") and key not in nodes:
                self.drop(key)
            else:
                self.describe(i, key)
        self.setVisible(bool(self.count()))

    def close_tab(self, i):
        if i < 0:
            return
        key = self.tabData(i)
        self.drop(key)

    def drop(self, key):
        i = self.index(key)
        if i < 0:
            return
        close = self.tabButton(i, QTabBar.RightSide)
        with QSignalBlocker(self):
            self.removeTab(i)
        if close:
            close.deleteLater()
        self.states.pop(key, None)
        self.setVisible(bool(self.count()))
        if self.active == key:
            self.active = None
            if self.count():
                self.changed(self.currentIndex())
            else:
                self.w.manage()
