"""Installation data roots, opt-in session startup, and the notification area."""

from i18n import tr

import os
import sys
from pathlib import Path

from PySide6.QtCore import QSettings, Qt
from PySide6.QtGui import QIcon, QColor, QPainter, QPen
from PySide6.QtWidgets import QMenu, QSystemTrayIcon
from visual import icon, RED, TEAL


def data_root():
    if not getattr(sys, "frozen", False):
        return Path(__file__).resolve().parent.parent
    exe = Path(sys.executable).resolve()
    image = os.environ.get("APPIMAGE") if os.environ.get("APPDIR") else None
    folder = Path(image).parent if image else exe.parent
    if (folder / "portable.flag").is_file() or (
        not image and not (folder / "installed.flag").is_file()
    ):
        return folder
    if sys.platform == "win32":
        return Path(os.environ["LOCALAPPDATA"]) / "RemoteAnything"
    return (
        Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local/share"))
        / "RemoteAnything"
    )


def autorun(enable=None):
    path = Path(sys.executable).resolve()
    if sys.platform == "win32":
        run = QSettings(
            r"HKEY_CURRENT_USER\Software\Microsoft\Windows\CurrentVersion\Run",
            QSettings.NativeFormat,
        )
        cmd = f'"{path}" --tray'
        if enable is not None:
            if enable:
                run.setValue("RemoteAnything", cmd)
            elif run.value("RemoteAnything") == cmd:
                run.remove("RemoteAnything")
            run.sync()
            if run.status() != QSettings.NoError:
                raise OSError(tr("无法更新当前用户的启动设置"))
        return run.value("RemoteAnything") == cmd
    path = (
        os.environ.get("APPIMAGE", str(path)) if os.environ.get("APPDIR") else str(path)
    )
    entry = (
        Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config"))
        / "autostart/RemoteAnything.desktop"
    )
    command = (
        path.replace("\\", "\\\\")
        .replace('"', '\\"')
        .replace("%", "%%")
        .replace("$", "\\$")
        .replace(chr(96), "\\" + chr(96))
    )
    text = f'[Desktop Entry]\nType=Application\nName=RemoteAnything\nExec="{command}" --tray\n'
    matches = entry.exists() and entry.read_text() == text
    if enable is True:
        entry.parent.mkdir(parents=True, exist_ok=True)
        entry.write_text(text)
        return True
    if enable is False and matches:
        entry.unlink()
        return False
    return matches


def connection_icon(base, corner="br"):
    image = QIcon()
    for size in (16, 22, 24, 32, 48, 64, 128, 256):
        pix = base.pixmap(size, size)
        if pix.isNull():
            continue
        with QPainter(pix) as painter:
            painter.setRenderHint(QPainter.Antialiasing)
            painter.setPen(QPen(Qt.white, max(1, size / 24)))
            painter.setBrush(QColor("#EF334E"))
            painter.drawEllipse(
                round(size * (0.05 if corner in ("tl", "bl") else 0.60)),
                round(size * (0.05 if corner in ("tl", "tr") else 0.60)),
                round(size * 0.35),
                round(size * 0.35),
            )
        image.addPixmap(pix)
    return image


class Tray(QSystemTrayIcon):
    def __init__(self, w):
        super().__init__(w.windowIcon(), w)
        self.w = w
        self.menu = QMenu(w)
        self.menu.addAction(w.windowIcon(), "RemoteAnything").setEnabled(False)
        self.menu.addSeparator()
        self.menu.addAction(icon("server"), tr("打开主界面"), self.restore)
        self.status = self.menu.addAction(icon("dot", TEAL), tr("服务运行中"))
        self.status.setEnabled(False)
        self.menu.addAction(icon("settings"), tr("设置"), self.settings)
        self.menu.addSeparator()
        self.menu.addAction(icon("power", RED), tr("退出程序"), w.exit_app)
        self.setContextMenu(self.menu)
        self.menu.aboutToShow.connect(self.refresh)
        self.activated.connect(self.activate)
        self.messageClicked.connect(self.open_notifications)
        self.refresh()
        self.show()

    def activate(self, reason):
        if reason in (QSystemTrayIcon.Trigger, QSystemTrayIcon.DoubleClick):
            self.restore()

    def settings(self):
        from preferences import settings

        self.restore()
        settings(self.w)

    def refresh(self):
        text = tr("服务运行中  ·  {0} 台在线").format(
            sum((n.active for n in self.w.nodes))
        )
        self.status.setText(text)
        connecting = sum(n.state == "连接中" and not n.recover for n in self.w.nodes)
        retries = sum(
            n.state == "重连中" or (n.state == "连接中" and n.recover)
            for n in self.w.nodes
        )
        boards = sum(j.state == "运行中" for n in self.w.nodes for j in n.jobs)
        self.setToolTip(
            "RemoteAnything  ·  "
            + text
            + "\n"
            + tr("连接中 {0}  ·  重连中 {1}  ·  TensorBoard {2}").format(
                connecting, retries, boards
            )
        )

    def restore(self):
        self.w.restore_window()

    def open_notifications(self):
        if self.w.closing:
            return
        self.restore()
        self.w.notice.open_system_message()

    def park(self):
        if not self.isSystemTrayAvailable():
            self.w.showMinimized()
            return
        self.refresh()
        if self.w.notice:
            self.w.notice.hide()
        self.w.hide()
