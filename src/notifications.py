"""Bounded, session-only notification inbox shared by all workspace screens."""

from collections import deque
from dataclasses import dataclass
import time
import weakref

from PySide6.QtCore import Qt, QPoint, QSize
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import (
    QFrame,
    QListWidget,
    QListWidgetItem,
    QPlainTextEdit,
    QSystemTrayIcon,
)

from i18n import tr
from visual import BLUE, GRAY, INK, button, frame, icon, label, layout, line


@dataclass(eq=False)
class Message:
    title: str
    body: str
    timestamp: str
    server: object
    read: bool = False


def bell(unread):
    base = icon("bell", BLUE, 22)
    if not unread:
        return base
    pix = base.pixmap(44, 44)
    with QPainter(pix) as painter:
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(QPen(Qt.white, 2))
        painter.setBrush(QColor("#EF334E"))
        painter.drawEllipse(26, 1, 16, 16)
    return type(base)(pix)


class Inbox:
    """Do not keep SSH connections, dialogs or unbounded event history alive."""

    def __init__(self, w):
        self.w = w
        self.entries = deque(maxlen=100)
        self.buttons = []
        self.panel = None

    def attach(self, row):
        btn = button(row, "", lambda: self.open(btn), "icon")
        btn.setIconSize(QSize(21, 21))
        btn.setFixedWidth(34)
        self.buttons.append(btn)
        self.refresh()

    @property
    def unread(self):
        return sum(not item.read for item in self.entries)

    def refresh(self):
        count = self.unread
        tip = tr("通知中心 · {0} 条未读").format(count)
        image = bell(bool(count))
        for btn in self.buttons:
            btn.setToolTip(tip)
            btn.setAccessibleName(tip)
            btn.setIcon(image)
        if self.panel and self.panel.isVisible():
            self.panel.count.setText(tr("{0} 条未读").format(count))
            self.panel.all.setEnabled(bool(count))
            self.panel.sweep.setEnabled(bool(self.entries))

    def post(self, title, body, node):
        item = Message(
            title[:300],
            body[:2000],
            time.strftime("%m-%d  %H:%M:%S"),
            weakref.ref(node) if node else None,
        )
        self.entries.appendleft(item)
        if self.panel and self.panel.isVisible():
            self.panel.insert(item)
        self.refresh()

    def open(self, anchor=None):
        if self.panel is not None:
            self.panel.close()
        panel = Panel(self)
        self.panel = panel
        anchor = anchor or next(
            (b for b in self.buttons if b.isVisible()), self.buttons[0]
        )
        origin = anchor.mapToGlobal(QPoint(0, 0))
        screen = anchor.screen().availableGeometry().adjusted(10, 10, -10, -10)
        width = min(446, screen.width())
        height = min(496, screen.height(), self.w.height() - 48)
        panel.resize(width, height)
        panel.move(
            max(screen.left(), min(origin.x() - 12, screen.right() - width)),
            max(screen.top(), min(origin.y() - height - 8, screen.bottom() - height)),
        )
        panel.show()
        self.refresh()

    def hide(self):
        if self.panel:
            self.panel.close()


class Panel(QFrame):
    def __init__(self, inbox):
        super().__init__(inbox.w, Qt.Popup | Qt.FramelessWindowHint)
        self.inbox = inbox
        self.setAttribute(Qt.WA_DeleteOnClose)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.current = None
        box = frame(layout(self, True), "card", True, 16, 10, 1)
        row = frame(box, gap=4)
        label(row, tr("通知中心"), 17, INK, 650)
        self.count = label(row, "", 12, GRAY)
        row.addStretch()
        self.all = button(row, tr("全部标记已读"), self.mark_all, "link")
        self.sweep = button(
            row, "", self.clear_all, "icon", "broom", tr("清空全部通知")
        )
        self.sweep.setAccessibleName(tr("清空全部通知"))
        self.sweep.setIconSize(QSize(19, 19))
        button(row, "×", self.close, "icon", tip=tr("关闭"))
        line(box)
        self.listing = QListWidget()
        self.listing.setObjectName("notifications")
        self.listing.setSpacing(2)
        self.listing.setIconSize(QSize(14, 14))
        self.listing.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.listing.setTextElideMode(Qt.ElideMiddle)
        self.listing.itemClicked.connect(self.select)
        self.listing.itemActivated.connect(self.select)
        self.empty = label(box, tr("暂无通知"), 14, GRAY, stretch=1)
        self.empty.setAlignment(Qt.AlignCenter)
        box.addWidget(self.listing, 1)
        self.listing.setVisible(False)
        self.detail = QPlainTextEdit()
        self.detail.setReadOnly(True)
        self.detail.setMaximumHeight(125)
        box.addWidget(self.detail)
        self.detail.hide()
        self.visit = button(box, tr("查看服务器"), self.goto, "link", "right")
        self.visit.hide()
        for item in reversed(inbox.entries):
            self.insert(item)

    def insert(self, message):
        self.listing.show()
        self.empty.hide()
        row = QListWidgetItem()
        row.setData(Qt.UserRole, message)
        row.setSizeHint(QSize(0, 62))
        self.style_row(row)
        self.listing.insertItem(0, row)
        if self.listing.count() > self.inbox.entries.maxlen:
            removed = self.listing.takeItem(self.listing.count() - 1)
            if removed.data(Qt.UserRole) is self.current:
                self.current = None
                self.detail.hide()
                self.visit.hide()

    def style_row(self, row):
        item = row.data(Qt.UserRole)
        row.setIcon(
            icon("clock" if item.read else "dot", GRAY if item.read else "#EF334E")
        )
        font = row.font()
        font.setBold(not item.read)
        row.setFont(font)
        row.setText(item.title.replace("\n", " ") + "\n" + item.timestamp)
        row.setToolTip(item.timestamp)

    def select(self, row):
        item = row.data(Qt.UserRole)
        item.read = True
        self.current = item
        self.listing.setCurrentItem(row)
        self.style_row(row)
        self.detail.setPlainText(item.title + "\n" + item.body)
        self.detail.show()
        self.visit.setVisible(bool(item.server and item.server() in self.inbox.w.nodes))
        self.inbox.refresh()

    def mark_all(self):
        for i in range(self.listing.count()):
            row = self.listing.item(i)
            row.data(Qt.UserRole).read = True
            self.style_row(row)
        self.inbox.refresh()

    def clear_all(self):
        self.inbox.entries.clear()
        self.current = None
        self.listing.clear()
        self.listing.hide()
        self.detail.clear()
        self.detail.hide()
        self.visit.hide()
        self.empty.show()
        self.inbox.refresh()

    def goto(self):
        if not self.current or not self.current.server:
            return
        node = self.current.server()
        w = self.inbox.w
        self.close()
        if node in w.nodes and node.active:
            w.activate(node)
        else:
            w.manage()

    def closeEvent(self, event):
        if self.inbox.panel is self:
            self.inbox.panel = None
        super().closeEvent(event)


def alert(w, title, lines, node=None):
    if not lines or w.closing:
        return
    message = "\n".join(lines[:10])
    if len(lines) > 10:
        message += tr("\n另有 {0} 条").format(len(lines) - 10)
    w.log(tr("提醒"), title + "\n" + message, node)
    w.notice.post(title, message, node)
    if (
        w.tray
        and (not w.isVisible() or w.isMinimized())
        and QSystemTrayIcon.supportsMessages()
    ):
        w.tray.showMessage(title, message[:300], QSystemTrayIcon.Information)
