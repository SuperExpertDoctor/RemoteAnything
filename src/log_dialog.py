"""Session log viewer with an editable capacity and a live usage summary."""

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QDialog, QMessageBox, QPlainTextEdit, QSpinBox

from session_log import KIB, MAX_KIB, MAX_RECORDS, MIN_KIB, save_limit
from visual import BLUE, GRAY, INK, button, frame, label, layout


class LogDialog(QDialog):
    def __init__(self, parent, history, path):
        super().__init__(parent)
        self.history, self.path = history, path
        self.cursor = None
        self.setAttribute(Qt.WA_DeleteOnClose)
        self.setWindowTitle("会话日志 · RemoteAnything")
        self.resize(860, 530)
        self.setMinimumWidth(680)
        box = layout(self, True, 18, 12)
        head = frame(box)
        label(head, "会话日志", 20, INK, 700)
        head.addStretch()
        button(head, "清空日志", self.clear_log, "stop")
        settings = frame(box, "card", True, (16, 12, 16, 12), 8)
        row = frame(settings)
        label(row, "容量上限", 14, INK, 600)
        self.limit = QSpinBox()
        self.limit.setButtonSymbols(QSpinBox.NoButtons)
        self.limit.setRange(MIN_KIB, MAX_KIB)
        self.limit.setSingleStep(64)
        self.limit.setSuffix(" KiB")
        self.limit.setFixedWidth(108)
        row.addWidget(self.limit)
        self.apply_button = button(row, "应用", self.apply_limit, "primary")
        self.apply_button.setDefault(True)
        row.addStretch()
        self.usage = label(row, "", 13, BLUE, 600)
        label(
            settings,
            f"可设置 {MIN_KIB}–{MAX_KIB} KiB。所有服务器共用一个文件，写入前自动移除超出上限的最旧记录。",
            12,
            GRAY,
            wrap=True,
        )
        self.viewer = QPlainTextEdit()
        self.viewer.setReadOnly(True)
        self.viewer.setUndoRedoEnabled(False)
        self.viewer.setPlaceholderText(
            "暂无会话日志。连接服务器后，运行信息会显示在这里。"
        )
        box.addWidget(self.viewer, 1)
        foot = frame(box)
        self.file_info = label(foot, "", 12, GRAY, stretch=1)
        if self.history.path is None:
            self.limit.setEnabled(False)
        foot.addStretch()
        self.count = label(foot, "", 12, GRAY)
        self.refresh()
        self.limit.setValue(self.active_kib)
        self.limit.valueChanged.connect(self.check_changed)
        self.check_changed()
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.refresh)
        self.timer.start(300)

    def check_changed(self):
        self.apply_button.setEnabled(
            self.history.path is not None and self.limit.value() != self.active_kib
        )

    def refresh(self):
        issue = self.parent().log_error
        self.file_info.setText(
            "暂未写入文件  ·  " + issue
            if issue
            else f"logs/session.log  ·  窗口显示最近 {MAX_RECORDS} 条"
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
        self.usage.setText(f"已用 {usage}  /  {self.active_kib} KiB")
        self.count.setText(
            f"显示 {state.count} 条    ·    本次自动移除 {state.dropped} 条"
        )

    def apply_limit(self):
        value = self.limit.value()
        try:
            self.history.resize(value)
            save_limit(self.path, value)
        except OSError as exc:
            QMessageBox.warning(
                self, "设置未保存", f"请检查日志文件与目录权限。\n{exc}"
            )
            return
        self.refresh()
        self.check_changed()

    def clear_log(self):
        if (
            QMessageBox.question(
                self,
                "清空会话日志",
                "清空本地会话日志文件和窗口中的记录？服务器上的训练文件不受影响。"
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
                QMessageBox.warning(self, "无法清空文件", str(exc))
            self.refresh()
