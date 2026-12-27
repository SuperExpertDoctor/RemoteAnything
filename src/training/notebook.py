"""Lightweight, server-local tabs. Only the foreground tab mounts its widgets."""

from dataclasses import dataclass, field

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QFrame, QScrollArea, QSizePolicy

from i18n import tr
from visual import BLUE, GRAY, INK, button, frame, layout, tone


def ready(job):
    return bool(job.worker and job.state == "运行中")


def native(job):
    return ready(job) and job.board.mode == "launch"


@dataclass
class Notebook:
    entries: list = field(default_factory=list)
    current: tuple | None = None
    scroll: int = 0
    primary: dict = field(default_factory=dict)
    anchors: dict = field(default_factory=dict)

    def open(self, keys, browser=False, primary=None):
        token = ("web" if browser else "chart", tuple(sorted(keys)))
        if token not in self.entries:
            # Limit page metadata, even when trying many combinations of runs.
            if len(self.entries) >= 32:
                self.close(self.entries[0])
            self.entries.append(token)
        if primary:
            self.primary[token] = primary
        self.current = token

    def close(self, token):
        i = self.entries.index(token)
        self.entries.remove(token)
        self.anchors.pop(token, None)
        self.primary.pop(token, None)
        if token == self.current:
            self.current = (
                self.entries[min(i, len(self.entries) - 1)] if self.entries else None
            )

    def prune(self, lookup):
        for token in list(self.entries):
            kind, keys = token
            test = ready if kind == "web" else native
            if not all(k in lookup and test(lookup[k][1]) for k in keys):
                active = token == self.current
                self.close(token)
                if active:
                    self.current = None


def tab_strip(manager):
    book = manager.book
    w = manager.w
    if not book.entries:
        # The commands already occupy the title row. Keep the management tab
        # right-aligned without reserving a second empty strip.
        return management_button(manager, w.top)
    row = frame(w.stack, gap=8)
    viewport = QScrollArea()
    viewport.setFrameShape(QFrame.NoFrame)
    viewport.setAccessibleName(tr("已打开的看板"))
    viewport.setWidgetResizable(True)
    viewport.setFixedHeight(37)
    viewport.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
    viewport.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
    viewport.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
    tabs = QFrame()
    content = layout(tabs, False, 0, 6)
    viewport.setWidget(tabs)
    tabs.setAutoFillBackground(False)
    row.addWidget(viewport, 1)
    active = None
    for token in book.entries:
        kind, keys = token
        j = manager.lookup[book.primary.get(token, keys[0])][1]
        name = j.board.name
        if len(keys) > 1:
            name = tr("对比") + " · " + name + " +" + str(len(keys) - 1)
        elif kind == "web":
            name = "TensorBoard · " + name
        selected = token == book.current
        group = frame(content, "metricTab", pad=(4, 1, 4, 1), gap=0)
        tab = group.parentWidget()
        if selected:
            active = tab
        tint = "rgba(65,102,228,0.14)" if selected else "rgba(118,143,191,0.08)"
        color = tone(BLUE if selected else INK)
        tab.setStyleSheet(
            "QFrame#metricTab{border-radius:8px;background:" + tint + ";}"
            "QPushButton#link {min-height:27px;padding:0 6px;color:"
            + color
            + ";font-weight:550;}"
            "QPushButton#icon {min-height:24px;min-width:24px;padding:0;border-radius:6px;}"
        )
        text = tab.fontMetrics().elidedText(
            name, Qt.ElideMiddle, 138 if manager.s.compact else 182
        )
        label = button(
            group,
            text.replace("&", "&&"),
            lambda t=token: manager.show_tab(t),
            "link",
            "open" if kind == "web" else "chart",
            name,
            BLUE if selected else GRAY,
        )
        label.setObjectName("link")
        label.setCheckable(True)
        label.setChecked(selected)
        label.setAutoExclusive(True)
        close = button(
            group,
            "",
            lambda t=token: manager.close_tab(t),
            "icon",
            "closeNotice",
            tr("关闭看板") + " · " + name,
        )
        close.setFixedSize(26, 26)
    content.addStretch()
    h = viewport.horizontalScrollBar()
    left = button(
        row,
        "",
        lambda: h.setValue(h.value() - viewport.width() // 2),
        "icon",
        "left",
        tr("向左滚动"),
    )
    right = button(
        row,
        "",
        lambda: h.setValue(h.value() + viewport.width() // 2),
        "icon",
        "right",
        tr("向右滚动"),
    )

    def overflow():
        available = viewport.width() + sum(
            b.sizeHint().width() + row.spacing()
            for b in (left, right)
            if not b.isHidden()
        )
        for b in (left, right):
            b.setVisible(tabs.minimumSizeHint().width() > available)

    def restore():
        overflow()
        h.setValue(book.scroll)
        if active is not None:
            viewport.ensureWidgetVisible(active, 3, 0)
        h.valueChanged.connect(lambda value: setattr(book, "scroll", value))

    left.hide()
    right.hide()
    h.rangeChanged.connect(overflow)
    QTimer.singleShot(0, viewport, restore)
    management_button(manager, row)
    return row


def management_button(manager, row):
    book = manager.book
    manage = button(
        row, tr("实例管理"), lambda: manager.show_tab(None), "link", "server"
    )
    manage.setCheckable(True)
    manage.setChecked(book.current is None)
    manage.setAutoExclusive(True)
    manage.setStyleSheet(
        "QPushButton{min-height:32px;padding:0 12px;border-radius:7px;}"
        "QPushButton:checked{background:rgba(73,111,246,0.14);font-weight:600;}"
    )
    return row
