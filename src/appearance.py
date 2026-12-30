"""Local desktop rendering. Only decoded images cross the worker/UI boundary."""

import math
import os
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from PySide6.QtCore import (
    QBuffer,
    QByteArray,
    QEvent,
    QIODevice,
    QRectF,
    QSettings,
    QSize,
    Qt,
    QTimer,
    Signal,
)
from PySide6.QtGui import (
    QColor,
    QImage,
    QImageReader,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QRadialGradient,
    QSurface,
)
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QFileDialog,
    QSlider,
    QWidget,
)

import visual as ui
from i18n import tr

PAPERS = {"off": "关闭", "aurora": "极光", "tide": "潮汐", "file": "本地壁纸"}
LIMIT = 32 * 1024 * 1024


def graphics_setup(prefs, env, argv, platform):
    """Before QApplication. Keep command-line recovery and explicit Qt overrides."""
    if (
        "--safe-graphics" in argv
        or not prefs.value("ui/gpu", False, type=bool)
        or prefs.value("ui/gpuPending", False, type=bool)
        or env.get("QT_QPA_PLATFORM", "").split(":")[0]
        in ("minimal", "offscreen", "vnc")
        or env.get("QT_WIDGETS_RHI", "1") != "1"
    ):
        return ""
    default = {"win32": "d3d11", "darwin": "metal"}.get(platform, "opengl")
    env["QT_WIDGETS_RHI"] = "1"
    return env.setdefault("QT_WIDGETS_RHI_BACKEND", default)


def bootstrap(home):
    from lab.storage import current

    try:
        prefs = QSettings(
            str(current(home) / "archive/profiles/preferences.ini"), QSettings.IniFormat
        )
        return graphics_setup(prefs, os.environ, sys.argv, sys.platform)
    except (OSError, ValueError):
        return ""


def protect_startup(prefs, backend):
    """If a new driver exits during first paint, leave the next launch in compatibility mode."""
    if backend:
        prefs.setValue("ui/gpuPending", True)
        prefs.sync()
    elif prefs.value("ui/gpuPending", False, type=bool):
        prefs.remove("ui/gpuPending")
        prefs.setValue("ui/gpu", False)
        prefs.setValue("ui/gpuRecovery", True)


def finish_startup(prefs):
    if prefs.contains("ui/gpuPending"):
        prefs.remove("ui/gpuPending")
        prefs.sync()


class FrameStream:
    """Single-pass decoder on one worker. No frame list and no open user file while playing."""

    def __init__(self, source):
        path = Path(source)
        if (
            str(source).startswith(("//", "\\\\"))
            or not path.is_absolute()
            or path.suffix.lower() not in {".gif", ".webp", ".png", ".jpg", ".jpeg"}
        ):
            raise ValueError("请选择本地 GIF、WebP、PNG 或 JPEG 图片")
        if not path.is_file():
            raise ValueError("无法读取壁纸，请重新选择文件")
        if path.stat().st_size > LIMIT:
            raise ValueError("壁纸不能超过 32 MiB")
        with path.open("rb") as f:
            raw = f.read(LIMIT + 1)
        if len(raw) > LIMIT:
            raise ValueError("壁纸不能超过 32 MiB")
        self.raw = QByteArray(raw)
        self.reset()

    def reset(self):
        self.reader = None
        self.buffer = QBuffer(self.raw)
        self.buffer.open(QIODevice.OpenModeFlag.ReadOnly)
        self.reader = r = QImageReader(self.buffer)
        if bytes(r.format()) not in {b"gif", b"webp", b"jpeg", b"png"}:
            raise ValueError("壁纸格式无效或已损坏")
        size = r.size()
        if (
            size.isEmpty()
            or max(size.width(), size.height()) > 6144
            or size.width() * size.height() > 9_000_000
        ):
            raise ValueError("壁纸尺寸无效或超过 900 万像素")
        if size.width() * size.height() > 2_100_000:
            r.setScaledSize(size.scaled(QSize(2048, 1536), Qt.KeepAspectRatio))
        r.setAutoTransform(True)
        self.count = 0

    def next(self):
        if self.count and not self.reader.canRead():
            self.reset()
        image = self.reader.read()
        if image.isNull():
            raise ValueError("壁纸格式无效或已损坏")
        self.count += 1
        animated = self.reader.supportsAnimation() and (
            self.count > 1 or self.reader.canRead()
        )
        delay = max(50, min(10000, self.reader.nextImageDelay())) if animated else 0
        return image, delay


