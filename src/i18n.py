"""UI localization. Internal state, user text and SSH payloads stay unchanged."""

import os
import sys
from pathlib import Path

from PySide6.QtCore import QSignalBlocker
from PySide6.QtGui import QAction, QFontDatabase
from PySide6.QtWidgets import (
    QAbstractButton,
    QComboBox,
    QLabel,
    QLineEdit,
    QMenu,
    QSpinBox,
    QTableWidget,
    QTreeWidget,
)

from english import MESSAGES

_language = "zh"


def language():
    return _language


def select_language(code):
    global _language
    _language = "en" if code == "en" else "zh"


def tr(text):
    if _language == "zh" or not text:
        return text
    if text in MESSAGES:
        return MESSAGES[text]
    key = text.strip()
    return text.replace(key, MESSAGES[key]) if key in MESSAGES else text


def init_fonts():
    """Qt's Windows offscreen backend may omit even the installed system fonts."""
    if sys.platform == "win32":
        root = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts"
        families = set(QFontDatabase.families())
        for family, name in [
            ("Microsoft YaHei UI", "msyh.ttc"),
            ("Segoe UI", "segoeui.ttf"),
        ]:
            if family not in families and (root / name).is_file():
                QFontDatabase.addApplicationFont(str(root / name))


def change_language(window, code):
    if code == language():
        return
    window.preferences.setValue("language", code)
    window.preferences.sync()
    select_language(code)
    reverse = {v: k for k, v in MESSAGES.items()} if code == "zh" else {}

    def relabel(text):
        key = text.strip()
        return text.replace(key, reverse[key]) if key in reverse else tr(text)

    # Only update static captions on persistent controls. Do not touch input
    # values, table rows, the terminal, server names or path fields.
    for action in window.findChildren(QAction):
        action.setText(relabel(action.text()))
    for menu in window.findChildren(QMenu):
        menu.setTitle(relabel(menu.title()))
    for widget in window.findChildren(QAbstractButton):
        if (
            not widget.property("verbatim")
            and widget.objectName() != "rename"
            and not hasattr(widget, "nodes")
        ):
            widget.setText(relabel(widget.text()))
        widget.setAccessibleDescription(relabel(widget.accessibleDescription()))
    for root in (
        window.gateway,
        window.manager,
        window.radar_view,
        *[tool for n in window.nodes for tool in n.tools.values()],
    ):
        if root is None:
            continue
        for label in root.findChildren(QLabel):
            if (
                not label.property("verbatim")
                and label.text()
                and label.text().strip() in (reverse or MESSAGES)
            ):
                label.setText(relabel(label.text()))
        for field in root.findChildren(QLineEdit):
            field.setPlaceholderText(relabel(field.placeholderText()))
            if field.property("prompt"):
                field.setProperty("prompt", relabel(field.property("prompt")))
        for combo in root.findChildren(QComboBox):
            if combo.isEditable() or combo.property("verbatim"):
                continue
            with QSignalBlocker(combo):
                for i in range(combo.count()):
                    combo.setItemText(i, relabel(combo.itemText(i)))
        if hasattr(root, "retranslate"):
            root.retranslate()
        for spin in root.findChildren(QSpinBox):
            spin.setSuffix(relabel(spin.suffix()))
        for tree in root.findChildren(QTreeWidget):
            for i in range(tree.columnCount()):
                header = tree.headerItem()
                header.setText(i, relabel(header.text(i)))
        for table in root.findChildren(QTableWidget):
            for i in range(table.columnCount()):
                header = table.horizontalHeaderItem(i)
                if header:
                    header.setText(relabel(header.text()))
    window.setWindowTitle(tr("RemoteAnything  ·  SSH 工作区"))
    window.form.refresh_hint()
    selected = list(window.manager.picked)
    for panel in (window.manager, window.gateway):
        panel.signature = None
        panel.sync()
    window.manager.choose([n for n in selected if n in window.nodes], True)
    if window.radar_view:
        window.radar_view.update_data()
    for node in window.nodes:
        for job in node.jobs:
            if job.worker and job.instructions:
                from board_view import guide

                job.instructions = guide(job.worker.cfg)
    window.notice.hide()
    window.notice.refresh()
    window.render()
