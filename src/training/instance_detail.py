"""Details for the focused TensorBoard task. Batch selection is independent."""

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QComboBox,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QSizePolicy,
)

from i18n import tr
from visual import (
    BLUE,
    GRAY,
    INK,
    RED,
    TEAL,
    FittedName,
    button,
    frame,
    icon,
    label,
    layout,
    line,
    tone,
)


def runtime_for(job):
    if job.recovery or getattr(job.worker, "managed", None):
        return "tmux"
    cfg = getattr(job.worker, "cfg", None) or job.board
    if cfg.mode == "forward":
        return "forward"
    return cfg.runtime


def mode_name(mode):
    return tr(
        {"tmux": "tmux 后台常驻", "direct": "SSH 直连", "forward": "仅转发"}[mode]
    )


def mode_hint(mode):
    return tr(
        {
            "tmux": "断开 SSH 后继续运行，点击停止才会结束服务。",
            "direct": "随 SSH 会话结束，无需安装 tmux。",
            "forward": "仅建立端口映射，停止时保留远端服务。",
        }[mode]
    )


def summary(error):
    last = error.strip().splitlines()[-1] if error.strip() else ""
    if any(
        reason in error
        for reason in (
            "EnvironmentNameNotFound:",
            "EnvironmentLocationNotFound:",
            "DirectoryNotACondaEnvironmentError:",
            "Could not find conda environment:",
            "Not a conda environment:",
        )
    ):
        return tr("找不到指定的 Conda 环境，请检查环境名称或路径。")
    if "usage: new-session" in error or "unknown option -- e" in error:
        return tr("远端 tmux 不支持此启动参数，可重试或改用 SSH 直连。")
    if "tmux 启动失败" in error:
        return tr("tmux 启动失败，请检查远端环境或改用 SSH 直连。")
    return tr(last)[:140]


def error_dialog(w, name, error):
    d = QDialog(w)
    d.setWindowTitle(tr("错误详情") + " · " + name)
    d.setAttribute(Qt.WA_DeleteOnClose)
    d.resize(620, 280)
    box = layout(d, True, 18, 12)
    label(box, summary(error), 15, INK, 600, wrap=True)
    out = QPlainTextEdit()
    out.setReadOnly(True)
    out.setPlainText(error)
    box.addWidget(out, 1)
    actions = frame(box)
    button(
        actions,
        tr("复制"),
        lambda: QApplication.clipboard().setText(error),
        "link",
        "copy",
    )
    actions.addStretch()
    button(actions, tr("关闭"), d.accept, "primary")
    d.open()


class ModeButton(QPushButton):
    """An accessible two-line radio card with a persistent selected state."""

    def __init__(self, mode, active, editable, compact):
        super().__init__()
        self.mode = mode
        self.hint = mode_hint(mode)
        self.short = compact
        self.setObjectName("runtime_" + mode)
        self.setAccessibleName(mode_name(mode))
        self.setAccessibleDescription(self.hint)
        self.setCheckable(True)
        self.setAutoExclusive(True)
        self.setChecked(active)
        self.setEnabled(editable)
        self.setCursor(Qt.PointingHandCursor if editable else Qt.ArrowCursor)
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        height = 44 if compact else 74
        self.setStyleSheet(f"QPushButton{{min-height:{height}px;padding:0;border:0;}}")
        self.setMinimumHeight(height)
        self.setMaximumHeight(60 if compact else 114)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        checked = self.isChecked()
        hovered = self.underMouse() and self.isEnabled()
        color = QColor(tone(BLUE if checked or hovered else GRAY))
        bg = QColor(color)
        bg.setAlpha(38 if self.isDown() else 20 if checked else 12 if hovered else 7)
        border = QColor(color)
        border.setAlpha(
            230 if self.hasFocus() else 155 if checked else 92 if hovered else 51
        )
        p.setPen(QPen(border, 2 if self.hasFocus() else 1))
        p.setBrush(bg)
        p.drawRoundedRect(self.rect().adjusted(1, 1, -1, -1), 10, 10)
        w = self.width()
        y = self.height() // 2 - (0 if self.short else 12)
        icon(
            "server" if self.mode == "tmux" else "terminal", BLUE if checked else GRAY
        ).paint(p, 14, y - 9, 18, 18)
        font = self.font()
        font.setPixelSize(14)
        font.setBold(True)
        p.setFont(font)
        p.setPen(QColor(tone(BLUE if checked else INK)))
        p.drawText(40, y - 12, w - 76, 24, Qt.AlignVCenter, mode_name(self.mode))
        p.setPen(QPen(color, 1.5))
        p.setBrush(Qt.NoBrush)
        p.drawEllipse(w - 31, y - 7, 14, 14)
        if checked:
            p.setBrush(color)
            p.setPen(Qt.NoPen)
            p.drawEllipse(w - 27, y - 3, 6, 6)
        if not self.short:
            font.setBold(False)
            font.setPixelSize(12)
            p.setFont(font)
            p.setPen(QColor(tone(GRAY)))
            p.drawText(
                14,
                y + 7,
                w - 28,
                23,
                Qt.AlignVCenter,
                p.fontMetrics().elidedText(self.hint, Qt.ElideRight, w - 28),
            )
        p.end()


def value_row(box, caption, value, action, link=None):
    row = frame(box, gap=8)
    label(row, tr(caption), 13, GRAY, 500).setMinimumWidth(84)
    if link:
        button(row, value, link, "link", "open")
        row.addStretch()
    else:
        edit = QLineEdit(value)
        edit.setAccessibleName(tr(caption))
        edit.setReadOnly(True)
        edit.setCursorPosition(len(value))
        edit.setStyleSheet(
            "QLineEdit{border:0;background:rgba(112,140,187,0.08);color:"
            + tone(INK)
            + ";}"
        )
        row.addWidget(edit, 1)
    copy = button(
        row,
        "",
        lambda: QApplication.clipboard().setText(value),
        "icon",
        "copy",
        tr(action),
    )
    return copy


