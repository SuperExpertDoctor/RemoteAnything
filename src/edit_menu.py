"""Consistent editing shortcuts for Qt text widgets including editable pickers."""

from PySide6.QtCore import QObject, QEvent, Qt, QPoint
from PySide6.QtGui import QKeySequence
from PySide6.QtWidgets import QApplication, QMenu, QLineEdit, QTextEdit, QPlainTextEdit
from i18n import tr


class EditMenu(QObject):
    def watch(self, old, current):
        # Only intercept menus on text fields. Filtering every event in Qt
        # also routed every geometry change and chart paint through Python.
        if not isinstance(current, (QLineEdit, QPlainTextEdit, QTextEdit)):
            return
        if not self.parent().isAncestorOf(current):
            return
        current.installEventFilter(self)
        if isinstance(current, (QPlainTextEdit, QTextEdit)):
            current.viewport().installEventFilter(self)

    def eventFilter(self, target, event):
        if event.type() != QEvent.ContextMenu:
            return False
        if (
            isinstance(target.parent(), (QPlainTextEdit, QTextEdit))
            and target is target.parent().viewport()
        ):
            target = target.parent()
        if not isinstance(target, (QLineEdit, QPlainTextEdit, QTextEdit)):
            return False
        if (
            not self.parent().isAncestorOf(target)
            and target.window() is not self.parent()
        ):
            return False
        plain = isinstance(target, QLineEdit)
        selected = (
            target.hasSelectedText() if plain else target.textCursor().hasSelection()
        )
        protected = target.property("sensitive") or (
            plain and target.echoMode() != QLineEdit.Normal
        )
        editable = not target.isReadOnly()
        populated = bool(target.text()) if plain else not target.document().isEmpty()
        history = target if plain else target.document()
        menu = QMenu(target)
        menu.setAttribute(Qt.WA_DeleteOnClose)

        def add(text, sequence, slot, allowed):
            item = menu.addAction(
                tr(text)
                + "\t"
                + QKeySequence(sequence).toString(QKeySequence.NativeText)
            )
            item.setEnabled(bool(allowed))
            item.triggered.connect(slot)

        if editable:
            add("撤销", QKeySequence.Undo, target.undo, history.isUndoAvailable())
            add("重做", QKeySequence.Redo, target.redo, history.isRedoAvailable())
            menu.addSeparator()
            add("剪切", QKeySequence.Cut, target.cut, selected and not protected)
        add("复制", QKeySequence.Copy, target.copy, selected and not protected)
        if editable:
            mime = QApplication.clipboard().mimeData()
            add("粘贴", QKeySequence.Paste, target.paste, mime and mime.hasText())
            add(
                "删除",
                QKeySequence.Delete,
                target.del_
                if plain
                else lambda: target.textCursor().removeSelectedText(),
                selected,
            )
        menu.addSeparator()
        add("全选", QKeySequence.SelectAll, target.selectAll, populated)
        menu.popup(
            event.globalPos()
            if event.globalPos() != QPoint(-1, -1)
            else target.mapToGlobal(target.rect().center())
        )
        return True
