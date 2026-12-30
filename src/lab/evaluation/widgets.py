"""Virtual checkpoint grid and lightweight vector plots with a common cursor."""

from __future__ import annotations

from bisect import bisect_left
from PySide6.QtCore import QAbstractTableModel, QRectF, Qt, QModelIndex, Signal
from PySide6.QtGui import QFont, QFontMetrics, QPainter, QPen
from PySide6.QtWidgets import (
    QAbstractItemView,
    QHeaderView,
    QSizePolicy,
    QTableView,
    QWidget,
    QAbstractButton,
    QGridLayout,
    QFrame,
    QStyledItemDelegate,
)
from i18n import tr
from visual import TEAL, GRAY, BLUE, INK, tone
from .model import raw
from .drawing import COLORS, chart, ramp, text, outcome


class Model(QAbstractTableModel):
    def __init__(self, parent, view, cols, step):
        super().__init__(parent)
        self.view = view
        self.cols = cols
        self.step = step

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.view.steps)

    def columnCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.cols) + 1

    def headerData(self, k, axis, role):
        if axis == Qt.Horizontal and role == Qt.TextAlignmentRole:
            return int(Qt.AlignVCenter | (Qt.AlignRight if k else Qt.AlignLeft))
        if axis == Qt.Horizontal and role == Qt.DisplayRole:
            return "Step" if not k else self.cols[k - 1].name
        return None

    def data(self, index, role):
        if not index.isValid():
            return None
        j = index.column()
        step = self.view.steps[index.row()]
        on = step == self.step
        if role in (Qt.DisplayRole, Qt.AccessibleTextRole):
            if j == 0:
                return self.view.data.checkpoint(step, ",")
            return self.view.display(self.cols[j - 1], step)
        if role == Qt.TextAlignmentRole:
            return int(Qt.AlignVCenter | (Qt.AlignRight if j else Qt.AlignLeft))
        if role == Qt.ForegroundRole:
            return ramp(TEAL if on else BLUE if not j else INK)
        if on and role == Qt.BackgroundRole:
            return ramp(TEAL, 32)
        if on and role == Qt.FontRole:
            font = self.parent().font()
            font.setBold(True)
            return font
        return None

    def select(self, step):
        old = self.step
        self.step = step
        for s in (old, step):
            i = bisect_left(self.view.steps, s)
            if i < len(self.view.steps):
                self.dataChanged.emit(self.index(i, 0), self.index(i, len(self.cols)))


class Cells(QStyledItemDelegate):
    def paint(self, painter, option, index):
        model = index.model()
        on = model.view.steps[index.row()] == model.step
        painter.save()
        rect = QRectF(option.rect)
        if on:
            painter.fillRect(rect, ramp(TEAL, 26))
            if index.column() == 0:
                painter.fillRect(
                    QRectF(rect.left(), rect.top(), 3, rect.height()), ramp(TEAL)
                )
        painter.fillRect(
            QRectF(rect.left(), rect.bottom() - 1, rect.width(), 1), ramp(GRAY, 42)
        )
        text(
            painter,
            rect.adjusted(10, 0, -10, 0),
            index.data(),
            12 if rect.height() <= 30 else 13,
            TEAL if on else INK if index.column() else BLUE,
            on,
            Qt.AlignRight if index.column() else Qt.AlignLeft,
            elide=Qt.ElideMiddle if index.column() else Qt.ElideRight,
        )
        painter.restore()