def show_candidates(manager, n, j, box):
    generation, rows, partial = j.candidates
    if n.generation != generation or not n.active:
        return
    from training.related_dialog import show_related

    w = manager.w
    strip = frame(box, "settingGroup", True, 10, 6)
    header = frame(strip)
    available = [row for row in rows if row.get("port")] if not partial else []
    message = (
        "请选择要复用的服务"
        if available
        else "同目录服务尚未就绪或检测不完整，已暂停启动。"
    )
    label(header, tr(message), 13, INK, 600, 1, True)
    button(header, tr("关联进程管理"), lambda: show_related(w, n, j), "link")
    controls = frame(strip, gap=8)

    def start(row=None):
        if (
            n.active
            and n.generation == generation
            and j in n.jobs
            and manager.can_start(n, j)
            and not j.recovery
        ):
            w.start_job(n, j, reuse=row)
            w.render()

    if available:
        services = QComboBox()
        services.setObjectName("relatedServices")
        services.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
        )
        services.setMinimumContentsLength(12)
        for row in available:
            services.addItem(
                tr("端口 {0}").format(row["port"])
                + "    ·    PID "
                + str(row["pid"])
                + "    ·    "
                + (
                    row.get("origin")
                    if row.get("origin") not in (None, "", "unknown")
                    else "-"
                )
            )
        controls.addWidget(services, 1)
        button(
            controls,
            tr("复用"),
            lambda: start(available[services.currentIndex()]),
            "primary",
        )
    else:
        controls.addStretch()
    button(controls, tr("重新检测"), lambda: start(), "", "refresh")


def show_detail(manager, n, j):
    box = manager.detail
    w = manager.w
    b = j.board
    ready = j.state == "运行中" and j.worker
    editable = manager.can_start(n, j) and not j.recovery
    mode = runtime_for(j)
    header = frame(box, gap=8)
    label(header, "").setPixmap(icon("folder", BLUE).pixmap(19, 19))
    FittedName(label(header, b.name, 16, INK, 650, 1), b.name)
    if editable:
        button(header, tr("编辑任务"), lambda: w.edit_task(n, j), "link", "edit")
    elif j.recovery:
        button(
            header,
            tr("停止后台服务"),
            lambda: manager.batch(False, [(n, j)]),
            "stop",
            "pause",
            color=RED,
        )
    if b.mode == "launch":
        save = button(header, tr("归档到本地") if manager.wide else "",
            lambda:w.archive_experiments([(n,j)]),"link","archive", tr("归档到本地"))
        save.setEnabled(n.active)
        native = button(
            header,
            tr("打开内置看板"),
            lambda: manager.s.select(n, j),
            "",
            "chart",
            color=BLUE,
        )
        native.setObjectName("nativeBoard")
        native.setEnabled(bool(ready))
    browser = button(
        header, tr("打开 TensorBoard"), lambda: manager.open(j), "primary", "open"
    )
    browser.setEnabled(bool(ready))
    browser.setAccessibleName(
        tr("在本地浏览器打开")
        if w.preferences.value("train/browser", "system") != "internal"
        else tr("在软件内打开")
    )
    line(box)
    if j.error:
        error = frame(box, "instanceError", pad=(12, 3, 6, 3), gap=6)
        error.parentWidget().setStyleSheet(
            "QFrame#instanceError{background:rgba(239,81,92,0.09);border-radius:8px;}"
        )
        label(error, summary(j.error), 13, RED, 500, 1, True)
        button(
            error,
            tr("错误详情"),
            lambda: error_dialog(w, b.name, j.error),
            "link",
            "log",
        )
    if b.mode == "launch":
        value_row(box, "日志目录", b.logdir, "复制日志目录")
    else:
        value_row(box, "服务器", n.server.display, "复制服务器地址")
    if editable and getattr(j, "candidates", None):
        show_candidates(manager, n, j, box)
    if ready:
        value_row(
            box, "本地访问", j.worker.cfg.url, "复制本地地址", lambda: manager.open(j)
        )
    if mode != "forward":
        caption = frame(box, gap=8)
        label(caption, tr("启动方式"), 13, INK, 600)
        switchable = manager.switchable(n, j)
        if switchable and not editable:
            label(caption, tr("切换时会先确认重启"), 12, GRAY)
        caption.addStretch()
        info = j.recovery or getattr(j.worker, "managed", None) or {}
        pid = info.get("pid") or getattr(j.worker, "pid", None)
        if pid:
            label(caption, f"PID  {pid}", 12, TEAL, 600)
        row = frame(box, gap=10, stretch=1)
        row.parentWidget().setMaximumHeight(60 if manager.s.compact else 114)
        for value in ("tmux", "direct"):
            option = ModeButton(
                value, mode == value, bool(switchable), manager.s.compact
            )
            option.clicked.connect(
                lambda checked=False, value=value: manager.change_runtime(n, j, value)
            )
            row.addWidget(option, 1)
        if manager.s.compact:
            label(box, mode_hint(mode), 12, GRAY, wrap=True)
    else:
        detail = frame(box, "settingGroup", True, 14, 6, 1)
        status = frame(detail)
        label(status, tr("仅转发现有 TensorBoard"), 14, INK, 600, 1)
        if getattr(j.worker, "reused", None):
            label(status, f"PID  {j.worker.pid}", 12, TEAL, 600)
        label(detail, mode_hint(mode), 13, GRAY, wrap=True)
