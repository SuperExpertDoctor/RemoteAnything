"""Content-sized dialogs with keyboard access and a scrollable, plain-text body."""

import math
from PySide6.QtCore import Qt
from PySide6.QtGui import (
    QColor,
    QFont,
    QTextCharFormat,
    QTextLength,
    QTextOption,
    QTextTableFormat,
)
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QLineEdit,
    QPlainTextEdit,
    QTextEdit,
)

from i18n import tr
from visual import BLUE, GRAY, INK, button, frame, label, layout, tone


class Details(QDialog):
    def __init__(self, parent, title, text, confirm=None, fields=None):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setSizeGripEnabled(True)
        box = layout(self, True, 18, 12)
        label(box, title, 18, INK, 650)
        self.contents = body = QTextEdit() if fields else QPlainTextEdit()
        body.setReadOnly(True)
        body.setAccessibleName(title)
        body.setWordWrapMode(QTextOption.WrapAtWordBoundaryOrAnywhere)
        body.setTabChangesFocus(True)
        if fields:
            body.setAcceptRichText(False)
            body.setObjectName("detailFields")
            body.document().setUndoRedoEnabled(False)
            body.ensurePolished()
            # Keep wrapped paths in the value column. Never render data from the
            # server as markup or attempt to resolve hyperlinks/inline resources.
            text = "\n\n".join(f"{name}\t{value}" for name, value in fields)
            width = max(body.fontMetrics().horizontalAdvance(a) for a, _ in fields)
            fmt = QTextTableFormat()
            fmt.setWidth(QTextLength(QTextLength.PercentageLength, 100))
            fmt.setBorder(0)
            fmt.setCellSpacing(0)
            fmt.setCellPadding(7)
            fmt.setColumnWidthConstraints(
                [
                    QTextLength(QTextLength.FixedLength, min(width + 40, 190)),
                    QTextLength(QTextLength.VariableLength, 1),
                ]
            )
            cursor = body.textCursor()
            table = cursor.insertTable(len(fields), 2, fmt)
            key = QTextCharFormat()
            key.setForeground(QColor(tone(GRAY)))
            val = QTextCharFormat()
            val.setForeground(QColor(tone(INK)))
            val.setFontWeight(QFont.Weight.Medium)
            for index, (name, value) in enumerate(fields):
                table.cellAt(index, 0).firstCursorPosition().insertText(name, key)
                table.cellAt(index, 1).firstCursorPosition().insertText(value, val)
        else:
            body.setPlainText(text)
        box.addWidget(body, 1)
        actions = frame(box)
        if not confirm:
            button(
                actions,
                tr("复制"),
                lambda: QApplication.clipboard().setText(text),
                "link",
                "copy",
            )
        actions.addStretch()
        if confirm:
            b = button(actions, tr("取消"), self.reject)
            b.setDefault(True)
            b.setFocus()
        button(
            actions,
            confirm or tr("关闭"),
            self.accept,
            "stop" if confirm else "primary",
        )
        self.ensurePolished()
        screen = self.screen().availableGeometry()
        metrics = body.fontMetrics()
        lines = text.splitlines()
        lengths = [
            metrics.horizontalAdvance(s[:2048].replace("\t", " " * 14))
            for s in lines[:100]
        ]
        width = min(
            int(screen.width() * 0.82), max(440, min(880, max(lengths or [0]) + 110))
        )
        count = sum(max(1, math.ceil(n / max(100, width - 102))) for n in lengths)
        height = max(238, 148 + (count + 1) * metrics.lineSpacing())
        if fields:
            body.document().setTextWidth(max(120, width - 64))
            height = max(214, math.ceil(body.document().size().height()) + 152)
        self.resize(width, min(int(screen.height() * 0.82), height))


def details(parent, title, text="", *, fields=None):
    dlg = Details(parent, title, text, fields=fields)
    dlg.setAttribute(Qt.WA_DeleteOnClose)
    dlg.open()
    return dlg


def confirm_action(parent, title, text, action=None):
    dlg = Details(parent, title, text, confirm=action or tr("确认"))
    ok = bool(dlg.exec())
    dlg.deleteLater()
    return ok


def authorize(parent, node, operation):
    dlg = QDialog(parent)
    dlg.setWindowTitle(tr("远端权限确认"))
    box = layout(dlg, True, 20, 10)
    label(box, tr("需要 sudo 权限"), 17, INK, 650)
    label(box, node.server.display, 13, BLUE, 550, wrap=True)
    note = QPlainTextEdit(operation)
    note.setReadOnly(True)
    note.setTabChangesFocus(True)
    note.setWordWrapMode(QTextOption.WrapAtWordBoundaryOrAnywhere)
    note.setMinimumHeight(70)
    box.addWidget(note, 1)
    label(
        box, tr("仅限此次操作。免密 sudo 可留空，取消后不会执行。"), 12, GRAY, wrap=True
    )
    field = QLineEdit()
    field.setEchoMode(QLineEdit.Password)
    field.setMaxLength(1024)
    field.setPlaceholderText(tr("当前远端用户的 sudo 密码"))
    field.setInputMethodHints(
        Qt.ImhHiddenText | Qt.ImhNoPredictiveText | Qt.ImhSensitiveData
    )
    box.addWidget(field)
    actions = frame(box)
    actions.addStretch()
    button(actions, tr("取消"), dlg.reject)
    button(actions, tr("授权并继续"), dlg.accept, "primary").setDefault(True)
    field.setFocus()
    screen = dlg.screen().availableGeometry()
    dlg.resize(
        min(560, int(screen.width() * 0.88)),
        min(int(screen.height() * 0.86), 520, 320 + operation.count("\n") * 18),
    )
    generation = node.generation
    answer = (
        bytearray(field.text(), "utf8")
        if dlg.exec() and node.active and node.generation == generation
        else None
    )
    field.clear()
    dlg.deleteLater()
    return answer
