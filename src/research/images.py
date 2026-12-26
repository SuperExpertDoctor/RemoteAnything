"""Bounded remote raster loading and a shared image-space transform for A/B review."""

import math
import posixpath
import stat

from PySide6.QtCore import QBuffer, QIODevice, QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QImage, QImageReader, QPainter, QPen
from PySide6.QtWidgets import QWidget

from files import sftp
from path_completion import remote_path

from .client import t

RASTERS = {
    ".jpg": b"jpeg",
    ".jpeg": b"jpeg",
    ".png": b"png",
    ".bmp": b"bmp",
    ".webp": b"webp",
}
MAX_IMAGE_BYTES = 24 * 1024**2


def decode(data, suffix):
    buffer = QBuffer()
    buffer.setData(data)
    buffer.open(QIODevice.ReadOnly)
    reader = QImageReader(buffer, RASTERS[suffix])
    reader.setAutoDetectImageFormat(False)
    size = reader.size()
    if (
        not size.isValid()
        or size.width() * size.height() > 16_000_000
        or max(size.width(), size.height()) > 16384
    ):
        raise ValueError(
            t("图片损坏或超过 1600 万像素。", "Invalid image or over 16 MP.")
        )
    image = reader.read()
    if image.isNull():
        raise ValueError(reader.errorString())
    return image


def read_image(transport, path, cancel):
    suffix = posixpath.splitext(path)[1].lower()
    if suffix not in RASTERS:
        raise ValueError(
            t(
                "请选择 PNG、JPG、BMP 或 WebP 图片。",
                "Select a PNG, JPG, BMP or WebP image.",
            )
        )
    name = remote_path(path, "")
    with sftp(transport) as client:
        info = client.lstat(name)
        if not stat.S_ISREG(info.st_mode) or not 0 < info.st_size <= MAX_IMAGE_BYTES:
            raise ValueError(
                t(
                    "请使用 24 MiB 以内的普通图片文件。",
                    "Select a regular image file up to 24 MiB.",
                )
            )
        data = bytearray()
        with client.open(name, "rb") as stream:
            while len(data) < info.st_size:
                if cancel.is_set():
                    raise InterruptedError()
                block = stream.read(min(info.st_size - len(data), 128 * 1024))
                if not block:
                    raise OSError(t("图片读取不完整。", "Image download incomplete."))
                data.extend(block)
    return decode(bytes(data), suffix)


def projection(points):
    """Orthographic X/Y projection, coloured by relative Z height."""
    image = QImage(1000, 750, QImage.Format_RGB32)
    image.fill(QColor("#122235"))
    x, y, z = zip(*points)
    xmin, xmax, ymin, ymax, zmin, zmax = min(x), max(x), min(y), max(y), min(z), max(z)
    scale = min(940 / max(xmax - xmin, 1e-30), 690 / max(ymax - ymin, 1e-30))
    painter = QPainter(image)
    painter.setRenderHint(QPainter.Antialiasing)
    for a, b, c in sorted(points, key=lambda p: p[2]):
        hue = 0.6 - 0.5 * (c - zmin) / max(zmax - zmin, 1e-30)
        painter.setPen(QPen(QColor.fromHsvF(hue, 0.8, 1.0), 3.0))
        painter.drawPoint(
            QPointF(
                500 + (a - (xmin + xmax) / 2) * scale,
                375 - (b - (ymin + ymax) / 2) * scale,
            )
        )
    painter.end()
    return image


class Comparison(QWidget):
    status = Signal(str)

    def __init__(self):
        super().__init__()
        self.setMinimumSize(240, 180)
        self.setMouseTracking(True)
        self.images = []
        self.swipe = False
        self.split = 0.5
        self.drag = None
        self.zoom = 1.0
        self.pan = QPointF()

    def load(self, images):
        self.images = images
        self.reset()

    def reset(self):
        self.zoom = 1.0
        self.pan = QPointF()
        self.drag = None
        self.update()

    def pane(self):
        return self.width() / (2 if len(self.images) == 2 and not self.swipe else 1)

    def scale(self):
        return self.zoom * min(
            self.pane() / max(i.width() for i in self.images),
            self.height() / max(i.height() for i in self.images),
        )

    def position(self, point):
        return QPointF(
            point.x() % self.pane() - self.pane() / 2, point.y() - self.height() / 2
        )

    def change_zoom(self, ratio, point=None):
        if point is None:
            point = QPointF()
        target = max(0.25, min(self.zoom * ratio, 128.0))
        self.pan = point - (point - self.pan) * (target / self.zoom)
        self.zoom = target
        self.update()

    def wheelEvent(self, event):
        self.change_zoom(
            math.pow(1.2, event.angleDelta().y() / 120), self.position(event.position())
        )
        event.accept()

    def mousePressEvent(self, event):
        self.drag = event.position()
        self.setCursor(Qt.ClosedHandCursor)

    def mouseReleaseEvent(self, event):
        self.drag = None
        self.unsetCursor()

    def mouseMoveEvent(self, event):
        if not self.images:
            return
        if self.drag is not None:
            self.pan += event.position() - self.drag
            self.drag = event.position()
            self.update()
        delta = (self.position(event.position()) - self.pan) / self.scale()
        result = []
        for name, image in zip(("A", "B"), self.images):
            x, y = (
                math.floor(image.width() / 2 + delta.x()),
                math.floor(image.height() / 2 + delta.y()),
            )
            if image.valid(x, y):
                result.append(f"{name} ({x}, {y})  {image.pixelColor(x, y).name()}")
        self.status.emit(f"{self.scale() * 100:.1f}%   " + "    ".join(result))

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor("#142235"))
        if not self.images:
            painter.setPen(QColor("#EDF2FF"))
            painter.drawText(
                self.rect(),
                Qt.AlignCenter,
                t("加载一张或两张远端图片", "Load one or two remote images"),
            )
            painter.end()
            return
        scale = self.scale()
        w, h, split = self.pane(), self.height(), self.width() * self.split
        for i, image in enumerate(self.images):
            x = 0 if self.swipe else w * i
            clip = QRectF(x, 0, w, h)
            if self.swipe and len(self.images) == 2:
                if i:
                    clip.setLeft(split)
                else:
                    clip.setRight(split)
            painter.setClipRect(clip)
            iw, ih = image.width() * scale, image.height() * scale
            rect = QRectF(
                x + (w - iw) / 2 + self.pan.x(), (h - ih) / 2 + self.pan.y(), iw, ih
            )
            painter.setRenderHint(QPainter.SmoothPixmapTransform, scale < 1)
            painter.drawImage(rect, image)
        painter.setClipping(False)
        if len(self.images) == 2:
            painter.setPen(QPen(QColor("#EDF2FF"), 2))
            painter.drawLine(
                int(split if self.swipe else w), 0, int(split if self.swipe else w), h
            )
        painter.end()
