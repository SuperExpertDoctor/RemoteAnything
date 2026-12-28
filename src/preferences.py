"""Desktop menus, persistent layout and close-button preference."""

import sys

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QFrame,
    QListWidget,
    QLineEdit,
    QLabel,
    QPushButton,
    QScrollArea,
    QMessageBox,
    QSpinBox,
    QSplitter,
    QStackedWidget,
    QWidget,
)

from desktop import autorun
from i18n import change_language, language, tr
from titlebar import TitleBar
from visual import GRAY, INK, button, frame, icon, label, layout, line

VERSION = "1.10.0"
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
        available = w.screen().availableGeometry()
        self.resize(min(960, available.width() - 28), min(630, available.height() - 42))
        root = layout(self, True, 16, 12)
        row = frame(root, gap=14, stretch=1)
        navigation = frame(row, vertical=True, gap=8)
        navigation.parentWidget().setFixedWidth(201 if language() == "en" else 183)
        search = QLineEdit()
        search.setAccessibleName(tr("查找设置"))
        search.setPlaceholderText(tr("查找设置"))
        search.setClearButtonEnabled(True)
        search.addAction(icon("search"), QLineEdit.LeadingPosition)
        navigation.addWidget(search)
        self.list = QListWidget()
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.list.setObjectName("settingsList")
        navigation.addWidget(self.list, 1)
        pages = QStackedWidget()
        row.addWidget(pages, 1)
        self.list.currentRowChanged.connect(pages.setCurrentIndex)
        matches = label(navigation, tr("未找到匹配设置"), 12, GRAY, wrap=True)
        matches.hide()

        def find(text):
            word = text.strip().casefold()
            first = -1
            for i in range(self.list.count()):
                item = self.list.item(i)
                hit = word in item.text().casefold()
                if not hit and word:
                    hit = any(
                        word in w.text().casefold()
                        for kind in (QLabel, QCheckBox, QPushButton)
                        for w in pages.widget(i).findChildren(kind)
                        if len(w.text()) < 200
                    )
                item.setHidden(not hit)
                if hit and first < 0:
                    first = i
            matches.setVisible(first < 0)
            if first >= 0 and (
                not self.list.currentItem() or self.list.currentItem().isHidden()
            ):
                self.list.setCurrentRow(first)

        search.textChanged.connect(find)
        search.returnPressed.connect(lambda: self.list.setFocus())

        def page(name):
            self.list.addItem(tr(name))
            pane = QFrame()
            pane.setObjectName("card")
            scroll = QScrollArea()
            scroll.setFrameShape(QFrame.NoFrame)
            scroll.setWidgetResizable(True)
            scroll.setWidget(pane)
            pages.addWidget(scroll)
            box = layout(pane, True, 16 if available.width() < 900 else 20, 10)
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
        group = frame(box, "settingGroup", True, 14, 7)
        row = frame(group)
        label(row, tr("恢复默认设置"), 14, INK, 600, stretch=1)
        button(row, tr("格式化配置"), self.reset_settings, "stop", "refresh")
        label(
            group,
            tr("重置客户端偏好和布局。SSH 存档、登录凭据和日志会保留。"),
            12,
            GRAY,
            wrap=True,
        )

        box = page("外观与语言")
        box.setSpacing(8)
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
        from ui_fonts import controls

        controls(box, w)
        from PySide6.QtCore import QSize
        from PySide6.QtWidgets import QButtonGroup, QToolButton

        from desktop import connection_icon

        line(box)
        head = frame(box)
        label(head, tr("服务器在线红点"), 16, INK, 650, 1)
        options = frame(box)
        group = QButtonGroup(self)
        entries = {}
        previews = frame(box, "settingGroup", False, 10)
        icons = []
        for title, size in [
            ("任务栏", 32),
            ("系统托盘", 19),
            ("标题栏", 22),
            ("全部离线", 28),
        ]:
            part = frame(previews, vertical=True, stretch=1)
            pic = label(part, "")
            pic.setAlignment(Qt.AlignCenter)
            label(part, tr(title), 12, GRAY).setAlignment(Qt.AlignCenter)
            icons.append((pic, size))

        def preview(pos):
            image = connection_icon(w.normal_icon, pos)
            for i, (pic, size) in enumerate(icons):
                pic.setPixmap((w.normal_icon if i == 3 else image).pixmap(size, size))

        def choose(pos):
            entries[pos].setChecked(True)
            w.change_corner(pos)
            preview(pos)

        for pos, text in (
            ("tl", "左上"),
            ("bl", "左下"),
            ("tr", "右上"),
            ("br", "右下"),
        ):
            b = QToolButton()
            b.setObjectName("corner_" + pos)
            b.setText(tr(text))
            b.setCheckable(True)
            b.setCursor(Qt.PointingHandCursor)
            b.setIcon(connection_icon(w.normal_icon, pos))
            b.setIconSize(QSize(42, 42))
            b.setToolButtonStyle(Qt.ToolButtonTextUnderIcon)
            b.setFixedHeight(76)
            b.setMinimumWidth(80)
            b.setStyleSheet(
                "QToolButton {border:1px solid #AABBD4;border-radius:10px;} QToolButton:hover{border-color:#7895FA;} QToolButton:checked{background:#EAF0FF;color:#284FC9;border:2px solid #365BD9;font-weight:bold;}"
            )
            options.addWidget(b, 1)
            b.setChecked(w.corner == pos)
            group.addButton(b)
            entries[pos] = b
            b.clicked.connect(lambda _, pos=pos: choose(pos))
        preview(w.corner)
        button(head, tr("恢复默认位置"), lambda: choose("br"), "link")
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
                "各服务器独立计时。连接成功或失败时发送通知。意外断线超过设定时长或重连失败时，同一次中断只提醒一次。主动断开不提醒。"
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
        from editor_settings import editor_settings

        editor_settings(self, page("远程开发"))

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
        from archives import ArchiveView
        from cleanup import add_cleanup
        from log_dialog import LogDialog

        box = page("日志管理")
        self.log_view = LogDialog(w, None, embedded=True)
        box.addWidget(self.log_view, 1)
        add_cleanup(self, box, archives=False)
        box = page("存档管理")
        self.archives = ArchiveView(w, self)
        box.addWidget(self.archives, 1)
        add_cleanup(self, box, archives=True)
        box = page("Git 监视")
        label(
            box,
            tr("默认设置仅用于新建监视任务。已开启的任务在切换标签时继续运行。"),
            13,
            GRAY,
            wrap=True,
        )
        spin(box, "git/seconds", "检查间隔", 30, 3600, "秒").setMinimum(5)
        checkbox(box, "git/commits", "本地提交", True)
        checkbox(box, "git/pushes", "推送成功", True)
        line(box)
        label(box, tr("本次会话的监视任务"), 14, INK, 600)
        subscriptions = QListWidget()
        box.addWidget(subscriptions, 1)
        keys = list(w.watches.entries)
        for n, path in keys:
            sub = w.watches.entries[n, path]
            subscriptions.addItem(
                n.server.display
                + "   ·   "
                + (sub.branch or tr("全部本地分支"))
                + "   ·   "
                + path
            )

        def remove_task():
            index = subscriptions.currentRow()
            if index >= 0:
                w.watches.entries.pop(keys.pop(index), None)
                subscriptions.takeItem(index)

        row = frame(box)
        row.addStretch()
        remove = button(row, tr("停止监视"), remove_task, "stop")
        remove.setEnabled(False)
        subscriptions.currentRowChanged.connect(lambda i: remove.setEnabled(i >= 0))

        from gitgraph.network import revoke_all

        box = page("GitHub 网络")
        label(
            box,
            tr("点击 Git Graph 中的「检测 GitHub」后，优先通过服务器查询公开分支。"),
            13,
            GRAY,
            wrap=True,
        )
        spin(box, "git/timeout", "连接超时", 5, 10, "秒")
        spin(
            box,
            "git/attempts",
            "直连尝试次数",
            1,
            3,
            "次" if language() == "zh" else "",
        )
        line(box)
        assist = checkbox(box, "git/assist", "直连失败时询问是否使用本地网络", True)
        auto = checkbox(box, "git/autoReturn", "刷新时优先尝试恢复服务器直连", True)
        auto.setEnabled(assist.isChecked())
        assist.toggled.connect(auto.setEnabled)
        assist.toggled.connect(lambda allowed: None if allowed else revoke_all(w))
        label(
            box,
            tr(
                "仅查询当前仓库的公开分支，不发送 SSH 凭据，不修改 Git 配置。授权在切换仓库、恢复直连或断开 SSH 后失效。"
            ),
            13,
            GRAY,
            wrap=True,
        )
        row = frame(box)
        button(row, tr("清除本次会话的网络授权"), lambda: revoke_all(w))
        row.addStretch()
        box.addStretch()

        box = page("训练可视化")
        spin(box, "train/interval", "默认刷新间隔", 10, 3600, "秒").setMinimum(3)
        spin(box, "train/limit", "每条曲线绘制上限", 2000, 10000, "点").setMinimum(100)
        spin(box, "train/cache", "指标缓存容量", 500, 4096, "MiB")
        cols = QComboBox()
        cols.addItems([tr("自动"), "1", "2", "3", "4"])
        cols.setCurrentIndex(prefs.value("train/columns", 0, type=int))
        cols.currentIndexChanged.connect(
            lambda i: self.update_value("train/columns", i)
        )
        setting(box, "每行图表数", cols)
        checkbox(box, "train/slow", "省流量模式（至少 60 秒刷新一次）", False)
        browser = setting(box, "TensorBoard 打开方式", QComboBox())
        browser.setObjectName("tensorBoardBrowser")
        for value, name in (
            ("system", "系统默认浏览器"),
            ("internal", "软件内浏览器"),
            ("chrome", "Google Chrome"),
            ("edge", "Microsoft Edge"),
        ):
            browser.addItem(tr(name), value)
        browser.setCurrentIndex(
            max(0, browser.findData(prefs.value("train/browser", "system")))
        )
        browser.currentIndexChanged.connect(
            lambda _: self.update_value("train/browser", browser.currentData())
        )
        checkbox(box, "train/disk", "在此设备缓存指标与读取位置", True)
        button(box, tr("清空指标缓存"), lambda: w.training.clear_cache(self), "stop")
        box.addStretch()
        box = page("消息通知")
        for key, name in [
            ("ssh", "SSH 连接"),
            ("git", "Git 监视"),
            ("GPU", "GPU 空闲"),
            ("EXIT", "进程已退出"),
            ("training", "训练指标"),
            ("TRANSFER", "传输完成"),
            ("DISK", "存储空间不足"),
            ("VRAM", "显存占用过高"),
        ]:
            checkbox(box, "notify/" + key, name, True)
        checkbox(box, "notify/quiet", "夜间静音（22:00–08:00）", False)
        checkbox(box, "notify/critical", "严重异常仍提醒", True)
        box.addStretch()
        box = page("资源告警")
        threshold = setting(box, "磁盘可用空间低于", QSpinBox())
        threshold.setObjectName("alerts/free")
        threshold.setRange(0, 100000)
        threshold.setSpecialValueText(tr("仅剩 0 B"))
        threshold.setSuffix(" GiB")
        threshold.setValue(prefs.value("alerts/free", 5, type=int))
        scope = setting(box, "触发条件", QComboBox())
        scope.addItems([tr("所有磁盘"), tr("至少指定数量")])
        count = setting(box, "磁盘数量", QSpinBox())
        count.setObjectName("alerts/diskCount")
        count.setRange(1, 128)
        current = prefs.value("alerts/diskCount", 0, type=int)
        scope.setCurrentIndex(int(current > 0))
        count.setValue(max(1, current))
        disk_preview = label(box, "", 13, GRAY, wrap=True)

        def update_disks(*_, save=True):
            from telemetry import disk_condition

            count.setEnabled(scope.currentIndex() == 1)
            limit = threshold.value()
            minimum = count.value() if count.isEnabled() else 0
            if save:
                self.update_value("alerts/free", limit)
                self.update_value("alerts/diskCount", minimum)
            note = tr("每台服务器独立判断。仅统计可写磁盘，重复挂载只计一次。")
            active = [
                n for n in w.nodes if n.active and (not w.filter or w.filter is n)
            ]
            for n in active[:4]:
                state, low = disk_condition(
                    n.host.disks, n.host.disk_complete, limit, minimum
                )
                note += (
                    "\n"
                    + n.server.display
                    + "  ·  "
                    + (
                        tr("等待完整采样")
                        if state is None
                        else tr("{0} / {1} 块磁盘空间不足").format(
                            len(low), len(n.host.disks)
                        )
                    )
                )
            disk_preview.setText(note)

        for signal in (
            threshold.valueChanged,
            scope.currentIndexChanged,
            count.valueChanged,
        ):
            signal.connect(update_disks)
        update_disks(save=False)
        spin(box, "alerts/vram", "显存占用达到", 98, 100, "%")
        spin(box, "alerts/samples", "连续样本数", 3, 100, "次")
        box.addStretch()
        from ops.settings import build

        build(self, page)
        box = page("关于 RemoteAnything")
        label(box, "RemoteAnything  " + VERSION, 18, INK, 650)
        label(box, tr("\nSSH 远程工作区 · TensorBoard 与资源监视"), 13, GRAY, wrap=True)
        button(box, tr("在线文档"), lambda: manual("settings"), "", "open")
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

    def reset_settings(self):
        from cleanup import confirm
        from connection import RetryPolicy
        from dashboard import set_theme
        from integration import Launcher
        from telemetry import Radar

        description = tr(
            "将恢复默认语言、主题、布局、启动与关闭方式、SSH 重连、编辑器路径、GPU 雷达和缓存偏好。密码库将恢复默认允许保存。保留 SSH 存档、登录凭据、主机指纹、监控快照、日志及其容量设置，当前连接不会断开。"
        )
        if not confirm(
            self,
            tr("格式化配置"),
            description,
            tr("确认格式化"),
            tr("是否格式化当前软件的配置信息？清理后不可复原。"),
        ):
            return
        w = self.w
        try:
            if getattr(sys, "frozen", False) and autorun():
                autorun(False)
            if w.radar_view:
                w.radar_view.delay.stop()
            from gitgraph.network import revoke_all

            revoke_all(w)
            w.watches.clear()
            w.radar.path.unlink(missing_ok=True)
            w.theme_file.unlink(missing_ok=True)
            # Submit any pending edits before clearing the settings store.
            self.selector.setCurrentIndex(self.selector.findData("zh"))
            self.accept()
            w.change_corner("br")
            w.training.clear()
            from ops.domain import DEFAULTS, examples

            folder = w.ops.config["folder"]
            preserved = {
                k: w.preferences.value(k)
                for k in w.preferences.allKeys()
                if k.startswith(("ops/members/", "ops/archives", "ops/logdir"))
            }
            w.ops.configure(**DEFAULTS, folder=folder, cli={}, probe="")
            w.ops.set_rules(examples())
            w.preferences.clear()
            w.ops.save("config", w.ops.config)
            for k, v in preserved.items():
                w.preferences.setValue(k, v)
            w.ops.discover()
            w.preferences.sync()
            if w.preferences.status() != w.preferences.Status.NoError:
                raise OSError(tr("无法保存配置"))
            w.policy = RetryPolicy.load(w.preferences)
            w.radar = Radar(w.radar.path)
            if w.radar_view is not None:
                w.workspaces.removeWidget(w.radar_view)
                w.radar_view.deleteLater()
                w.radar_view = None
            w.editors.refresh()
            for launcher in w.findChildren(Launcher):
                launcher.combo.setCurrentIndex(0)
            w.form.refresh_hint()
            change_language(w, "zh")
            set_theme(w, "云白")
            reset_layout(w)
        except OSError as exc:
            QMessageBox.warning(w, tr("格式化配置"), str(exc))

    def update_value(self, key, value):
        from connection import RetryPolicy

        self.w.preferences.setValue(key, value)
        if key.startswith("alerts/"):
            from notifications import Event

            counters = self.w.training.resource
            for k in list(counters):
                if key == "alerts/samples" or k[1] == (
                    Event.VRAM if key == "alerts/vram" else Event.DISK
                ):
                    counters.pop(k, None)
        self.w.policy = RetryPolicy.load(self.w.preferences)

    def display_editors(self):
        self.update_paths()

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
        if clear and (service.active or service.cache.pinned):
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


