"""Location, capacity and migration controls shared by server profiles and experiments."""

from pathlib import Path
import shutil
from PySide6.QtCore import QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QLineEdit, QProgressBar, QFileDialog, QMessageBox

from i18n import tr
from visual import INK, GRAY, TEAL, button, frame, label, line
from .storage import PENDING, plan
from .archive import read_json, occupied


def size(n):
    if n is None:
        return "—"
    for unit in ("B", "KiB", "MiB", "GiB", "TiB"):
        if abs(n) < 1024 or unit == "TiB":
            return f"{n:.2f} {unit}" if unit != "B" else f"{n} B"
        n /= 1024


def open_folder(folder):
    try:
        folder.mkdir(parents=True, exist_ok=True)
    except OSError as e:
        QMessageBox.warning(None, "RemoteAnything", str(e))
        return
    QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder)))


def storage_settings(dlg, box, spin):
    w = dlg.w
    home = w.data_home
    pending = w.pointer_home / PENDING
    title = frame(box)
    label(title, tr("统一数据根目录"), 15, INK, 650, 1)
    button(title, tr("打开目录"), lambda: open_folder(home), "link", "folder")
    path = QLineEdit(str(home))
    path.setReadOnly(True)
    path.setAccessibleName(tr("统一数据根目录"))
    box.addWidget(path)
    row = frame(box)
    status = label(row, "", 12, GRAY, stretch=1, wrap=True)

    def refresh():
        try:
            destination = read_json(pending)["target"] if pending.exists() else ""
        except (OSError, ValueError, KeyError):
            destination = "?"
        status.setText(
            tr("下次启动迁移至 {0}").format(destination)
            if destination
            else tr("迁移时先复制并校验，保留原目录。")
        )
        cancel.setVisible(bool(destination))

    def change():
        chosen = QFileDialog.getExistingDirectory(
            dlg, tr("请选择一个空目录"), str(home.parent)
        )
        if not chosen:
            return
        if not w.ask(
            tr(
                "下次启动时复制服务器配置、凭据库、会话日志、采样记录和实验归档。请使用仅自己可访问的本机目录。"
            )
            + "\n\n"
            + chosen
        ):
            return
        try:
            plan(w.pointer_home, home, chosen)
        except (OSError, ValueError) as exc:
            QMessageBox.warning(dlg, tr("存储管理"), tr(str(exc)))
        refresh()

    def undo():
        pending.unlink(missing_ok=True)
        refresh()

    cancel = button(row, tr("取消迁移"), undo, "link")
    button(row, tr("迁移数据"), change, "", "files")
    refresh()
    line(box)
    spin(box, "lab/quota", "实验归档容量上限", 100, 99999, "GiB")
    label(box, tr("达到上限时暂停写入，已有归档不会自动删除。"), 12, GRAY, wrap=True)
    sizes = []
    row = frame(box)
    free = label(row, tr("本机硬盘"), 13, INK, 600, 1)
    folders = [
        ("实验归档", home / "tensorboard"),
        ("服务器采样", Path(w.ops.config["folder"])),
        ("运行日志", w.journals.folder),
        ("配置与存档", home / "archive"),
        ("导出文件", home / "exports"),
        ("文件预览", home / "cache"),
    ]

    def measure():
        disk = shutil.disk_usage(home)
        return disk.free, [occupied(p) for _, p in folders]

    def show(result):
        remaining, values = result
        free.setText(tr("当前磁盘可用 {0}").format(size(remaining)))
        for (amount, bar), value in zip(sizes, values):
            amount.setText(size(value))
            bar.setValue(round(1000 * value / max(1, sum(values))))

    def scan():
        w.ops.submit(
            ("storage", id(dlg)),
            measure,
            show,
            lambda msg: free.setText(tr(msg)),
            owner=dlg,
        )

    button(row, tr("刷新"), scan, "link", "refresh")
    titles = []
    for name, folder in folders:
        row = frame(box)
        titles.append(label(row, tr(name), 13, INK, 500))
        bar = QProgressBar()
        bar.setTextVisible(False)
        bar.setRange(0, 1000)
        bar.setValue(0)
        bar.setFixedHeight(6)
        row.addWidget(bar, 2)
        amount = label(row, "—", 12, TEAL)
        amount.setMinimumWidth(88)
        button(
            row, "", lambda p=folder: open_folder(p), "icon", "folder", tr("打开目录")
        )
        sizes.append((amount, bar))
    label_width = max(title.sizeHint().width() for title in titles)
    for title in titles:
        title.setFixedWidth(label_width)
    links = frame(box)
    button(links, tr("采样与存储"), lambda: dlg.jump("采样与存储"), "link", "controls")
    button(links, tr("日志管理"), lambda: dlg.jump("日志管理"), "link", "log")
    button(links, tr("存档管理"), lambda: dlg.jump("存档管理"), "link", "archive")
    links.addStretch()
    box.addStretch()
    # Only traverse directories if the user actually opens this settings page.
    index = dlg.list.count() - 1
    dlg.list.currentRowChanged.connect(lambda i: scan() if i == index else None)