def read_frame(source):
    stream = source if isinstance(source, FrameStream) else FrameStream(source)
    image, delay = stream.next()
    return stream if delay else None, image, delay


def gradient(kind):
    """An overscanned canvas is generated once and panned on the UI thread."""
    img = QImage(1536, 960, QImage.Format.Format_RGB32)
    sea = kind == "tide"
    painter = QPainter(img)
    try:
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        base = QLinearGradient(0, 0, 1380, 870)
        for i, col in enumerate(
            ("#15609a", "#3dcac1", "#c5f8d7")
            if sea
            else ("#364194", "#8f71e4", "#e295ac")
        ):
            base.setColorAt(i * 0.5, QColor(col))
        painter.fillRect(img.rect(), base)
        for x, y, r, c in (
            (1360, 105, 790, "#ffdda0" if sea else "#ffb794"),
            (70, 105, 900, "#77efff"),
            (480, 875, 760, "#098286" if sea else "#4167e6"),
        ):
            haze = QRadialGradient(x, y, r)
            haze.setColorAt(0, QColor(c))
            haze.setColorAt(1, QColor("transparent"))
            painter.fillRect(img.rect(), haze)
        for i in range(32):
            layer = QPainterPath()
            layer.moveTo(-40, 560 + 12 * i)
            layer.cubicTo(490, 60 + 15 * i, 705, 1280 - 10 * i, 1630, 50 + 17 * i)
            painter.setPen(QPen(QColor(241, 255, 255, 92 if i % 5 == 0 else 52), 1.8))
            painter.drawPath(layer)
        painter.setPen(Qt.NoPen)
        for i in range(3):
            path = QPainterPath()
            path.moveTo(-2, 720 + i * 68)
            path.cubicTo(510, 270 + i * 80, 875, 1290 - i * 88, 1550, 285 + i * 112)
            path.lineTo(1550, 970)
            path.lineTo(-2, 970)
            path.closeSubpath()
            painter.fillPath(path, QColor(219, 253, 255, 65))
    finally:
        painter.end()
    return img


def draw(painter, rect, image, phase):
    fraction = 0.81 if phase is not None else 1.0
    zoom = max(rect.width() / image.width(), rect.height() / image.height()) / fraction
    w, h = rect.width() / zoom, rect.height() / zoom
    dx, dy = (
        (0.5 + 0.48 * math.sin(phase), 0.5 + 0.48 * math.cos(phase * 1.3))
        if phase is not None
        else (0.5, 0.5)
    )
    painter.drawImage(
        QRectF(rect),
        image,
        QRectF((image.width() - w) * dx, (image.height() - h) * dy, w, h),
    )


