"""Desktop menus, persistent layout and close-button preference."""

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QMessageBox,
    QSplitter,
    QWidget,
)

import sys
from desktop import autorun
from titlebar import TitleBar
from visual import GRAY, INK, button, frame, label, layout, line

VERSION = "1.1.1"
MODES = {
    "ask": "每次询问",
    "tray": "最小化到系统托盘",
    "minimize": "最小化到任务栏",
    "exit": "直接退出",
}


def split_layout(w, key, box, sizes, vertical=False):
    """Turn adjacent panels into a splitter without changing their internal layouts."""
    panes = [box.takeAt(0).widget() for _ in sizes]
    split = QSplitter(Qt.Vertical if vertical else Qt.Horizontal)
    split.setObjectName(key)
    split.setChildrenCollapsible(False)
    split.setHandleWidth(8)
    for pane in panes:
        split.addWidget(pane)
    box.addWidget(split, 1)
    split.setSizes(sizes)
    if key == "workspace":
        split.setStretchFactor(0, 0)
        split.setStretchFactor(1, 1)
    stored = w.preferences.value("split/" + key)
    if stored:
        split.restoreState(stored)
    split.splitterMoved.connect(
        lambda *_: w.preferences.setValue("split/" + key, split.saveState())
    )
    return split


def choose_close(w):
    action = w.preferences.value("close", "ask")
    if action in ("tray", "minimize", "exit"):
        return action
    dlg = QMessageBox(w)
    dlg.setWindowTitle("关闭 RemoteAnything")
    dlg.setText("关闭窗口后如何处理？")
    dlg.setInformativeText("最小化会保留连接和监视任务。退出会断开所有 SSH 会话。")
    remember = QCheckBox("记住我的选择")
    dlg.setCheckBox(remember)
    tray = dlg.addButton("最小化到托盘", QMessageBox.AcceptRole)
    tray.setEnabled(bool(w.tray))
    minimize = dlg.addButton("最小化", QMessageBox.AcceptRole)
    quit_btn = dlg.addButton("直接退出", QMessageBox.DestructiveRole)
    cancel = dlg.addButton("取消", QMessageBox.RejectRole)
    dlg.setDefaultButton(tray if w.tray else minimize)
    dlg.setEscapeButton(cancel)
    dlg.exec()
    result = (
        "tray"
        if dlg.clickedButton() is tray
        else "minimize"
        if dlg.clickedButton() is minimize
        else "exit"
        if dlg.clickedButton() is quit_btn
        else None
    )
    if result and remember.isChecked():
        w.preferences.setValue("close", result)
        w.preferences.sync()
    dlg.deleteLater()
    return result


def settings(w):
    dialog = QDialog(w)
    dialog.setWindowTitle("设置 · RemoteAnything")
    dialog.setMinimumWidth(460)
    box = layout(dialog, True, 22, 16)
    label(box, "设置", 21, INK, 700)
    row = frame(box)
    label(row, "关闭主窗口时", 14, INK, 600, 1)
    mode = QComboBox()
    for k, text in MODES.items():
        mode.addItem(text, k)
    mode.setCurrentIndex(max(0, mode.findData(w.preferences.value("close", "ask"))))
    mode.currentIndexChanged.connect(
        lambda *_: w.preferences.setValue("close", mode.currentData())
    )
    row.addWidget(mode)
    vault = QCheckBox("允许密码库保存并自动使用 SSH 密码、私钥和口令")
    vault.setChecked(w.vault_enabled)
    vault.toggled.connect(w.set_vault_enabled)
    box.addWidget(vault)
    label(box, "关闭后保留已有凭据。可在存档管理中单独忘记。", 12, GRAY)
    startup = QCheckBox("开机自动启动并最小化到系统托盘")
    startup.setEnabled(bool(getattr(sys, "frozen", False)))
    if startup.isEnabled():
        try:
            startup.setChecked(autorun())
        except OSError:
            startup.setEnabled(False)

    def update_startup(enabled):
        try:
            autorun(enabled)
        except OSError as exc:
            startup.setChecked(not enabled)
            QMessageBox.warning(dialog, "无法更改开机启动", str(exc))

    startup.clicked.connect(update_startup)
    box.addWidget(startup)
    if not w.tray:
        label(box, "系统托盘不可用，将最小化到任务栏。", 12, GRAY)
    line(box)

    def open_page(callback):
        dialog.accept()
        callback()

    for title, description, callback in [
        ("日志管理", "按服务器查看、清空日志及设置容量", w.show_logs),
        ("存档管理", "管理 SSH 连接和监控快照", lambda: w.view(5)),
        ("恢复布局", "将可拖动的分隔线恢复到初始位置", lambda: reset_layout(w)),
    ]:
        row = frame(box)
        label(row, description, 13, GRAY, 400, 1)
        button(row, title, lambda cb=callback: open_page(cb))
    line(box)
    row = frame(box)
    row.addStretch()
    button(row, "完成", dialog.accept, "primary")
    dialog.exec()
    dialog.deleteLater()


def reset_layout(w):
    w.preferences.remove("split")
    w.workspace_split.setSizes([236, 980])
    w.entry_split.setSizes([565, 635])
    w.manager_split.setSizes([385, 252])
    w.render()


def setup_menus(w):
    bar = TitleBar(w)
    w.setMenuBar(bar)
    brand = QWidget(bar)
    brand.setAttribute(Qt.WA_TransparentForMouseEvents)
    brand.setObjectName("applicationBrand")
    strip = layout(brand, pad=(14, 0, 14, 0), gap=7)
    w.brand_icon = logo = label(strip, "")
    logo.setPixmap(w.windowIcon().pixmap(22, 22))
    label(strip, "RemoteAnything", 14, INK, 700)
    brand.setMinimumHeight(28)
    bar.setCornerWidget(brand, Qt.TopLeftCorner)
    options = bar.addMenu("设置")
    options.addAction("偏好设置", lambda: settings(w))
    options.addAction("日志管理", lambda: w.show_logs())
    options.addAction("存档管理", lambda: w.view(5))
    options.addSeparator()
    options.addAction("退出 RemoteAnything", w.exit_app)
    view = bar.addMenu("视图")
    view.addAction("服务器管理", w.manage)
    view.addAction("新建连接", w.new_connection)
    view.addAction("全部监视", lambda: w.activate("fleet"))
    view.addSeparator()
    from dashboard import PAGES, set_theme

    for i, (title, _) in PAGES.items():
        view.addAction(title, lambda checked=False, i=i: w.view(i))
    view.addSeparator()
    themes = view.addMenu("主题")
    for mode in ["云白", "深夜", "薄荷"]:
        themes.addAction(mode, lambda checked=False, mode=mode: set_theme(w, mode))
    view.addAction("恢复默认布局", lambda: reset_layout(w))
    help_menu = bar.addMenu("帮助")
    help_menu.addAction(
        "使用说明",
        lambda: QMessageBox.information(
            w,
            "使用说明",
            "点击左上角的服务器图标，勾选 IP、用户或端口后点击「连接所选」。每个端口使用独立标签页。点击加号可填写新的 SSH 连接信息。连接后进入 TensorBoard，添加远端日志目录并选择 Conda 环境。\n\n拖动面板之间的分隔线调整大小。点击左下角设置可查看日志、存档和更改关闭方式。",
        ),
    )
    help_menu.addAction(
        "关于 RemoteAnything",
        lambda: QMessageBox.about(
            w,
            "关于 RemoteAnything",
            "RemoteAnything " + VERSION + "\nSSH 远程工作区 · TensorBoard 与资源监视",
        ),
    )
