"""Bounded, session-only notification inbox shared by all workspace screens."""

import time
from collections import deque
from dataclasses import dataclass
from enum import Enum

from PySide6.QtCore import QPoint, QRect, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter, QPen
from PySide6.QtWidgets import (
    QFrame,
    QListWidget,
    QListWidgetItem,
    QStyle,
    QStyledItemDelegate,
    QSystemTrayIcon,
)

import visual
from i18n import tr
from visual import BLUE, GRAY, INK, button, frame, icon, label, layout, line, tone


class SSHStatus(Enum):
    CONNECTED = "连接成功"
    RECOVERED = "重连成功"
    FAILED = "连接失败"
    DISCONNECTED = "异常断开，无法连接"

    @property
    def success(self):
        return self in (self.CONNECTED, self.RECOVERED)


class GitStatus(Enum):
    COMMIT = "本地提交"
    PUSH = "推送成功"
    CONSENT = "网络辅助待确认"

    @property
    def success(self):
        return self != GitStatus.CONSENT


class Event(Enum):
    OPERATION = "操作失败"
    GPU = "GPU 空闲"
    EXIT = "进程已退出"
    TRANSFER = "传输完成"
    THRESHOLD = "指标达标"
    BEST = "最佳指标更新"
    INVALID = "数值异常"
    RISE = "指标突增"
    STALL = "指标停止更新"
    DISK = "存储空间不足"
    VRAM = "显存占用过高"
    OOM = "CUDA 显存不足"
    FINISH = "训练完成"
    POLICY = "资源规范异常"
    ANALYSIS = "AI 分析完成"

    @property
    def success(self):
        return self in (self.ANALYSIS, self.GPU, self.TRANSFER, self.THRESHOLD, self.BEST, self.FINISH)

    @property
    def category(self):
        return (
            self.name
            if self
            in (
                self.GPU,
                self.EXIT,
                self.TRANSFER,
                self.DISK,
                self.VRAM,
                self.OPERATION,
                self.POLICY,
                self.ANALYSIS,
            )
            else "training"
        )


@dataclass
class Message:
    name: str
    account: str
    status: SSHStatus | GitStatus | Event
    timestamp: str
    read: bool = False

    repository: str = ""
    detail: str = ""
    event_id: str = ""
    endpoint: str = ""

    def fields(self):
        if isinstance(self.status, Event):
            return (
                (tr("来源"), self.repository),
                (tr("服务器"), self.name),
                (tr("事件"), tr(self.status.value)),
                (self.timestamp[-8:], self.detail),
            )
        if isinstance(self.status, GitStatus):
            return (
                (tr("仓库"), self.repository),
                (tr("服务器"), self.name),
                (tr("事件"), tr(self.status.value)),
                (self.timestamp[-8:], self.detail),
            )
        return (
            (tr("服务器名称"), self.name),
            (tr("用户名@IP"), self.account),
            (tr("连接状态"), tr(self.status.value)),
            (tr("当前时间"), self.timestamp),
        )

    def text(self):
        return "\n".join(
            tr("{0}：{1}").format(key, value) for key, value in self.fields()
        )