class Wallpaper(QWidget):
    changed = Signal()
    frameReady = Signal()

    def __init__(self, w):
        super().__init__(w)
        self.prefs = w.preferences
        self.kind = "off"
        self.strength = 45
        self.issue = ""
        self.image = QImage()
        self.stream = self.pool = self.future = None
        self.request = ""
        self.retiring = None
        self.release_timer = QTimer(self)
        self.release_timer.setSingleShot(True)
        self.release_timer.timeout.connect(self.stop_pool)
        self.delay = 0
        self.phase = None
        self.disposed = False
        self.tick = QTimer(self)
        self.tick.setSingleShot(True)
        self.tick.timeout.connect(self.advance)
        self.poll = QTimer(self)
        self.poll.setInterval(17)
        self.poll.timeout.connect(self.collect)
        w.installEventFilter(self)
        self.reset()

    def reset(self):
        try:
            self.strength = min(
                90, max(10, int(self.prefs.value("ui/paperStrength", 45)))
            )
        except (ValueError, TypeError):
            self.strength = 45
        style = self.prefs.value("ui/paper", "off")
        if style == "file":
            self.load_file(self.prefs.value("ui/paperFile", ""))
        else:
            self.choose(style if style in ("aurora", "tide") else "off", False)

    def visible_now(self):
        return (
            not self.disposed and self.isVisible() and not self.window().isMinimized()
        )

    def eventFilter(self, obj, event):
        if event.type() in (
            QEvent.Type.WindowStateChange,
            QEvent.Type.WindowActivate,
            QEvent.Type.WindowDeactivate,
        ):
            self.schedule()
        return False

    def hideEvent(self, event):
        self.tick.stop()
        super().hideEvent(event)

    def showEvent(self, event):
        super().showEvent(event)
        self.schedule()

    def schedule(self):
        if self.delay and self.visible_now() and self.future is None:
            delay = self.delay
            if (
                self.window().isActiveWindow() is False
                and QApplication.activeModalWidget() is None
            ):
                delay = max(delay, 500)
            self.tick.start(delay)
        else:
            self.tick.stop()

    def cancel(self):
        self.tick.stop()
        self.poll.stop()
        if self.future is not None:
            # Cancellation cannot interrupt a file already being decoded. Keep
            # the worker serial until it finishes, never publish its old frame.
            if not self.future.cancel() and not self.future.done():
                self.retiring = self.future
        self.request = ""
        self.future = None

    def stop_pool(self):
        self.release_timer.stop()
        if self.future is not None:
            return
        if not self.disposed and self.retiring is not None and not self.retiring.done():
            self.release_timer.start(160)
            return
        self.retiring = None
        if self.pool:
            self.pool.shutdown(wait=False, cancel_futures=True)
            self.pool = None

    def dispose(self):
        self.disposed = True
        self.cancel()
        self.stop_pool()
        self.stream = None
        self.image = QImage()

    def choose(self, kind, save=True):
        if kind == "file":
            self.load_file(self.prefs.value("ui/paperFile", ""))
            return
        self.cancel()
        self.stop_pool()
        self.kind = kind
        self.issue = ""
        self.stream = None
        self.image = gradient(kind) if kind != "off" else QImage()
        self.phase = 0 if kind != "off" else None
        self.delay = 90 if kind != "off" else 0
        if save:
            self.prefs.setValue("ui/paper", kind)
        self.apply_style()
        self.schedule()
        self.changed.emit()

    def change_strength(self, value):
        self.strength = value
        self.prefs.setValue("ui/paperStrength", value)
        self.update()

    def remove(self):
        self.prefs.remove("ui/paperFile")
        if self.kind == "file" or self.request:
            self.choose("off")
        else:
            self.issue = ""
            self.changed.emit()

    def apply_style(self):
        sheet = ""
        if self.kind != "off":
            rgb = "25,36,56" if ui.DARK else "255,255,255"
            sheet = (
                f"QFrame#sidebar, QFrame#bar {{ background:rgba({rgb},210); }}"
                f"QFrame#card {{ background:rgba({rgb},207); }}"
                f"QFrame#entry {{ background:rgba({rgb},132); }}"
                "QTreeWidget#connections {background:transparent;}"
            )
        if sheet != self.styleSheet():
            self.setStyleSheet(sheet)
        self.update()

    def load_file(self, path):
        self.cancel()
        self.issue = ""
        self.request = str(path)
        self.decode(self.request)
        self.changed.emit()

    def decode(self, source):
        self.release_timer.stop()
        if self.pool is None:
            self.pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="ra-paper")
        self.future = self.pool.submit(read_frame, source)
        self.poll.start()

    def collect(self):
        if self.future is None or not self.future.done():
            return
        self.poll.stop()
        self.retiring = None  # The single worker has passed all superseded frames.
        requested, self.request = self.request, ""
        future, self.future = self.future, None
        try:
            self.stream, self.image, self.delay = future.result()
        except (OSError, ValueError, RuntimeError, MemoryError) as exc:
            self.issue = (
                str(exc) if type(exc) is ValueError else "无法读取壁纸，请重新选择文件"
            )
            if not requested:
                self.stream = None
                self.delay = 0
            if not self.stream:
                self.stop_pool()
            self.schedule()
            self.changed.emit()
            return
        self.phase = None
        if requested:
            self.kind = "file"
            self.prefs.setValue("ui/paperFile", requested)
            self.prefs.setValue("ui/paper", "file")
            self.apply_style()
            self.changed.emit()
        if self.stream is None:
            self.stop_pool()
        self.frameReady.emit()
        self.update()
        self.schedule()

    def advance(self):
        if not self.visible_now() or self.future is not None:
            return
        if self.stream:
            self.decode(self.stream)
        elif self.phase is not None:
            self.phase = (self.phase + 0.023) % (20 * math.pi)
            self.frameReady.emit()
            self.update()
            self.schedule()

    def paintEvent(self, event):
        if self.image.isNull():
            return super().paintEvent(event)
        painter = QPainter(self)
        try:
            painter.setOpacity(self.strength / 100 * (0.58 if not ui.DARK else 0.40))
            draw(painter, self.rect(), self.image, self.phase)
        finally:
            painter.end()