MANUAL = {
    0: "resources",
    1: "tensorboard",
    2: "processes",
    3: "files#terminal",
    4: "files",
    5: "settings#archives",
    6: "resources#radar",
    8: "prompts",
    9: "git-graph",
    10: "research",
    11: "processes#members",
    12: "processes#history",
    13: "processes#policies",
    14: "processes#audit",
}


def manual(page=""):
    name, _, anchor = (page or "index").partition("#")
    url = "https://superexpertdoctor.github.io/RemoteAnything.github.io/"
    suffix = ("en/" if language() == "en" else "") + name + ".html"
    QDesktopServices.openUrl(QUrl(url + suffix + ("#" + anchor if anchor else "")))


def context_manual(w):
    if w.screens.currentWidget() is not w.root:
        return manual("ssh")
    topic = MANUAL.get(w.page, "index")
    if w.page == 2 and w.filter:
        topic += {0: "#ports", 1: "#list", 4: "#tasks"}.get(
            w.filter.task_page, "#watch"
        )
    manual(topic)


def settings(w, name=None):
    dialog = Preferences(w)
    if isinstance(name, str):
        for i in range(dialog.list.count()):
            if dialog.list.item(i).text() == tr(name):
                dialog.list.setCurrentRow(i)
                break
    dialog.exec()
    change_language(w, dialog.selector.currentData())
    v = w.ops.view
    if v is not None and w.page in (2, 11, 12, 13, 14):
        if w.page == 12:
            w.render()
        elif w.filter is not None:
            w.ops.refresh(w.filter)
    w.preferences.sync()
    dialog.deleteLater()


def reset_layout(w):
    w.preferences.remove("split")
    w.sidebar_compact = w.training.filters_hidden = False
    w.update_sidebar()
    w.workspace_split.setSizes([236, 980])
    w.entry_split.setSizes([565, 635])
    w.manager_split.setSizes([385, 252])
    for node in w.nodes:
        if 9 in node.tools:
            node.tools[9].reset_layout()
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
    from mini import show_mini

    view.addAction(tr("悬浮小窗"), lambda: show_mini(w), "Ctrl+Shift+M")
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
    help_menu.addAction(tr("本页帮助"), lambda: context_manual(w), "F1")
    help_menu.addAction(tr("在线文档"), lambda: manual())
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
