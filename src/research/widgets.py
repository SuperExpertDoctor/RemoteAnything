"""Layout primitives for the six views in a server's research workspace."""

from PySide6.QtCore import Qt
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import (
    QAbstractItemView,
    QFrame,
    QHeaderView,
    QLabel,
    QScrollArea,
    QSizePolicy,
    QStackedWidget,
    QTreeWidget,
    QWidget,
)

from i18n import language, tr
from visual import BLUE, GRAY, INK, button, frame, icon, label, layout


def card(box, *, stretch=0, gap=10):
    return frame(box, "card", True, (16, 14, 16, 14), gap, stretch)


def heading(box, text, glyph):
    row = frame(box, gap=7)
    label(row, "").setPixmap(icon(glyph, BLUE).pixmap(18, 18))
    label(row, text, 15, INK, 650)
    return row


def marker(box, text):
    tag = label(box, text, 12, BLUE, 600)
    tag.setStyleSheet(
        "background:rgba(91,123,231,.13);border-radius:6px;padding:3px 8px;"
        "font-size:12px;font-weight:600;"
    )
    tag.setFixedHeight(24)
    tag.setObjectName("researchMarker")
    tag.setAlignment(Qt.AlignCenter)
    return tag


class Hint(QLabel):
    """Leave no empty row when there is no result, error or progress to report."""

    def __init__(self, box, stretch=0):
        super().__init__()
        self.setObjectName("researchHint")
        self.setTextFormat(Qt.PlainText)
        self.setWordWrap(True)
        self.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        box.addWidget(self, stretch)
        self.hide()

    def setText(self, text):
        super().setText(text)
        self.setVisible(bool(text))

    def clear(self):
        self.setText("")


class Empty(QWidget):
    def __init__(self, glyph, title, hint=""):
        super().__init__()
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        body = layout(self, True, (5, 6, 5, 6), 6)
        body.addStretch()
        disk = label(body, "")
        disk.setObjectName("researchSymbol")
        disk.setFixedSize(44, 44)
        disk.setPixmap(icon(glyph, BLUE, 23).pixmap(23, 23))
        disk.setAlignment(Qt.AlignCenter)
        body.setAlignment(disk, Qt.AlignHCenter)
        self.title = label(body, title, 14, INK, 600, wrap=True)
        self.title.setAlignment(Qt.AlignCenter)
        self.hint = label(body, hint, 12, GRAY, wrap=True)
        self.hint.setAlignment(Qt.AlignCenter)
        self.hint.setVisible(bool(hint))
        body.addStretch()

    def check_rows(self):
        self.setVisible(self.model.rowCount() == 0)


def placeholder(view, glyph, title, hint):
    empty = Empty(glyph, title, hint)
    layout(view.viewport(), True).addWidget(empty)
    model = empty.model = view.model()
    model.rowsInserted.connect(empty.check_rows)
    model.rowsRemoved.connect(empty.check_rows)
    model.modelReset.connect(empty.check_rows)
    empty.check_rows()
    return empty


def table(box, headers, glyph, title, hint=""):
    tree = QTreeWidget()
    tree.setObjectName("researchTable")
    tree.setUniformRowHeights(True)
    tree.setRootIsDecorated(False)
    tree.setHeaderLabels(headers)
    tree.header().setStretchLastSection(False)
    tree.header().setSectionResizeMode(0, QHeaderView.Stretch)
    tree.header().setMinimumSectionSize(65)
    tree.setHorizontalScrollMode(QAbstractItemView.ScrollPerPixel)
    tree.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
    tree.setAlternatingRowColors(True)
    tree.setMinimumHeight(180)
    tree.empty = placeholder(tree, glyph, title, hint)
    box.addWidget(tree, 1)
    return tree


class Sections(QStackedWidget):
    """The three pairs cover experiment setup, execution, and outputs."""

    def __init__(self, box):
        super().__init__()
        self.scope = None
        self.separators = []
        self.nav = frame(box, "card", pad=5, gap=4)
        self.buttons = []
        self.titles = []
        box.addWidget(self, 1)
        self.currentChanged.connect(self.mark)

    def page(self, title, glyph):
        i = len(self.buttons)
        if i in (2, 4):
            separator = QFrame()
            self.separators.append(separator)
            separator.setObjectName("line")
            separator.setFixedSize(1, 21)
            self.nav.addWidget(separator, 0, Qt.AlignVCenter)
        btn = button(
            self.nav, title, lambda: self.setCurrentIndex(i), "researchTab", glyph
        )
        btn.setCheckable(True)
        btn.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        btn.setAutoExclusive(True)
        self.nav.setStretchFactor(btn, 1)
        self.buttons.append((btn, glyph))
        self.titles.append(title)
        page = QScrollArea()
        page.setFrameShape(QFrame.NoFrame)
        page.setWidgetResizable(True)
        contents = QWidget()
        body = layout(contents, True, gap=12)
        page.setWidget(contents)
        contents.setAutoFillBackground(False)
        self.addWidget(page)
        return body

    def show_group(self, scope):
        if self.scope == scope:
            return
        self.scope = scope
        indices = (0, 2, 3) if scope == "tasks" else (1, 4, 5)
        for separator in self.separators:
            separator.hide()
        for i, (btn, _) in enumerate(self.buttons):
            btn.setVisible(i in indices)
        if self.currentIndex() not in indices:
            self.setCurrentIndex(indices[0])
        self.fit()

    def mark(self, current):
        for i, (btn, _) in enumerate(self.buttons):
            btn.setChecked(i == current)
        self.fit()

    def fit(self):
        if not self.buttons:
            return
        available = (self.width() - 40) // (3 if self.scope else 6)
        fm = self.buttons[0][0].fontMetrics()
        names = [tr(title) for title in self.titles]
        if language() == "en" and len(names) > 1:
            names[1] = "Conda"
        short = ["Runs", "Conda", "Queue", "Ranks", "Models", "Data"]
        labels = names
        if language() == "en" and max(map(fm.horizontalAdvance, names)) + 8 > available:
            labels = short
        widest = max(map(fm.horizontalAdvance, labels))
        icons_only = widest + 6 > available
        for i, (btn, glyph) in enumerate(self.buttons):
            btn.setAccessibleName(names[i])
            btn.setText("" if icons_only else labels[i])
            color = BLUE if btn.isChecked() else GRAY
            btn.setIcon(
                icon(glyph, color)
                if icons_only or available >= widest + 30
                else QIcon()
            )

    def set_busy(self, busy):
        self.nav.parentWidget().setEnabled(not busy)
        self.setEnabled(not busy)