class StepTable(QTableView):
    picked = Signal(object)
    inspect = Signal(object)

    def __init__(self, view, cols, step, *, rows=8, compact=False, details=False):
        super().__init__()
        self.data_model = Model(self, view, cols, step)
        self.setModel(self.data_model)
        self.setItemDelegate(Cells(self))
        self.view = view
        self.cols = cols
        self.details = details
        self.setAccessibleName(tr("检查点读数"))
        self.verticalHeader().hide()
        self.setShowGrid(False)
        self.setFrameShape(QFrame.NoFrame)
        self.setWordWrap(False)
        self.setSelectionMode(QAbstractItemView.NoSelection)
        self.setHorizontalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.setVerticalScrollMode(QAbstractItemView.ScrollPerItem)
        self.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.setTextElideMode(Qt.ElideMiddle)
        self.setCursor(Qt.PointingHandCursor)
        h = 29 if compact else 35
        self.setStyleSheet(
            "QTableView{background:transparent;border:none;outline:0;}"
            "QTableView::item{padding:2px 9px;border-bottom:1px solid rgba(119,145,185,44);font-size:"
            + str(12 if compact else 13)
            + "px;}"
            "QTableView::item:hover{background:rgba(57,93,221,20);}"
            "QHeaderView{background:transparent;border:none;}"
            "QHeaderView::section{background:rgba(113,137,190,20);padding:0 9px;border:none;color:"
            + tone(GRAY)
            + ";font-weight:550;font-size:12px;}"
            "QScrollBar:horizontal{height:9px;background:transparent;margin:0;}"
            "QScrollBar::handle:horizontal{background:#AABDD5;border-radius:4px;min-width:30px;}"
            "QScrollBar::add-line:horizontal,QScrollBar::sub-line:horizontal{width:0;}"
            "QScrollBar::add-page:horizontal,QScrollBar::sub-page:horizontal{background:transparent;}"
        )
        header = self.horizontalHeader()
        header.setSectionsClickable(True)
        header.setSectionResizeMode(QHeaderView.Fixed)
        header.setMinimumSectionSize(32)
        header.setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        header.setFixedHeight(h - 1)
        self.verticalHeader().setMinimumSectionSize(20)
        self.verticalHeader().setDefaultSectionSize(h)
        self.visible_rows = min(rows, len(view.steps))
        self.height_hint = (self.visible_rows + 1) * h
        self.setFixedHeight(self.height_hint)
        self.setMinimumWidth(24)
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        # Size for the selected row's actual paint font. The active stripe
        # is drawn outside the text, so moving the cursor cannot hide a step.
        cell_font = QFont(self.font())
        cell_font.setPixelSize(12 if compact else 13)
        cell_font.setWeight(QFont.DemiBold)
        metrics = QFontMetrics(cell_font)
        self.widths = [max(78, metrics.horizontalAdvance(f"{view.steps[-1]:,}") + 32)]
        if view.data.labels:
            from itertools import islice

            self.widths[0] = max(
                self.widths[0],
                min(
                    206,
                    32
                    + max(
                        metrics.horizontalAdvance(view.data.checkpoint(s, ","))
                        for s in islice(view.data.labels, 30)
                    ),
                ),
            )
        for c in cols:
            longest = max(
                metrics.horizontalAdvance(view.display(c, s))
                for s in [*view.steps[:6], step, view.steps[-1]]
            )
            self.widths.append(
                min(
                    236,
                    max(
                        92,
                        metrics.horizontalAdvance(c.name) + 22,
                        longest + 26,
                        148 if c.format == "both" else 0,
                    ),
                )
            )
        self.clicked.connect(self.activate_index)
        header.sectionClicked.connect(self.header_clicked)
        self.pick(step)

    def header_clicked(self, j):
        if j > 0 and not self.details:
            self.inspect.emit(self.cols[j - 1])

    def activate_index(self, index):
        self.picked.emit(self.view.steps[index.row()])
        if index.column() and not self.details:
            self.inspect.emit(self.cols[index.column() - 1])

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key_Up, Qt.Key_Down, Qt.Key_Left, Qt.Key_Right):
            i = bisect_left(self.view.steps, self.data_model.step)
            direction = 1 if event.key() in (Qt.Key_Down, Qt.Key_Right) else -1
            self.picked.emit(
                self.view.steps[max(0, min(i + direction, len(self.view.steps) - 1))]
            )
            return
        if (
            event.key() in (Qt.Key_Return, Qt.Key_Enter)
            and self.currentIndex().isValid()
        ):
            self.activate_index(self.currentIndex())
            return
        super().keyPressEvent(event)

    def pick(self, step):
        self.data_model.select(step)
        i = bisect_left(self.view.steps, step)
        first = self.verticalScrollBar().value()
        if i < first or i >= first + self.visible_rows:
            self.verticalScrollBar().setValue(max(0, i - self.visible_rows // 2))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        width = self.viewport().width()
        if width < 1:
            return
        total = sum(self.widths)
        spare = max(0, width - total)
        extra, rem = divmod(spare, len(self.cols))
        for j, n in enumerate(self.widths):
            self.setColumnWidth(j, n + (extra + (j <= rem) if j else 0))
        h = self.height_hint + (11 if total > width else 0)
        if h != self.height():
            self.setFixedHeight(h)

    def showEvent(self, event):
        super().showEvent(event)
        self.pick(self.data_model.step)


class Trace(QAbstractButton):
    picked = Signal(object)
    inspect = Signal(object)

    def __init__(self, view, col, step, index, mini=False):
        super().__init__()
        self.view, self.col, self.mini = view, col, mini
        self.color = COLORS[index % 3]
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setMinimumWidth(10)
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.setFixedHeight(82 if mini else 172)
        self.clicked.connect(lambda: self.inspect.emit(self.col))
        self.pick(step)

    def pick(self, step):
        self.step = step
        self.setAccessibleName(
            self.col.name + " · " + self.view.display(self.col, step)
        )
        self.update()

    def mousePressEvent(self, event):
        if (
            not self.mini
            and event.position().y() >= 32
            and event.button() == Qt.LeftButton
        ):
            ss = self.view.steps
            target = ss[0] + (ss[-1] - ss[0]) * (event.position().x() - 72) / max(
                1, self.width() - 102
            )
            k = bisect_left(ss, target)
            self.picked.emit(
                min(ss[max(0, k - 1) : k + 1], key=lambda n: abs(target - n))
            )
            return
        super().mousePressEvent(event)

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        w, h = self.width(), self.height()
        on = self.underMouse() or self.hasFocus()
        p.setPen(QPen(ramp(BLUE, 100), 1) if self.hasFocus() else Qt.NoPen)
        p.setBrush(ramp(BLUE, 13 if on else 0 if self.mini else 6))
        p.drawRoundedRect(QRectF(1, 1, w - 2, h - 2), 8, 8)
        col = self.col
        value = self.view.display(col, self.step)
        if self.mini:
            title = tr(col.name) if col.base else col.name
            text(p, QRectF(7, 0, w - 14, 21), title, 13, BLUE if on else GRAY)
            large = min(29, max(18, int(w / max(7, len(value)) * 0.94)))
            measured = large * len(value) * 0.64
            plot_width = min(99, int(w * 0.32)) if w - measured >= 65 else 0
            text(
                p,
                QRectF(6, 21, w - 13 - plot_width, 37),
                value,
                large,
                self.color,
                True,
            )
            if plot_width:
                chart(
                    p,
                    QRectF(w - plot_width - 6, 24, plot_width, 27),
                    self.view,
                    col,
                    self.step,
                    self.color,
                )
            a, b = self.view.counts(col, self.step)
            sub = (
                raw(a) + " / " + raw(b)
                if col.base
                else (col.tag if col.tag != col.name else f"Step {self.step:,}")
            )
            text(p, QRectF(7, 58, w - 15, 21), sub, 12, GRAY)
        else:
            text(
                p,
                QRectF(10, 4, w * 0.58 - 12, 25),
                col.name,
                13,
                BLUE if on else INK,
                True,
            )
            text(
                p,
                QRectF(w * 0.58, 4, w * 0.42 - 10, 25),
                value,
                13,
                self.color,
                True,
                Qt.AlignRight,
            )
            chart(
                p,
                QRectF(10, 32, w - 20, h - 37),
                self.view,
                col,
                self.step,
                self.color,
                True,
            )
        p.end()


class Partition(QWidget):
    def __init__(self, view, step, path):
        super().__init__()
        self.view, self.path = view, path
        self.setMinimumWidth(265)
        self.setMaximumWidth(374)
        self.setFixedHeight(76)
        self.pick(step)

    def pick(self, step):
        self.step = step
        self.update()
        values = self.view.outcomes(step, self.path)
        self.setAccessibleName(
            tr("任务分布")
            + " · "
            + (" / ".join(raw(n) for n in values) if values else "—")
        )

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        outcome(
            p,
            QRectF(1, 4, self.width() - 2, self.height() - 7),
            self.view,
            self.step,
            self.path,
        )
        p.end()


class Grid(QWidget):
    """Reflow existing charts without rebuilding their series on resize."""

    def __init__(self, items, mini=False):
        super().__init__()
        self.items = items
        self.mini = mini
        self.n = 0
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.setMinimumWidth(20)
        self.grid = QGridLayout(self)
        self.grid.setSpacing(8)
        self.grid.setContentsMargins(0, 0, 0, 0)
        self.flow()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.flow()

    def flow(self):
        n = min(
            len(self.items), max(1, min(3, self.width() // (160 if self.mini else 345)))
        )
        if n == 3 and len(self.items) == 4:
            n = 2
        if n == self.n:
            return
        self.n = n
        while self.grid.count():
            self.grid.takeAt(0)
        for j in range(3):
            self.grid.setColumnStretch(j, 1 if j < n else 0)
        for i, widget in enumerate(self.items):
            self.grid.addWidget(widget, i // n, i % n)
        self.setFixedHeight(
            (len(self.items) + n - 1) // n * (self.items[0].height() + 8) - 8
        )
