"""Commit topology, row model and vector painting for the Git history."""

from datetime import datetime

from PySide6.QtCore import QAbstractTableModel, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (
    QAbstractItemView,
    QFrame,
    QHeaderView,
    QStyle,
    QStyledItemDelegate,
    QTableView,
)

import visual
from i18n import tr
from visual import BLUE, GRAY, INK, TEAL, VIOLET, tone

COLORS = (BLUE, TEAL, VIOLET, "#D5772E", "#CB548C", "#438DCC")
HEADERS = ("提交图", "提交说明", "作者", "提交时间", "哈希")
MAX_LANES = 32


def layout_rows(rows, frontier=()):
    """Carry one lane per pending parent. Each edge spans two adjacent row centers."""
    lanes = list(frontier)
    result = []
    color = 1
    for sha, parents, *_ in rows:
        old = dict(lanes)
        if sha not in old:
            lanes.append((sha, 0 if not lanes else color))
            if len(lanes) > 1:
                color += 1
        index = next(i for i, (key, _) in enumerate(lanes) if key == sha)
        tint = lanes[index][1]
        after = lanes[:index] + lanes[index + 1 :]
        insert = index
        pending = dict(after)
        for j, parent in enumerate(parents):
            if parent not in pending:
                after.insert(insert, (parent, tint if not j else color))
                pending[parent] = after[insert][1]
                insert += 1
                if j:
                    color += 1
            elif j == 0:
                # Keep the mainline's lane when two pending tips converge.
                other = next(k for k, p in enumerate(after) if p[0] == parent)
                if other >= index:
                    after.pop(other)
                    after.insert(index, (parent, tint))
                    insert += 1
        dest = {key: i for i, (key, _) in enumerate(after)}
        edges = []
        for a, (key, hue) in enumerate(lanes):
            for target in parents if key == sha else [key]:
                b = dest[target]
                if min(a, b) < MAX_LANES:
                    edges.append((a, b, hue if target in old else after[b][1]))
        result.append((index, tint, edges))
        lanes = after
    return result, tuple(lanes)


def timestamp(value):
    try:
        return datetime.fromtimestamp(value).strftime("%Y-%m-%d %H:%M")
    except (OSError, ValueError, OverflowError):
        return "—"


def badges(info):
    result = {}
    head, current = info["head"], info["current"]
    if head:
        result[head] = [
            (
                "HEAD → " + current.removeprefix("refs/heads/") if current else "HEAD",
                BLUE,
            )
        ]
    for ref, sha in info["refs"].items():
        if ref == current:
            continue
        kind, name = ref.split("/", 2)[1:]
        color = {"heads": TEAL, "remotes": GRAY, "tags": "#CC822D"}[kind]
        result.setdefault(sha, []).append((name, color))
    return result


class History(QAbstractTableModel):
    def __init__(self, parent):
        super().__init__(parent)
        self.rows = []
        self.labels = {}
        self.graph = []
        self.frontier = ()
        self.incoming = ()

    def populate(self, rows, labels, frontier=()):
        self.beginResetModel()
        self.rows = rows
        self.labels = labels
        self.incoming = frontier
        self.graph, self.frontier = layout_rows(rows, frontier)
        self.endResetModel()

    def rowCount(self, parent=None):
        return 0 if parent is not None and parent.isValid() else len(self.rows)

    def columnCount(self, parent=None):
        return len(HEADERS)

    def headerData(self, i, orientation, role=Qt.DisplayRole):
        if orientation == Qt.Horizontal and role == Qt.DisplayRole:
            return tr(HEADERS[i])

    def data(self, index, role=Qt.DisplayRole):
        if not index.isValid():
            return
        sha, parents, author, at, subject = self.rows[index.row()]
        if role == Qt.DisplayRole:
            return ("", subject, author, timestamp(at)[5:], sha[:8])[index.column()]
        if role == Qt.AccessibleDescriptionRole:
            refs = ", ".join(name for name, _ in self.labels.get(sha, []))
            return "\n".join(
                s for s in (subject, refs, sha, author + "   " + timestamp(at)) if s
            ).replace("<", "‹")
        if role == Qt.AccessibleTextRole and index.column() == 0:
            return tr("合并提交") if len(parents) > 1 else tr("提交")


