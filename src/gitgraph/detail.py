"""Commit details and bounded, selectable unified diff preview."""

import re

from PySide6.QtCore import QSignalBlocker, Qt
from PySide6.QtGui import QColor, QPainter, QTextCursor, QTextFormat
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QFrame,
    QHeaderView,
    QPlainTextEdit,
    QTextEdit,
    QTreeWidget,
    QTreeWidgetItem,
    QWidget,
)

import visual
from i18n import tr
from preferences import split_layout
from visual import BLUE, GRAY, INK, RED, TEAL, button, frame, label, layout, line, tone


class Gutter(QWidget):
    """Old/new line numbers outside the selectable diff text."""

    def paintEvent(self, event):
        edit = self.parentWidget()
        block = edit.firstVisibleBlock()
        painter = QPainter(self)
        painter.setPen(QColor(tone(GRAY)))
        font = painter.font()
        font.setPixelSize(11)
        painter.setFont(font)
        while block.isValid() and block.blockNumber() < len(edit.positions):
            y = round(
                edit.blockBoundingGeometry(block).translated(edit.contentOffset()).top()
            )
            if y > self.height():
                break
            height = round(edit.blockBoundingRect(block).height())
            for i, number in enumerate(edit.positions[block.blockNumber()]):
                painter.drawText(
                    i * 42, y, 38, height, Qt.AlignRight | Qt.AlignVCenter, number
                )
            block = block.next()


class DiffView(QPlainTextEdit):
    def __init__(self):
        super().__init__()
        self.positions = []
        self.gutter = Gutter(self)
        self.updateRequest.connect(lambda *_: self.gutter.update())
        self.setReadOnly(True)
        self.setLineWrapMode(QPlainTextEdit.NoWrap)
        self.setObjectName("journal")
        self.setStyleSheet(
            "QPlainTextEdit#journal{font-family:Consolas,monospace;font-size:14px;padding:3px 5px}"
        )

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.arrange()

    def arrange(self):
        on = bool(self.positions) and self.width() > 405
        self.gutter.setVisible(on)
        self.setViewportMargins(86 if on else 0, 0, 0, 0)
        rect = self.viewport().geometry()
        self.gutter.setGeometry(rect.x() - 86, rect.y(), 86, rect.height())
        self.gutter.update()

    def set_rows(self, lines):
        self.positions = []
        old = new = 0
        for row in lines:
            pair = ("", "")
            hunk = re.match(r"^@@ -(\d+)(?:,\d+)? \+(\d+)", row)
            if hunk:
                old, new = map(int, hunk.groups())
            elif (old or new) and row[:1] in ("+", "-", " "):
                pair = (
                    "" if row.startswith("+") else str(old),
                    "" if row.startswith("-") else str(new),
                )
                old += bool(pair[0])
                new += bool(pair[1])
            self.positions.append(pair)
        self.setPlainText("\n".join(lines))
        self.arrange()


