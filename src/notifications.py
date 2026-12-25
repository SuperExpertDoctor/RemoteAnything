"""Transient monitoring notices. Confirmation dialogs never use this timer."""

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QApplication, QFrame, QSystemTrayIcon
from connection import number
from i18n import tr
from visual import BLUE, RED, TEAL, GRAY, INK, button, frame, label, layout


class Notice(QFrame):
    def __init__(self, w):
        super().__init__(
            w,
            Qt.Tool
            | Qt.FramelessWindowHint
            | Qt.WindowStaysOnTopHint
            | Qt.WindowDoesNotAcceptFocus,
        )
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.w = w
        self.entries = []
        self.outer = layout(self, True, gap=6)

    def dismiss_ssh(self, node):
        for pane, title, owner in list(self.entries):
            if owner is node and "SSH " in title:
                self.drop(pane)

    def add(self, title, message, node, milliseconds):
        for card, old, owner in list(self.entries):
            if (
                node is not None
                and owner is node
                and (old == title or ("SSH " in old and "SSH " in title))
            ):
                self.drop(card)
        if len(self.entries) >= 3:
            self.drop(self.entries[0][0])
        card = frame(self.outer, "card", True, (16, 12, 16, 12), 6)
        pane = card.parentWidget()
        pane.setMaximumWidth(404)
        self.entries.append((pane, title, node))
        row = frame(card)
        color = (
            TEAL
            if ("GPU " in title or tr("  ·  SSH 连接已恢复") in title)
            else RED
            if node
            else BLUE
        )
        label(row, "●", 15, color)
        label(row, "RemoteAnything", 13, GRAY, 600)
        row.addStretch()
        button(row, "×", lambda: self.drop(pane), "icon", tip=tr("关闭"))
        label(card, title[:150], 15, INK, 650, wrap=True)
        label(card, message[:220], 13, GRAY, wrap=True)
        if node:
            actions = frame(card)
            actions.addStretch()

            def visit():
                self.drop(pane)
                self.w.restore_window()
                if node in self.w.nodes:
                    self.w.activate(node) if node.active else self.w.manage()

            if node.state == "连接失败":

                def retry():
                    self.drop(pane)
                    self.w.restore_window()
                    if node in self.w.nodes and not node.conn and not node.retry_at:
                        self.w.enter(node)

                button(actions, tr("重新连接"), retry, "primary", "refresh")
            else:
                button(actions, tr("查看服务器"), visit, "link", "right")
        timer = QTimer(pane)
        timer.setSingleShot(True)
        timer.timeout.connect(lambda: self.drop(pane))
        if milliseconds:
            timer.start(milliseconds)
        pane.show()
        self.place()
        self.show()
        self.raise_()

    def enterEvent(self, event):
        for pane, _, _ in self.entries:
            timer = pane.findChild(QTimer)
            if timer and timer.isActive():
                timer.setProperty("left", max(1000, timer.remainingTime()))
                timer.stop()
        super().enterEvent(event)

    def leaveEvent(self, event):
        for pane, _, _ in self.entries:
            timer = pane.findChild(QTimer)
            if timer and not timer.isActive() and timer.property("left"):
                timer.start(timer.property("left"))
        super().leaveEvent(event)

    def place(self):
        screen = self.w.screen().availableGeometry()
        self.setFixedWidth(min(404, screen.width() - 32))
        self.outer.activate()
        if len(self.entries) > 1 and self.sizeHint().height() > screen.height() - 40:
            self.drop(self.entries[0][0])
            return
        self.resize(self.width(), self.sizeHint().height())
        self.move(
            screen.right() - self.width() - 18, screen.bottom() - self.height() - 18
        )

    def drop(self, pane):
        if not any(e[0] is pane for e in self.entries):
            return
        self.entries = [e for e in self.entries if e[0] is not pane]
        pane.findChild(QTimer).stop()
        self.outer.removeWidget(pane)
        pane.hide()
        pane.deleteLater()
        if not self.entries:
            self.hide()
        else:
            self.place()


def alert(w, title, lines, node=None):
    if not lines or w.closing:
        return
    message = "\n".join(lines[:10])
    if len(lines) > 10:
        message += tr("\n另有 {0} 条").format(len(lines) - 10)
    w.log(tr("提醒"), title + "\n" + message, node)
    ms = number(w.preferences, "notifications/duration", 10, 300) * 1000
    if (
        w.tray
        and (not w.isVisible() or w.isMinimized())
        and QSystemTrayIcon.supportsMessages()
    ):
        w.tray.showMessage(title, message[:300], QSystemTrayIcon.Information, ms)
        return
    if w.notice is None:
        w.notice = Notice(w)
    w.notice.add(title, message, node, ms)
    QApplication.alert(w, min(ms, 5000))
