"""Desktop menus, persistent layout and close-button preference."""

from i18n import tr, language, change_language

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QSpinBox, QLineEdit, QListWidget, QStackedWidget, QFrame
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

VERSION = "1.3.0"
MODES = {
    "ask": "每次询问",
    "tray": "最小化到系统托盘",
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
    if action in ("tray", "exit"):
        return action
    dlg = QDialog(w)
    dlg.setWindowTitle(tr("关闭 RemoteAnything"))
    dlg.setMinimumWidth(425)
    box = layout(dlg, True, 22, 14)
    label(box, tr("关闭窗口后如何处理？"), 18, INK, 650)
    label(
        box,
        tr("最小化到系统托盘会保留 SSH 连接和监视任务。直接退出会断开所有连接。"),
        13,
        GRAY,
        wrap=True,
    )
    if not w.tray:
        label(box, tr("系统托盘不可用，将最小化到任务栏。"), 12, GRAY)
    remember = QCheckBox(tr("记住我的选择"))
    box.addWidget(remember)
    row = frame(box, gap=10)
    row.addStretch()
    tray = button(row, tr("最小化到系统托盘"), lambda: dlg.done(1), "primary")
    button(row, tr("直接退出"), lambda: dlg.done(2), "stop", "power")
    tray.setDefault(True)
    # Esc and the dialog's close button dismiss it without changing preferences.
    result = {1: "tray", 2: "exit"}.get(dlg.exec())
    if result and remember.isChecked():
        w.preferences.setValue("close", result)
        w.preferences.sync()
    dlg.deleteLater()
    return result


class Preferences(QDialog):
    """Small separate pages keep controls usable on lower-resolution displays."""

    def __init__(self, w):
        super().__init__(w)
        from connection import number

        self.w = w
        prefs = w.preferences
        self.setWindowTitle(tr("设置 · RemoteAnything"))
        self.resize(750, 510)
        root = layout(self, True, 16, 12)
        row = frame(root, gap=14, stretch=1)
        self.list = QListWidget()
        self.list.setFixedWidth(178)
        self.list.setObjectName("settingsList")
        row.addWidget(self.list)
        pages = QStackedWidget()
        row.addWidget(pages, 1)
        self.list.currentRowChanged.connect(pages.setCurrentIndex)

        def page(name):
            self.list.addItem(tr(name))
            pane = QFrame()
            pane.setObjectName("card")
            pages.addWidget(pane)
            box = layout(pane, True, 20, 12)
            label(box, tr(name), 18, INK, 700)
            line(box)
            return box

        def setting(box, name, widget):
            row = frame(box)
            label(row, tr(name), 13, INK, 500, 1)
            widget.setMinimumWidth(150)
            row.addWidget(widget)
            return widget

        def checkbox(box, key, name, default):
            cb = QCheckBox(tr(name))
            cb.setObjectName(key)
            cb.setChecked(prefs.value(key, default, type=bool))
            box.addWidget(cb)
            cb.toggled.connect(lambda value: self.update_value(key, value))
            return cb

        def spin(box, key, name, initial, maximum, unit):
            control = QSpinBox()
            control.setObjectName(key)
            control.setRange(1, maximum)
            control.setValue(number(prefs, key, initial, maximum))
            control.setSuffix(" " + tr(unit))
            control.valueChanged.connect(lambda v: self.update_value(key, v))
            return setting(box, name, control)

        box = page("常规设置")
        mode = setting(box, "关闭主窗口时", QComboBox())
        for k, text in MODES.items():
            mode.addItem(tr(text), k)
        mode.setCurrentIndex(max(0, mode.findData(prefs.value("close", "ask"))))
        mode.currentIndexChanged.connect(
            lambda *_: prefs.setValue("close", mode.currentData())
        )
        startup = QCheckBox(tr("开机自动启动并最小化到系统托盘"))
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
                QMessageBox.warning(self, tr("无法更改开机启动"), str(exc))

        startup.clicked.connect(update_startup)
        box.addWidget(startup)
        if not w.tray:
            label(box, tr("系统托盘不可用，将最小化到任务栏。"), 12, GRAY)
        line(box)
        label(
            box,
            tr(
                "窗口打开时，点击设置旁的铃铛查看通知。最小化到托盘后，提醒通过系统通知发送。"
            ),
            12,
            GRAY,
            wrap=True,
        )
        box.addStretch()

        box = page("外观与语言")
        self.selector = selector = setting(box, "界面语言 / Language", QComboBox())
        selector.setObjectName("languageSelector")
        selector.addItem("简体中文", "zh")
        selector.addItem("English", "en")
        selector.setCurrentIndex(selector.findData(language()))
        from dashboard import set_theme

        themes = setting(box, "主题", QComboBox())
        for name in ["云白", "深夜", "薄荷"]:
            themes.addItem(tr(name), name)
        themes.setCurrentIndex(max(0, themes.findData(w.theme)))
        themes.activated.connect(lambda *_: set_theme(w, themes.currentData()))
        button(box, tr("恢复默认布局"), lambda: reset_layout(w))
        box.addStretch()

        box = page("SSH 连接管理")
        on = checkbox(box, "ssh/alerts", "SSH 中断告警", True)
        delay = spin(box, "ssh/seconds", "中断告警时长", 30, 3600, "秒")
        delay.setEnabled(on.isChecked())
        on.toggled.connect(delay.setEnabled)
        checkbox(box, "ssh/recovery", "SSH 恢复连接后通知", True)
        spin(box, "ssh/attempts", "最大自动重连次数", 5, 100, "次")
        label(
            box,
            tr(
                "各服务器独立计时。每次意外断线只发一次超时提醒，主动断开不提醒。达到次数上限时单独报告最终失败。"
            ),
            12,
            GRAY,
            wrap=True,
        )
        box.addStretch()

        box = page("密码库")
        vault = QCheckBox(tr("允许密码库保存并自动使用 SSH 密码、私钥和口令"))
        vault.setChecked(w.vault_enabled)
        vault.toggled.connect(w.set_vault_enabled)
        box.addWidget(vault)
        label(
            box, tr("关闭后保留已有凭据。可在存档管理中单独忘记。"), 12, GRAY, wrap=True
        )
        box.addStretch()
        box = page("远程开发")
        self.locations = {}
        for item in ["VS Code", "PyCharm"]:
            label(box, item, 14, INK, 650)
            self.locations[item] = label(box, "", 12, GRAY, wrap=True)
        w.editors.changed.connect(self.display_editors)
        self.display_editors()
        backend = QLineEdit(prefs.value("ide/backend", ""))
        backend.setPlaceholderText(tr("PyCharm 远端 IDE 安装目录（可选）"))
        backend.editingFinished.connect(
            lambda: prefs.setValue("ide/backend", backend.text().strip())
        )
        box.addWidget(backend)
        button(box, tr("重新检测"), w.editors.refresh, "", "refresh")
        box.addStretch()

        box = page("文件与缓存")
        spin(box, "cache/max", "文件缓存最大容量", 512, 102400, "MiB")
        spin(box, "cache/direct", "单文件直接打开上限", 50, 102400, "MiB")
        spin(box, "cache/hours", "缓存保留时间", 24, 8760, "小时")
        checkbox(box, "cache/exit", "退出时清理未使用的缓存", True)
        self.usage = label(box, "", 12, GRAY, wrap=True)
        row = frame(box)
        button(row, tr("打开缓存目录"), self.open_cache)
        button(row, tr("清理缓存"), lambda: self.trim(True))
        self.list.currentRowChanged.connect(
            lambda i: self.trim(False) if i == 5 else None
        )
        box.addStretch()
        from cleanup import add_cleanup

        for title, description, callback in [
            ("日志管理", "按服务器查看、清空日志及设置容量", w.show_logs),
            ("存档管理", "管理 SSH 连接和监控快照", lambda: w.view(5)),
        ]:
            box = page(title)
            label(box, tr(description), 14, GRAY, wrap=True)
            button(box, tr(title), lambda cb=callback: self.open_page(cb))
            add_cleanup(self, box, archives=title == "存档管理")
            box.addStretch()
        box = page("关于 RemoteAnything")
        label(box, "RemoteAnything  " + VERSION, 18, INK, 650)
        label(box, tr("\nSSH 远程工作区 · TensorBoard 与资源监视"), 13, GRAY, wrap=True)
        button(box, tr("在线文档"), manual, "", "open")
        button(
            box,
            "GitHub",
            lambda: QDesktopServices.openUrl(
                QUrl("https://github.com/SuperExpertDoctor/RemoteAnything")
            ),
            "",
            "open",
        )
        box.addStretch()
        self.list.setCurrentRow(0)
        row = frame(root)
        row.addStretch()
        button(row, tr("完成"), self.accept, "primary")

    def update_value(self, key, value):
        from connection import RetryPolicy

        self.w.preferences.setValue(key, value)
        self.w.policy = RetryPolicy.load(self.w.preferences)

    def open_page(self, callback):
        self.accept()
        callback()

    def display_editors(self):
        for name, field in self.locations.items():
            entry = self.w.editors.items.get(name)
            text = tr("正在检测…")
            if not self.w.editors.busy:
                text = (
                    tr("未检测到编辑器")
                    if not entry
                    else "\n".join(
                        filter(None, [entry.path, tr(entry.error) or tr("可用")])
                    )
                )
            field.setText(text)

    def open_cache(self):
        path = self.w.previews.cache.root
        try:
            path.mkdir(mode=0o700, parents=True, exist_ok=True)
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))
        except OSError as exc:
            QMessageBox.warning(self, tr("文件与缓存"), str(exc))

    def trim(self, clear):
        service = self.w.previews
        if service.pending or service.asking:
            self.usage.setText(tr("正在处理其他文件，请稍后重试。"))
            return
        if clear and service.active:
            if not self.w.ask(
                tr(
                    "请先关闭本地编辑器中的预览文件。继续将停止监视这些副本并清理缓存，未同步的修改会保留。"
                )
            ):
                return
            service.active.clear()
            service.cache.pinned.clear()

        def done(result):
            from shiboken6 import isValid

            if isValid(self):
                self.usage.setText(
                    str(result)
                    if isinstance(result, Exception)
                    else tr("当前缓存占用 {0:.1f} MiB").format(result / 1024**2)
                )

        service.trim(clear, done)