class Sample(QWidget):
    def __init__(self, paper):
        super().__init__()
        self.paper = paper
        self.setFixedSize(111, 68)
        paper.frameReady.connect(self.update)
        paper.changed.connect(self.update)

    def paintEvent(self, event):
        p = QPainter(self)
        try:
            p.setRenderHint(QPainter.Antialiasing)
            clip = QPainterPath()
            clip.addRoundedRect(QRectF(self.rect()), 9, 9)
            p.setClipPath(clip)
            p.fillRect(self.rect(), QColor("#283955" if ui.DARK else "#DEE6F8"))
            if not self.paper.image.isNull():
                p.setRenderHint(QPainter.SmoothPixmapTransform)
                p.setOpacity(0.4 + self.paper.strength / 160)
                draw(p, self.rect(), self.paper.image, self.paper.phase)
            p.setOpacity(1.0)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(255, 255, 255, 210))
            p.drawRoundedRect(QRectF(7, 8, 23, 52), 4, 4)
            p.drawRoundedRect(QRectF(36, 8, 68, 11), 3, 3)
            p.drawRoundedRect(QRectF(36, 24, 31, 22), 4, 4)
            p.drawRoundedRect(QRectF(73, 24, 31, 22), 4, 4)
            p.setBrush(QColor(ui.BLUE))
            p.drawRoundedRect(QRectF(11, 14, 15, 5), 2, 2)
        finally:
            p.end()