class Painter(QStyledItemDelegate):
    def paint(self, p, opt, index):
        p.save()
        rect = opt.rect
        p.setClipRect(rect)
        active = bool(opt.state & QStyle.State_Selected)
        if active:
            p.fillRect(rect, QColor("#304875" if visual.DARK else "#E9EFFF"))
        elif opt.state & QStyle.State_MouseOver:
            p.fillRect(rect, QColor("#243852" if visual.DARK else "#F3F6FB"))
        p.setRenderHint(QPainter.Antialiasing)
        model = index.model()
        row, col = index.row(), index.column()
        if col == 0:
            if active:
                p.fillRect(rect.x(), rect.y(), 3, rect.height(), QColor(tone(BLUE)))
            self.lanes(p, rect, row, model, active)
        else:
            text = rect.adjusted(8, 0, -6, 0)
            font = opt.font
            if col == 1:
                sha = model.rows[row][0]
                font.setPixelSize(12)
                font.setBold(True)
                p.setFont(font)
                for name, color in model.labels.get(sha, ()):
                    if text.width() < 105:
                        break
                    fm = p.fontMetrics()
                    name = fm.elidedText(
                        name, Qt.ElideRight, min(text.width() - 80, 180)
                    )
                    width = fm.horizontalAdvance(name) + 14
                    pill = QRectF(
                        text.x(), text.y() + (text.height() - 22) / 2, width, 22
                    )
                    fg = QColor(tone(color))
                    if visual.DARK and color == "#CC822D":
                        fg = QColor("#FFC986")
                    bg = QColor(fg)
                    bg.setAlpha(35 if visual.DARK else 25)
                    p.setPen(Qt.NoPen)
                    p.setBrush(bg)
                    p.drawRoundedRect(pill, 5, 5)
                    p.setPen(fg)
                    p.drawText(pill, Qt.AlignCenter, name)
                    text.setLeft(text.left() + width + 6)
                font.setPixelSize(13)
                font.setBold(active)
            else:
                if col == 4:
                    font.setFamily("Consolas")
                font.setPixelSize(12)
            p.setFont(font)
            p.setPen(
                QColor(
                    tone(
                        BLUE
                        if col == 4 or (active and col == 1)
                        else INK
                        if col == 1
                        else GRAY
                    )
                )
            )
            p.drawText(
                text,
                Qt.AlignLeft | Qt.AlignVCenter,
                p.fontMetrics().elidedText(
                    index.data(), Qt.ElideRight, max(0, text.width())
                ),
            )
        p.restore()

    @staticmethod
    def lanes(p, rect, row, model, active):
        lane, hue, edges = model.graph[row]
        h = rect.height()
        y = rect.y() + h / 2

        def x(i):
            return rect.x() + 19 + min(i, MAX_LANES - 1) * 23

        def color(c):
            return QColor(tone(COLORS[c % len(COLORS)]))

        def routes(items, top):
            for a, b, c in items:
                path = QPainterPath()
                path.moveTo(x(a), top)
                path.cubicTo(x(a), top + h * 0.55, x(b), top + h * 0.45, x(b), top + h)
                p.setPen(QPen(color(c), 2.2))
                p.drawPath(path)

        if row:
            routes(model.graph[row - 1][2], y - h)
        else:
            routes(
                [(j, j, c) for j, (_, c) in enumerate(model.incoming[:MAX_LANES])],
                y - h,
            )
        routes(edges, y)
        fg = color(hue)
        cx = x(lane)

        def dot(size, fill):
            p.setBrush(fill)
            p.setPen(Qt.NoPen)
            p.drawEllipse(QRectF(cx - size, y - size, size * 2, size * 2))

        if active:
            halo = QColor(fg)
            halo.setAlpha(48)
            dot(11, halo)
        bg = QColor("#192438" if visual.DARK else "#FFFFFF")
        dot(7, bg)
        dot(6 if active else 5.5, fg)
        if len(model.rows[row][1]) > 1:
            dot(3.6, bg)
            dot(1.8, fg)


class CommitTable(QTableView):
    older = Signal()

    def wheelEvent(self, event):
        bar = self.verticalScrollBar()
        if (
            bar.maximum()
            and bar.value() == bar.maximum()
            and event.angleDelta().y() < 0
        ):
            self.older.emit()
        else:
            super().wheelEvent(event)

    def __init__(self):
        super().__init__()
        self.history = History(self)
        self.setModel(self.history)
        self.setItemDelegate(Painter(self))
        self.setMouseTracking(True)
        self.setSelectionMode(QAbstractItemView.SingleSelection)
        self.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.setShowGrid(False)
        self.setFrameShape(QFrame.NoFrame)
        self.setStyleSheet("QTableView{background:transparent;border:none;outline:0}")
        self.verticalHeader().hide()
        self.verticalHeader().setDefaultSectionSize(38)
        header = self.horizontalHeader()
        header.setDefaultAlignment(Qt.AlignVCenter | Qt.AlignLeft)
        header.setMinimumSectionSize(48)
        header.setSectionResizeMode(1, QHeaderView.Stretch)
        for i, size in enumerate([103, 0, 105, 128, 84]):
            if size:
                self.setColumnWidth(i, size)

    def populate(self, rows, labels, frontier=()):
        self.history.populate(rows, labels, frontier)
        width = max(
            (
                max([index] + [b for _, b, _ in edges])
                for index, _, edges in self.history.graph
            ),
            default=0,
        )
        self.setColumnWidth(0, max(90, 42 + min(width, MAX_LANES - 1) * 23))
        self.horizontalHeader().setMinimumSectionSize(70)
        self.scrollToTop()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.setColumnHidden(3, self.width() < 625)
        self.setColumnHidden(2, self.width() < 540)
        if self.currentIndex().isValid():
            self.scrollTo(self.currentIndex())