def manual():
    url = "https://superexpertdoctor.github.io/RemoteAnything.github.io/"
    QDesktopServices.openUrl(QUrl(url + ("en/" if language() == "en" else "")))


def settings(w):
    dialog = Preferences(w)
    dialog.exec()
    change_language(w, dialog.selector.currentData())
    w.preferences.sync()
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
    options = bar.addMenu(tr("设置"))
    options.addAction(tr("偏好设置"), lambda: settings(w))
    languages = options.addMenu("界面语言 / Language")
    languages.addAction("简体中文", lambda: change_language(w, "zh"))
    languages.addAction("English", lambda: change_language(w, "en"))
    options.addAction(tr("日志管理"), lambda: w.show_logs())
    options.addAction(tr("存档管理"), lambda: w.view(5))
    options.addSeparator()
    options.addAction(tr("退出 RemoteAnything"), w.exit_app)
    view = bar.addMenu(tr("视图"))
    view.addAction(tr("服务器管理"), w.manage)
    view.addAction(tr("新建连接"), w.new_connection)
    view.addAction(tr("全部监视"), lambda: w.activate("fleet"))
    view.addSeparator()
    from dashboard import PAGES, set_theme

    for i, (title, _) in PAGES.items():
        view.addAction(tr(title), lambda checked=False, i=i: w.view(i))
    view.addSeparator()
    themes = view.addMenu(tr("主题"))
    for mode in ["云白", "深夜", "薄荷"]:
        themes.addAction(tr(mode), lambda checked=False, mode=mode: set_theme(w, mode))
    view.addAction(tr("恢复默认布局"), lambda: reset_layout(w))
    help_menu = bar.addMenu(tr("帮助"))
    help_menu.addAction(tr("在线文档"), manual)
    help_menu.addAction(
        tr("使用说明"),
        lambda: QMessageBox.information(
            w,
            tr("使用说明"),
            tr(
                "点击左上角的服务器图标，勾选 IP、用户或端口后点击「连接所选」。每个端口使用独立标签页。点击加号可填写新的 SSH 连接信息。连接后进入 TensorBoard，添加远端日志目录并选择 Conda 环境。\n\n拖动面板之间的分隔线调整大小。点击左下角设置可查看日志、存档和更改关闭方式。"
            ),
        ),
    )
    help_menu.addAction(
        tr("关于 RemoteAnything"),
        lambda: QMessageBox.about(
            w,
            tr("关于 RemoteAnything"),
            "RemoteAnything "
            + VERSION
            + tr("\nSSH 远程工作区 · TensorBoard 与资源监视"),
        ),
    )