def appearance_panel(dialog, box):
    w = dialog.w
    prefs = w.preferences
    canvas = w.paper
    section = ui.frame(box, "settingGroup", True, 13, 7)
    line = ui.frame(section)
    gpu = QCheckBox(tr("GPU 渲染"))
    gpu.setObjectName("ui/gpu")
    gpu.setChecked(prefs.value("ui/gpu", False, type=bool))
    line.addWidget(gpu)
    line.addStretch()
    state = ui.label(line, "", 12, ui.BLUE, 550)
    handle = w.windowHandle()
    api = getattr(QApplication.instance(), "graphics_backend", "")
    active = {
        "d3d11": QSurface.SurfaceType.Direct3DSurface,
        "metal": QSurface.SurfaceType.MetalSurface,
        "opengl": QSurface.SurfaceType.OpenGLSurface,
    }
    enabled = bool(api and handle and handle.surfaceType() == active.get(api))

    def describe():
        if prefs.value("ui/gpuRecovery", False, type=bool):
            state.setText(tr("已自动恢复兼容模式"))
        elif gpu.isChecked() != bool(api):
            state.setText(tr("重启后生效"))
        elif enabled:
            state.setText(
                {"d3d11": "Direct3D 11", "metal": "Metal", "opengl": "OpenGL"}.get(
                    api, api
                )
            )
        else:
            state.setText(tr("兼容模式"))

    def change(value):
        prefs.remove("ui/gpuRecovery")
        prefs.setValue("ui/gpu", value)
        describe()

    describe()
    gpu.toggled.connect(change)
    ui.label(
        section,
        tr("加速窗口图层合成。更改后重启软件生效，显示异常时可关闭。"),
        12,
        ui.GRAY,
        wrap=True,
    )
    ui.line(section)
    top = ui.frame(section, gap=14)
    top.addWidget(Sample(canvas))
    group = ui.frame(top, vertical=True, gap=6, stretch=1)
    h = ui.frame(group)
    ui.label(h, tr("动态壁纸"), 14, ui.INK, 600, 1)
    kind = QComboBox()
    kind.setObjectName("wallpaperKind")
    for key, name in PAPERS.items():
        kind.addItem(tr(name), key)
    h.addWidget(kind)
    strength = ui.frame(group)
    ui.label(strength, tr("强度"), 12, ui.GRAY)
    slider = QSlider(Qt.Horizontal)
    slider.setObjectName("wallpaperStrength")
    slider.setRange(10, 90)
    slider.setValue(canvas.strength)
    strength.addWidget(slider, 1)
    percent = ui.label(strength, str(canvas.strength) + "%", 12, ui.BLUE, 550)
    percent.setMinimumWidth(38)

    def adjust(value):
        canvas.change_strength(value)
        percent.setText(f"{value}%")
        top.itemAt(0).widget().update()

    slider.valueChanged.connect(adjust)
    row = ui.frame(section)
    info = ui.label(row, "", 12, ui.GRAY, 400, 1, True)

    def browse():
        file, _ = QFileDialog.getOpenFileName(
            dialog,
            tr("添加壁纸"),
            "",
            "GIF / WebP / PNG / JPEG (*.gif *.webp *.jpg *.jpeg *.png)",
        )
        if file:
            canvas.load_file(file)
        else:
            refresh()

    def select(_):
        if kind.currentData() == "file" and not prefs.value("ui/paperFile", ""):
            browse()
        else:
            canvas.choose(kind.currentData())

    add = ui.button(row, tr("添加壁纸"), browse, "", "add")
    add.setObjectName("wallpaperFile")
    remove = ui.button(row, tr("移除"), canvas.remove, "link")
    remove.setObjectName("wallpaperRemove")
    error = ui.label(section, "", 12, ui.RED, 400, wrap=True)

    def refresh():
        path = prefs.value("ui/paperFile", "")
        kind.blockSignals(True)
        kind.setCurrentIndex(kind.findData(canvas.kind))
        kind.blockSignals(False)
        slider.setEnabled(canvas.kind != "off")
        add.setEnabled(not canvas.request)
        remove.setVisible(bool(path))
        add.setText(tr("更换壁纸" if path else "添加壁纸"))
        name = Path(str(path)).name
        if len(name) > 31:
            name = name[:17] + "…" + name[-11:]
        info.setText(
            tr("正在读取壁纸…")
            if canvas.request
            else name or tr("支持 GIF、WebP 动画及静态图片。")
        )
        error.setText(tr(canvas.issue))
        error.setVisible(bool(canvas.issue))

    kind.currentIndexChanged.connect(select)
    # Connect to the dialog's QObject so that repeated opens do not retain past controls.
    dialog.refresh_wallpaper = refresh
    canvas.changed.connect(dialog.wallpaper_changed)
    refresh()