class Details(QFrame):
    def __init__(self, window, request, discard, toggle_details):
        super().__init__()
        self.request = request
        self.discard = discard
        self.commit = None
        self.patch = None
        self.files = []
        self.setObjectName("card")
        body = layout(self, True, (12, 6, 12, 9), 5)
        head = frame(body, gap=6)
        label(head, tr("提交详情"), 15, INK, 650)
        self.copy = button(head, "", self.copy_hash, "link", "copy", tr("复制完整哈希"))
        self.title = label(head, "", 13, INK, 550, stretch=1)
        self.title.setProperty("verbatim", True)
        self.compare = label(head, tr("对比"), 12, GRAY)
        self.parents = QComboBox()
        self.parents.setMaximumWidth(210)
        self.parents.currentIndexChanged.connect(self.compare_to)
        head.addWidget(self.parents)
        self.fold = button(
            head, "", toggle_details, "icon", "down", tr("展开或收起提交详情")
        )
        line(body)
        panels = frame(body, stretch=1)
        left = frame(panels, vertical=True, pad=(0, 4, 0, 0), gap=4)
        counts = frame(left, pad=(4, 0, 8, 4))
        self.stat = label(counts, "", 12, GRAY, stretch=1)
        self.adds = label(counts, "", 12, TEAL, 600)
        self.deletes = label(counts, "", 12, RED, 600)
        self.tree = QTreeWidget()
        self.tree.setHeaderHidden(True)
        self.tree.setColumnCount(2)
        self.tree.header().setStretchLastSection(False)
        self.tree.header().setSectionResizeMode(0, QHeaderView.Stretch)
        self.tree.setColumnWidth(1, 36)
        self.tree.setTextElideMode(Qt.ElideMiddle)
        self.tree.setRootIsDecorated(False)
        self.tree.currentItemChanged.connect(self.preview)
        left.addWidget(self.tree, 1)
        self.diff = DiffView()
        panels.addWidget(self.diff)
        self.split = split_layout(window, "gitFiles", panels, [260, 690])
        self.clear()

    def clear(self):
        self.commit = None
        self.copy.hide()
        self.title.clear()
        self.compare.hide()
        self.parents.hide()
        self.clear_files()

    def clear_files(self):
        self.files = []
        self.tree.clear()
        self.stat.clear()
        self.adds.clear()
        self.deletes.clear()
        self.show_text()

    def show_text(self, placeholder=""):
        self.patch = None
        self.diff.setExtraSelections([])
        self.diff.set_rows([])
        self.placeholder = placeholder
        self.diff.setPlaceholderText(tr(placeholder))

    def retranslate(self):
        for i in range(self.parents.count()):
            self.parents.setItemText(
                i, tr("父提交 {0}").format(i + 1) + " · " + self.parents.itemData(i)[:8]
            )
        if self.files:
            self.stats()
        if self.patch:
            self.show_patch(self.patch)
        else:
            self.diff.setPlaceholderText(tr(self.placeholder))

    def select(self, commit):
        self.commit = commit
        sha, parents, _, _, subject = commit
        self.title.setText(subject)
        self.title.setAccessibleDescription(subject.replace("<", "‹"))
        self.copy.show()
        self.copy.setText(sha[:8])
        self.copy.setAccessibleDescription(tr("复制完整哈希") + "\n" + sha)
        with QSignalBlocker(self.parents):
            self.parents.clear()
            for i, p in enumerate(parents):
                self.parents.addItem(tr("父提交 {0}").format(i + 1) + " · " + p[:8], p)
        self.compare.setVisible(self.width() > 680 and bool(parents))
        self.parents.setVisible(bool(parents))
        self.compare_to()

    def copy_hash(self):
        if self.commit:
            QApplication.clipboard().setText(self.commit[0])

    def compare_to(self):
        self.clear_files()
        self.show_text("正在读取文件变更…")
        self.request(self.params("files"), self.populate)

    def params(self, action):
        return {
            "action": action,
            "commit": self.commit[0],
            "parent": self.parents.currentData(),
        }

    def populate(self, result):
        if "error" in result:
            self.show_text(result["error"])
            return
        self.files = result["files"]
        if not self.files:
            self.show_text("此对比没有文件变更。")
            return
        items = []
        for i, (name, status, _, _) in enumerate(self.files):
            item = QTreeWidgetItem([name.replace("\n", "↵").replace("\t", "⇥"), status])
            item.setData(0, Qt.AccessibleDescriptionRole, name.replace("<", "‹"))
            item.setData(0, Qt.UserRole, i)
            items.append(item)
        self.tree.addTopLevelItems(items)
        self.stats()
        self.tree.setCurrentItem(items[0])

    def stats(self):
        self.stat.setText(tr("{0} 个文件变更").format(len(self.files)))
        self.adds.setText("+" + str(sum(f[2] or 0 for f in self.files)))
        self.deletes.setText("−" + str(sum(f[3] or 0 for f in self.files)))

    def preview(self, item):
        if not item:
            return
        self.discard()
        name, _, added, _ = self.files[item.data(0, Qt.UserRole)]
        if added is None:
            self.show_text("二进制文件，不显示内容。")
            return
        self.show_text("正在读取差异…")
        self.request(dict(self.params("diff"), file=name), self.show_patch)

    def show_patch(self, result):
        if "error" in result:
            self.show_text(result["error"])
            return
        self.patch = result
        rows = result["patch"].splitlines()
        # The file list already gives the filename. Keep mode-only changes.
        start = next((i for i, s in enumerate(rows) if s.startswith("@@ ")), 0)
        if result["clipped"]:
            rows.append(tr("… 差异较大，仅显示部分内容。"))
        self.diff.set_rows(rows[start:])
        self.highlight()
        self.diff.moveCursor(QTextCursor.Start)

    def highlight(self):
        accents = {"+": TEAL, "-": RED, "@": BLUE}
        spans = []
        block = self.diff.document().begin()
        while block.isValid():
            kind = block.text()[:1]
            if kind in accents:
                sel = QTextEdit.ExtraSelection()
                sel.cursor = QTextCursor(block)
                color = QColor(tone(accents[kind]))
                sel.format.setForeground(color)
                color.setAlpha(32 if visual.DARK else 22)
                sel.format.setBackground(color)
                sel.format.setProperty(QTextFormat.FullWidthSelection, True)
                spans.append(sel)
            block = block.next()
        self.diff.setExtraSelections(spans)
