"""Local editor overrides and the independent remote PyCharm backend path."""

from pathlib import Path

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QFileDialog, QLineEdit

from i18n import tr
from integration import EDITOR_KEYS
from visual import BLUE, GRAY, INK, RED, TEAL, button, frame, icon, label, tone


def editor_settings(dialog, box):
    w = dialog.w
    prefs = w.preferences
    header = frame(box)
    label(header, tr("本地编辑器"), 14, INK, 600)
    header.addStretch()
    scan = button(header, tr("重新检测"), w.editors.refresh, "link", "refresh")
    label(
        box,
        tr(
            "留空时从环境变量自动检测。手动指定后优先使用该路径，清空即可恢复自动检测。"
        ),
        12,
        GRAY,
        wrap=True,
    )
    dialog.locations = {}
    statuses = {}
    timers = {}

    def apply(name):
        timers[name].stop()
        field = dialog.locations[name]
        key = EDITOR_KEYS[name]
        path = field.text().strip()
        if prefs.value(key, "") == path:
            return
        if path:
            prefs.setValue(key, path)
        else:
            prefs.remove(key)
        w.editors.refresh()

    def browse(name):
        field = dialog.locations[name]
        entry = w.editors.items.get(name)
        start = field.text().strip() or (entry.path if entry else "")
        path, _ = QFileDialog.getOpenFileName(
            dialog, tr("选择本地程序") + " · " + name, start or str(Path.home())
        )
        if path:
            field.setText(path)
            apply(name)

    def restore(name):
        dialog.locations[name].clear()
        apply(name)

    def display():
        scan.setEnabled(not w.editors.busy)
        for name, field in dialog.locations.items():
            source, status, reset = statuses[name]
            manual = bool(field.text().strip())
            reset.setVisible(manual)
            source.setText(tr("手动指定") if manual else tr("环境变量"))
            source.setStyleSheet(
                f"font-size:12px;color:{tone(BLUE)};font-weight:500;padding:2px 6px;border:1px solid {tone(BLUE)};border-radius:5px"
            )
            entry = w.editors.items.get(name)
            path = entry.path if entry else ""
            field.setAccessibleDescription(path if not manual else field.text())
            field.setPlaceholderText(path or tr("自动检测本地程序路径"))
            if w.editors.busy:
                message, color = tr("正在检测…"), GRAY
            elif manual and not path:
                message, color = tr("指定路径无效，请重新选择或恢复自动检测"), RED
            elif not entry or entry.error:
                message, color = (
                    tr(entry.error if entry else "未检测到编辑器"),
                    GRAY if not manual and not path else RED,
                )
            else:
                message, color = tr("可访问远端目录"), TEAL
            status.setText(message)
            status.setStyleSheet(f"font-size:12px;color:{tone(color)}")

    for name, key in EDITOR_KEYS.items():
        card = frame(box, "settingGroup", True, (14, 9, 14, 10), 6)
        title = frame(card)
        label(title, "").setPixmap(
            icon("terminal" if name == "VS Code" else "code", BLUE).pixmap(18, 18)
        )
        label(title, name, 15, INK, 650)
        source = label(title, "", 12, GRAY)
        title.addStretch()
        reset = button(title, tr("恢复自动检测"), lambda n=name: restore(n), "link")
        reset.setStyleSheet("min-height:20px;padding:0 5px;font-size:12px")
        row = frame(card)
        field = QLineEdit(prefs.value(key, ""))
        field.setObjectName(key)
        field.setAccessibleName(name + " · " + tr("本地程序路径"))
        field.setClearButtonEnabled(True)
        dialog.locations[name] = field
        row.addWidget(field, 1)
        button(row, tr("浏览"), lambda n=name: browse(n), "", "folder")
        status = label(card, "", 12, GRAY, wrap=True)
        statuses[name] = source, status, reset
        pending = QTimer(dialog)
        pending.setSingleShot(True)
        pending.setInterval(400)
        pending.timeout.connect(lambda n=name: apply(n))
        timers[name] = pending
        field.editingFinished.connect(lambda n=name: apply(n))
        field.textChanged.connect(
            lambda text, n=name: apply(n) if not text.strip() else timers[n].start()
        )

    def apply_all(*_):
        for name in EDITOR_KEYS:
            apply(name)

    dialog.update_paths = display
    w.editors.changed.connect(dialog.display_editors)
    dialog.finished.connect(apply_all)
    display()
    label(box, tr("PyCharm 远端 IDE 安装目录（可选）"), 13, INK, 550)
    backend = QLineEdit(prefs.value("ide/backend", ""))
    backend.setObjectName("ide/backend")
    backend.setPlaceholderText(tr("远端 Linux 路径，留空由 JetBrains Gateway 自动部署"))
    backend.textChanged.connect(
        lambda text: prefs.setValue("ide/backend", text.strip())
    )
    box.addWidget(backend)
    box.addStretch()
