"""Session log viewer with an editable capacity and a live usage summary."""

from i18n import tr

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QComboBox, QDialog, QMessageBox, QPlainTextEdit, QSpinBox

from session_log import KIB, MAX_KIB, MAX_RECORDS, MIN_KIB, save_limit
from visual import BLUE, GRAY, INK, button, frame, label, layout


class LogDialog(QDialog):
    def __init__(self, parent, selected):
        super().__init__(parent)
        self.store = parent.journals
        self.cursor = None
        self.setAttribute(Qt.WA_DeleteOnClose)
        self.setWindowTitle(tr("会话日志 · RemoteAnything"))
        self.resize(860, 530)
        self.setMinimumWidth(680)
        box = layout(self, True, 18, 12)
        head = frame(box)
        label(head, tr("日志管理"), 20, INK, 700)
        self.source = QComboBox()
        self.source.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.source.setMinimumContentsLength(26)
        head.addWidget(self.source, 1)
        head.addStretch()
        button(head, tr("清空日志"), self.clear_log, "stop")
        settings = frame(box, "card", True, (16, 12, 16, 12), 8)
        row = frame(settings)
        label(row, tr("容量上限"), 14, INK, 600)
        self.limit = QSpinBox()
        self.limit.setButtonSymbols(QSpinBox.NoButtons)
        self.limit.setRange(MIN_KIB, MAX_KIB)
        self.limit.setSingleStep(64)
        self.limit.setSuffix(" KiB")
        self.limit.setFixedWidth(108)
        row.addWidget(self.limit)
        self.apply_button = button(row, tr("应用"), self.apply_limit, "primary")
        self.apply_button.setDefault(True)
        row.addStretch()
        self.usage = label(row, "", 13, BLUE, 600)
        label(
            settings,
            tr(
                "每个连接的各项功能共用一份日志。容量可设为 {0}–{1} KiB，达到上限后保留最新记录。"
            ).format(MIN_KIB, MAX_KIB),
            12,
            GRAY,
            wrap=True,
        )
        self.viewer = QPlainTextEdit()
        self.viewer.setReadOnly(True)
        self.viewer.setUndoRedoEnabled(False)
        self.viewer.setPlaceholderText(
            tr("暂无会话日志。连接服务器后，运行信息会显示在这里。")
        )
        box.addWidget(self.viewer, 1)
        foot = frame(box)
        self.file_info = label(foot, "", 12, GRAY, stretch=1)
        foot.addStretch()
        self.count = label(foot, "", 12, GRAY)
        self.populate(selected)
        self.source.currentIndexChanged.connect(self.switch)
        self.limit.valueChanged.connect(self.check_changed)
        self.check_changed()
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.refresh)
        self.timer.start(300)

    def populate(self, selected):
        w = self.parent()
        choices = self.store.choices((w.log_key(n), n.server.display) for n in w.nodes)
        self.source.blockSignals(True)
        self.source.clear()
        for key, text in choices.items():
            self.source.addItem(text, key)
        self.source.setCurrentIndex(max(0, self.source.findData(selected)))
        self.source.blockSignals(False)
        self.switch()

    def refresh_names(self):
        w = self.parent()
        for n in w.nodes:
            i = self.source.findData(w.log_key(n))
            if i >= 0:
                self.source.setItemText(i, n.server.display)

    def switch(self, *_):
        self.key = self.source.currentData()
        self.path = self.store.limit_path(self.key)
        self.history = self.store.history(self.key)
        self.limit.setEnabled(self.history.path is not None)
        self.cursor = None
        self.viewer.clear()
        self.refresh()
        self.limit.setValue(self.active_kib)
        self.check_changed()

    def check_changed(self):
        self.apply_button.setEnabled(
            self.history.path is not None and self.limit.value() != self.active_kib
        )

    def refresh(self):
        issue = self.store.errors.get(self.key) or self.parent().log_error
        self.file_info.setText(
            tr("暂未写入文件  ·  ") + issue
            if issue
            else tr("logs/{0}.log  ·  最近 {1} 条").format(self.key, MAX_RECORDS)
        )
        self.file_info.setToolTip(issue or str(self.history.path))
        state = self.history.snapshot(self.cursor)
        if state is None:
            return
        bar = self.viewer.verticalScrollBar()
        follow = self.cursor is None or bar.value() >= bar.maximum()
        self.cursor = state.cursor
        self.active_kib = state.limit // KIB
        self.viewer.setMaximumBlockCount(max(1, state.count))
        text = "\n".join(state.lines)
        if state.replace:
            self.viewer.setPlainText(text)
        elif state.lines:
            self.viewer.appendPlainText(text)
        if follow:
            bar.setValue(bar.maximum())
        usage = f"{state.used} B" if state.used < KIB else f"{state.used / KIB:.1f} KiB"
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
        if (
            QMessageBox.question(
                self,
                "清空会话日志",
                "清空当前所选日志的全部记录？其他服务器日志和远端文件会保留。"
                if self.history.path
                else "清空窗口中的记录？",
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No,
            )
            == QMessageBox.Yes
        ):
            try:
                self.history.clear()
            except OSError as exc:
                QMessageBox.warning(self, tr("无法清空文件"), str(exc))
            self.refresh()