class CardDelegate(QStyledItemDelegate):
    """Paint only visible rows, even when the inbox holds 100 events."""

    def __init__(self, listing, accent):
        super().__init__(listing)
        self.dark = visual.DARK
        self.accent = accent
        self.glyphs = [
            icon(name, GRAY, 16) for name in ("server", "user", "linkState", "clock")
        ]
        self.git_glyphs = [
            icon(name, GRAY, 16) for name in ("git", "server", "bell", "clock")
        ]
        self.regular = QFont(listing.font())
        self.regular.setPixelSize(13)
        self.strong = QFont(self.regular)
        self.strong.setPixelSize(15)
        self.strong.setWeight(QFont.DemiBold)
        self.badge = QFont(self.regular)
        self.badge.setWeight(QFont.DemiBold)
        self.step = max(26, QFontMetrics(self.strong).height() + 5)
        self.height = self.step * 4 + 32

    def paint(self, painter, option, index):
        message = index.data(Qt.UserRole)
        if not message:
            return
        painter.save()
        painter.setRenderHint(QPainter.Antialiasing)
        card = option.rect.adjusted(1, 5, -2, -5)
        hover = option.state & (QStyle.State_MouseOver | QStyle.State_HasFocus)
        border = "#384965" if self.dark else "#DEE5F0"
        bg = "#1D2B41" if self.dark else "#FFFFFF"
        if not message.read:
            bg = "#22324B" if self.dark else "#F6F9FF"
            border = "#405578" if self.dark else "#D5E2FA"
        painter.setBrush(QColor(bg))
        painter.setPen(QPen(QColor(self.accent if hover else border), 1))
        painter.drawRoundedRect(QRectF(card), 11, 11)
        if not message.read:
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor("#EF455B"))
            painter.drawEllipse(card.right() - 24, card.top() + 20, 8, 8)
        fields = message.fields()
        metrics = QFontMetrics(self.regular)
        labels = [tr("{0}：{1}").format(key, "") for key, _ in fields]
        value_x = (
            card.left() + 40 + max(metrics.horizontalAdvance(t) for t in labels) + 14
        )
        flags = Qt.AlignLeft | Qt.AlignVCenter | Qt.TextSingleLine
        for i, (_, value) in enumerate(fields):
            y = card.top() + 11 + i * self.step
            glyphs = (
                self.git_glyphs
                if isinstance(message.status, (GitStatus, Event))
                else self.glyphs
            )
            glyphs[i].paint(
                painter, QRect(card.left() + 15, y + (self.step - 16) // 2, 16, 16)
            )
            painter.setFont(self.regular)
            painter.setPen(QColor(tone(GRAY)))
            painter.drawText(
                QRect(card.left() + 40, y, value_x - card.left() - 40, self.step),
                flags,
                labels[i],
            )
            rect = QRect(
                value_x, y, card.right() - value_x - (36 if i == 0 else 15), self.step
            )
            if i == 2:
                ok = message.status.success
                if self.dark:
                    fill, ink = ("#143F40", "#67E6CB") if ok else ("#4B2A39", "#FFABB6")
                else:
                    fill, ink = ("#DCF6EF", "#007B67") if ok else ("#FFE8EC", "#B32A43")
                painter.setFont(self.badge)
                rect.setWidth(
                    min(
                        rect.width(),
                        painter.fontMetrics().horizontalAdvance(value) + 31,
                    )
                )
                rect.adjust(0, 2, 0, -2)
                painter.setPen(Qt.NoPen)
                painter.setBrush(QColor(fill))
                painter.drawRoundedRect(QRectF(rect), 7, 7)
                painter.setBrush(QColor(ink))
                painter.drawEllipse(
                    rect.left() + 9, rect.top() + rect.height() // 2 - 3, 6, 6
                )
                rect.adjust(20, 0, -5, 0)
            else:
                ink = tone(INK)
                if i == 0:
                    painter.setFont(self.strong)
            painter.setPen(QColor(ink))
            painter.drawText(
                rect,
                flags,
                painter.fontMetrics().elidedText(value, Qt.ElideMiddle, rect.width()),
            )
        painter.restore()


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
        return btn

    @property
    def unread(self):
        return sum(not item.read for item in self.entries)

    def refresh(self):
        count = self.unread
        tip = tr("通知中心 · {0} 条未读").format(count)
        image = bell(bool(count))
        for btn in self.buttons:
            btn.setAccessibleDescription(tip)
            btn.setAccessibleName(tip)
            btn.setIcon(image)
        if self.panel and self.panel.isVisible():
            self.panel.count.setText(tr("{0} 条未读").format(count))
            self.panel.count.setVisible(bool(count))
            self.panel.all.setEnabled(bool(count))
            self.panel.sweep.setEnabled(bool(self.entries))

    def post(self, node, status, repository="", detail="", event_id=""):
        server = node.server
        item = Message(
            server.name or server.default_name,
            f"{server.user}@{server.host}",
            status,
            time.strftime("%Y-%m-%d  %H:%M:%S"),
            repository=repository,
            detail=detail,
            event_id=event_id,
            endpoint=self.w.log_key(node) if event_id else "",
        )
        self.entries.appendleft(item)
        if self.panel and self.panel.isVisible():
            self.panel.insert(item)
            if len(self.entries) <= 3:
                self.panel.fit()
        self.refresh()
        return item

    def open(self, anchor=None):
        if self.panel is not None:
            self.panel.close()
        panel = Panel(self)
        self.panel = panel
        anchor = anchor or next(
            (b for b in self.buttons if b.isVisible()), self.buttons[0]
        )
        panel.anchor = anchor
        panel.fit()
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
        accent = "#087968" if inbox.w.theme == "薄荷" else tone(BLUE)
        box = frame(layout(self, True), "card", True, (14, 12, 14, 10), 6, 1)
        row = frame(box, gap=5)
        symbol = label(row, "")
        symbol.setPixmap(icon("bell", accent, 21).pixmap(21, 21))
        label(row, tr("通知中心"), 17, INK, 650)
        self.count = label(row, "", 12, BLUE, 600)
        self.count.setFixedHeight(23)
        self.count.setStyleSheet(
            f"font-size:12px;color:{accent};font-weight:600;background:{'#2C4262' if visual.DARK else '#E9F0FB'};border-radius:10px;padding:0 8px"
        )
        row.addStretch()
        self.all = button(row, tr("全部标记已读"), self.mark_all, "link")
        self.all.setStyleSheet(
            f"QPushButton:disabled {{color:{tone(GRAY)};background:transparent;border-color:transparent}}"
        )
        self.sweep = button(
            row, "", self.ask_clear, "icon", "broom", tr("清空全部通知")
        )
        self.dismiss = button(row, "", self.close, "icon", "closeNotice", tr("关闭"))
        for btn in [self.sweep, self.dismiss]:
            btn.setIconSize(QSize(19, 19))
            btn.setFixedWidth(32)
        line(box)
        self.listing = QListWidget()
        self.listing.setObjectName("notifications")
        self.listing.setAccessibleName(tr("通知中心"))
        self.listing.setMouseTracking(True)
        self.listing.setCursor(Qt.PointingHandCursor)
        self.listing.setUniformItemSizes(True)
        self.listing.setVerticalScrollMode(QListWidget.ScrollPerPixel)
        self.listing.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.cards = CardDelegate(self.listing, accent)
        self.listing.setItemDelegate(self.cards)
        self.listing.itemClicked.connect(self.select)
        self.listing.itemActivated.connect(self.select)
        self.empty = label(box, tr("暂无通知"), 14, GRAY, stretch=1)
        self.empty.setAlignment(Qt.AlignCenter)
        box.addWidget(self.listing, 1)
        self.listing.hide()
        for item in reversed(inbox.entries):
            self.insert(item)

    def fit(self):
        origin = self.anchor.mapToGlobal(QPoint(0, 0))
        screen = self.anchor.screen().availableGeometry().adjusted(10, 10, -10, -10)
        rows = min(3, self.listing.count())
        height = 72 + (rows * self.cards.height if rows else 112)
        self.resize(
            min(454, screen.width()),
            min(height, screen.height(), self.inbox.w.height() - 48),
        )
        self.move(
            max(screen.left(), min(origin.x() - 12, screen.right() - self.width())),
            max(
                screen.top(),
                min(origin.y() - self.height() - 8, screen.bottom() - self.height()),
            ),
        )

    def insert(self, message):
        self.listing.show()
        self.empty.hide()
        row = QListWidgetItem(message.text())
        row.setData(Qt.UserRole, message)
        row.setSizeHint(QSize(0, self.cards.height))
        if max(len(message.name), len(message.account)) > 23:
            row.setData(Qt.AccessibleDescriptionRole, message.text())
        self.listing.insertItem(0, row)
        if self.listing.count() > self.inbox.entries.maxlen:
            self.listing.takeItem(self.listing.count() - 1)

    def select(self, row):
        row.data(Qt.UserRole).read = True
        self.listing.setCurrentItem(row)
        self.listing.viewport().update()
        self.inbox.refresh()
        message = row.data(Qt.UserRole)
        if message.event_id:
            w=self.inbox.w
            n=next((v for v in w.nodes if w.log_key(v)==message.endpoint),None)
            if n:
                self.close()
                n.review_selected=message.event_id
                w.activate(n,13)

    def mark_all(self):
        for entry in self.inbox.entries:
            entry.read = True
        self.listing.viewport().update()
        self.inbox.refresh()

    def ask_clear(self):
        from PySide6.QtWidgets import QMessageBox

        if (
            QMessageBox.question(
                self,
                tr("清空全部通知"),
                tr("确定清空所有已读和未读通知？此操作不可撤销。会话日志将保留。"),
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No,
            )
            == QMessageBox.Yes
        ):
            self.clear_all()

    def clear_all(self):
        self.inbox.entries.clear()
        self.listing.clear()
        self.listing.hide()
        self.empty.show()
        self.fit()
        self.inbox.refresh()

    def closeEvent(self, event):
        if self.inbox.panel is self:
            self.inbox.panel = None
        super().closeEvent(event)


def muted(w, critical=False):
    hour = time.localtime().tm_hour
    return (
        w.preferences.value("notify/quiet", False, type=bool)
        and (hour >= 22 or hour < 8)
        and not (critical and w.preferences.value("notify/critical", True, type=bool))
    )


def alert(w, title, lines, node, *, status: SSHStatus | None = None):
    """Log all events. Only explicit SSH outcomes reach the inbox and tray."""
    if not lines or w.closing:
        return
    message = "\n".join(lines[:10])
    if len(lines) > 10:
        message += tr("\n另有 {0} 条").format(len(lines) - 10)
    w.log(tr("提醒"), title + "\n" + message, node)
    if status is None or not w.preferences.value("notify/ssh", True, type=bool):
        return
    item = w.notice.post(node, status)
    if muted(w, not status.success) or display(w,node,item):
        return
    if (
        w.tray
        and (not w.isVisible() or w.isMinimized())
        and QSystemTrayIcon.supportsMessages()
    ):
        w.tray.showMessage(
            "RemoteAnything · SSH",
            item.text(),
            QSystemTrayIcon.Information if status.success else QSystemTrayIcon.Warning,
        )


def display(w,node,item):
    if hasattr(w,"ops"):
        key="ai_popup" if item.status==Event.ANALYSIS else "popup"
        if not w.ops.config[key]:
            return True
        if w.isVisible() and not w.isMinimized():
            from ops.views import toast
            toast(w,node,item)
            return True
    return False


def notify(w, node, status, source, detail, event_id=""):
    if w.closing or not detail:
        return
    detail = str(detail)[:320]
    w.log(tr(status.value), source[:120] + " · " + detail, node)
    if not w.preferences.value("notify/" + status.category, True, type=bool):
        return
    item = w.notice.post(node, status, source[:120], detail, event_id) if event_id else w.notice.post(node, status, source[:120], detail)
    if muted(w, status in (Event.OOM, Event.INVALID, Event.EXIT)):
        return
    if display(w,node,item):
        return
    if (
        w.tray
        and (not w.isVisible() or w.isMinimized())
        and QSystemTrayIcon.supportsMessages()
    ):
        w.tray.showMessage(
            "RemoteAnything · " + tr(status.value),
            item.text(),
            QSystemTrayIcon.Information if status.success else QSystemTrayIcon.Warning,
        )


def operation_failed(w, node, source, reason):
    """The notification summary excludes shell output, command lines and arguments."""
    if w.closing:
        return
    import re

    brief = str(reason or tr("请求失败")).splitlines()[0][:160]
    if re.search(
        r"(?i)password|token|://|authorization|private key|passphrase|secret|[?&]key=",
        brief,
    ):
        brief = tr("请在操作页面查看详情")
    notify(w, node, Event.OPERATION, source, brief)


def git_alert(w, node, status, repository, detail):
    if w.closing:
        return
    if not w.preferences.value("notify/git", True, type=bool):
        return
    item = w.notice.post(node, status, repository, detail)
    if muted(w) or display(w,node,item):
        return
    if (
        w.tray
        and (not w.isVisible() or w.isMinimized())
        and QSystemTrayIcon.supportsMessages()
    ):
        w.tray.showMessage(
            "RemoteAnything · " + tr(status.value),
            item.text(),
            QSystemTrayIcon.Information,
        )
