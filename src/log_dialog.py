"""Session log viewer with an editable capacity and a live usage summary."""

from i18n import tr

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QMessageBox,
    QPlainTextEdit,
    QSpinBox,
    QProgressBar,
)

from session_log import KIB, MAX_KIB, MAX_RECORDS, MIN_KIB, save_limit
from visual import BLUE, GRAY, INK, button, frame, label, layout, line


class LogDialog(QDialog):
    def __init__(self, parent, selected, *, embedded=False):
        super().__init__(parent)
        self.w = parent
        self.embedded = embedded
        self.store = parent.journals
        self.cursor = None
        self.key = selected
        self.history = None
        self.setWindowTitle(tr("会话日志 · RemoteAnything"))
        if embedded:
            self.setWindowFlags(Qt.Widget)
            self.setObjectName("embedded")
        else:
            self.setAttribute(Qt.WA_DeleteOnClose)
            self.resize(880, 565)
            self.setMinimumWidth(640)
        box = layout(self, True, 0 if embedded else 18, 10)
        head = frame(box)
        label(
            head,
            tr("日志来源") if embedded else tr("日志管理"),
            14 if embedded else 20,
            INK,
            650,
        )
        self.source = QComboBox()
        self.source.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.source.setMinimumContentsLength(12)
        head.addWidget(self.source, 1)
        button(head, tr("清空日志"), self.clear_log, "stop", "trash")
        settings = frame(box, "settingGroup", True, (14, 10, 14, 10), 8)
        row = frame(settings)
        label(row, tr("容量上限"), 13, INK, 600)
        self.limit = QSpinBox()
        self.limit.setButtonSymbols(QSpinBox.NoButtons)
        self.limit.setRange(MIN_KIB, MAX_KIB)
        self.limit.setSingleStep(64)
        self.limit.setSuffix(" KiB")
        self.limit.setMinimumWidth(112)
        row.addWidget(self.limit, 1)
        self.presets = QComboBox()
        self.presets.addItem(tr("常用容量"), None)
        for size in (1, 5, 10, 20, 50, 100, 256, 512, 1024):
            self.presets.addItem(f"{size} MiB", size * KIB)
        self.presets.activated.connect(self.preset)
        row.addWidget(self.presets)
        self.apply_button = button(row, tr("应用"), self.apply_limit, "primary")
        summary = frame(settings, gap=12)
        self.usage = label(summary, "", 13, BLUE, 600)
        self.count = label(summary, "", 12, GRAY, stretch=1, wrap=True)
        self.count.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.meter = QProgressBar()
        self.meter.setTextVisible(False)
        self.meter.setFixedHeight(6)
        settings.addWidget(self.meter)
        hint = tr(
            "每个连接的各项功能共用一份日志。容量可设为 {0}–{1} KiB，达到上限后保留最新记录。"
        ).format(MIN_KIB, MAX_KIB)
        label(settings, hint, 12, GRAY, wrap=True)
        paper = frame(box, "logpaper", True, (1, 1, 1, 1), 0, 1)
        foot = frame(paper, pad=(12, 8, 12, 8))
        self.file_info = label(foot, "", 12, GRAY, stretch=1, wrap=True)
        self.file_info.setTextInteractionFlags(Qt.TextSelectableByMouse)
        line(paper)
        self.viewer = QPlainTextEdit()
        self.viewer.setObjectName("journal")
        self.viewer.setReadOnly(True)
        self.viewer.setUndoRedoEnabled(False)
        self.viewer.setPlaceholderText(
            tr("暂无会话日志。连接服务器后，运行信息会显示在这里。")
        )
        paper.addWidget(self.viewer, 1)
        self.source.currentIndexChanged.connect(self.switch)
        self.limit.valueChanged.connect(self.check_changed)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.refresh)
        self.timer.setInterval(300)

    def showEvent(self, event):
        super().showEvent(event)
        self.store = self.w.journals
        selected = self.key or (
            self.w.log_key(self.w.filter) if self.w.filter else None
        )
        self.populate(selected)
        self.w.log_views.add(self)
        self.timer.start()

    def hideEvent(self, event):
        self.timer.stop()
        self.w.log_views.discard(self)
        super().hideEvent(event)

    def populate(self, selected):
        w = self.w
        choices = self.store.choices((w.log_key(n), n.server.display) for n in w.nodes)
        self.source.blockSignals(True)
        self.source.clear()
        for key, text in choices.items():
            self.source.addItem(text, key)
        self.source.setCurrentIndex(max(0, self.source.findData(selected)))
        self.source.blockSignals(False)
        self.switch()

    def refresh_names(self):
        w = self.w
        for n in w.nodes:
            i = self.source.findData(w.log_key(n))
            if i >= 0:
                self.source.setItemText(i, n.server.display)

    def switch(self, *_):
        self.key = self.source.currentData()
        self.path = self.store.limit_path(self.key)
        self.history = self.store.history(self.key)
        self.limit.setEnabled(self.history.path is not None)
        self.presets.setEnabled(self.history.path is not None)
        self.cursor = None
        self.viewer.clear()
        self.source.setAccessibleDescription(self.source.currentText())
        self.refresh()
        self.limit.setValue(self.active_kib)
        self.check_changed()

    def preset(self, index):
        value = self.presets.itemData(index)
        if value is not None:
            self.limit.setValue(value)
        self.presets.setCurrentIndex(0)

    def check_changed(self):
        self.apply_button.setEnabled(
            self.history.path is not None and self.limit.value() != self.active_kib
        )

    def refresh(self):
        issue = self.store.errors.get(self.key) or self.w.log_error
        self.file_info.setText(
            tr("暂未写入文件  ·  ") + issue
            if issue
            else tr("logs/{0}.log  ·  最近 {1} 条").format(self.key, MAX_RECORDS)
        )
        if self.store.discarded:
            self.file_info.setText(
                self.file_info.text()
                + tr(" · 写入失败，已释放 {0} 份过期缓存").format(self.store.discarded)
            )
        state = self.history.snapshot(self.cursor)
        if state is None:
            return
        bar = self.viewer.verticalScrollBar()
        follow = self.cursor is None or bar.value() >= bar.maximum()
        self.cursor = state.cursor
        self.active_kib = state.limit // KIB
        self.meter.setRange(0, state.limit)
        self.meter.setValue(state.used)
        self.viewer.setMaximumBlockCount(max(1, state.count))
        text = "\n".join(state.lines)
        if state.replace:
            self.viewer.setPlainText(text)
        elif state.lines:
            self.viewer.appendPlainText(text)
        if follow:
            bar.setValue(bar.maximum())
        usage = f"{state.used} B" if state.used < KIB else f"{state.used / KIB:.1f} KiB"
        if self.active_kib >= 1024 and not self.active_kib % 1024:
            usage = f"{state.used / KIB ** 2:.2f} MiB"
            self.usage.setText(tr("已用 {0}  /  {1} MiB").format(usage, self.active_kib // 1024))
        else:
            self.usage.setText(tr("已用 {0}  /  {1} KiB").format(usage, self.active_kib))
        self.count.setText(
            tr("显示 {0} 条    ·    本次自动移除 {1} 条").format(
                state.count, state.dropped
            )
        )

    def apply_limit(self):
        value = self.limit.value()
        try:
            self.history.resize(value)
            save_limit(self.path, value)
        except OSError as exc:
            QMessageBox.warning(
                self,
                tr("设置未保存"),
                tr("请检查日志文件与目录权限。\n{0}").format(exc),
            )
            return
        self.refresh()
        self.check_changed()

    def clear_log(self):
        from cleanup import confirm

        if confirm(
            self,
            tr("清空会话日志"),
            tr("清空当前所选日志的全部记录？其他服务器日志和远端文件会保留。")
            if self.history.path
            else tr("清空窗口中的记录？"),
            tr("确认清空"),
        ):
            try:
                self.history.clear()
            except OSError as exc:
                QMessageBox.warning(self, tr("无法清空文件"), str(exc))
            self.refresh()
