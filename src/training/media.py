"""Visible media only. Jobs do not capture widgets, callbacks or a window."""

from collections import OrderedDict
from bisect import bisect_right
from dataclasses import dataclass
import io
import queue
import threading
import time
import wave

from PySide6.QtCore import QBuffer, QIODevice, QObject, Qt, QTimer, Signal
from PySide6.QtGui import QImageReader

from session import background
from .reader import Reader

MAX_BYTES = 52 * 1024 * 1024
MOVIE_BYTES = 10 * 1024 * 1024


@dataclass
class Preview:
    raw: bytes
    frames: list
    times: list
    milliseconds: int = 0
    error: str = ""
    partial: bool = False

    @property
    def size(self):
        return len(self.raw) + sum(f.sizeInBytes() for f in self.frames) + 1024

    def frame(self, ms):
        if self.frames:
            return self.frames[max(0, bisect_right(self.times, ms) - 1)]


def decode(raw, fmt, cancel):
    if fmt == "utf8":
        if len(raw) > 256 * 1024:
            raise ValueError("文本超过大小限制")
        return Preview(raw, [], [])
    if fmt == "wav":
        with wave.open(io.BytesIO(raw)) as f:
            if not (
                1 <= f.getnchannels() <= 8
                and 1 <= f.getsampwidth() <= 4
                and 0 < f.getframerate() <= 384000
            ):
                raise ValueError("无法解码音频")
            duration = int(f.getnframes() / f.getframerate() * 1000)
        return Preview(raw, [], [], duration)
    buf = QBuffer()
    buf.setData(raw)
    buf.open(QIODevice.ReadOnly)
    reader = QImageReader(buf, fmt.encode())
    reader.setAutoDetectImageFormat(False)
    size = reader.size()
    pixels = size.width() * size.height()
    if not size.isValid() or not 0 < pixels <= 9_000_000:
        raise ValueError("图片尺寸超出限制")
    count = reader.imageCount() if fmt == "gif" else 1
    if count > 1 and pixels > 3_000_000:
        raise ValueError("回放分辨率过高")
    # Only WAV playback needs its original bytes. Images keep a decoded
    # preview, never a second copy of the input in the LRU.
    result = Preview(b"", [], [])
    until = time.monotonic() + 3
    # Allow a longer animation a smaller pixel budget per frame.
    factor = min(1, (MOVIE_BYTES / (4 * pixels * min(300, max(count, 1)))) ** 0.5)
    clip = size * factor
    clip.scale(1024, 720, Qt.KeepAspectRatio)
    if clip.width() > size.width() * factor:
        clip = size * factor
    if clip.isEmpty():
        raise ValueError("图片尺寸超出限制")
    if fmt == "jpeg":
        reader.setScaledSize(clip)
    budget = MOVIE_BYTES
    for _ in range(min(max(count, 1), 300)):
        if cancel.is_set():
            raise InterruptedError()
        if time.monotonic() > until:
            break
        image = reader.read()
        if image.isNull():
            break
        if image.size() != clip:
            image = image.scaled(clip, Qt.KeepAspectRatio, Qt.SmoothTransformation)
        if image.isNull() or image.sizeInBytes() > budget:
            break
        budget -= image.sizeInBytes()
        result.frames.append(image)
        result.times.append(result.milliseconds)
        result.milliseconds += (
            max(20, min(60000, reader.nextImageDelay())) if count > 1 else 0
        )
    if not result.frames:
        raise ValueError("无法解码图像")
    result.partial = len(result.frames) < count
    return result


def load(reader, transport, locator, key, cancel, output):
    try:
        raw = reader.media(transport, locator)
        result = decode(raw, locator["format"], cancel)
    except Exception as exc:
        result = Preview(b"", [], [], error=str(exc)[:120] or "预览失败")
    finally:
        reader.close()
    output.put((key, cancel, result))


class MediaPool(QObject):
    changed = Signal()

    def __init__(self, parent):
        super().__init__(parent)
        self.local_reader = None
        self.items = OrderedDict()
        self.jobs = {}
        self.waiting = OrderedDict()
        self.used = 0
        self.suspended = False
        self.deferred = OrderedDict()
        self.cursor = None
        self.settle_after = 0.0
        self.output = queue.Queue(2)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.poll)
        self.prune = QTimer(self)
        self.prune.setSingleShot(True)
        self.prune.timeout.connect(self.clear)

    def seek(self, source, cursor):
        mark = (source, cursor)
        if mark == self.cursor:
            return
        self.cursor = mark
        self.waiting.clear()
        self.deferred.clear()
        self.settle_after = time.monotonic() + 0.12 if cursor is not None else 0.0

    def find(self, src, loc, priority=False):
        if (
            self.suspended
            or src.cancel.is_set()
            or src.generation != src.node.generation
        ):
            return None
        key = (
            src.key,
            src.generation,
            loc["file"],
            loc["offset"],
            loc["crc"],
            loc["index"],
            loc["slot"], loc.get("format", ""),
        )
        found = self.items.get(key)
        if found is not None:
            self.items.move_to_end(key)
            return found
        if not priority and self.deferred.get(key, 0) > time.monotonic():
            # If several visible tiles cannot fit at once, do not have each
            # repaint re-download the frame that a neighbouring tile evicted.
            return Preview(b"", [], [], error="预览容量已满，放大查看")
        if (
            key not in self.jobs
            and not src.cancel.is_set()
            and (self.local_reader or (src.node.active and src.node.conn))
        ):
            self.waiting[key] = (src, loc)
            self.waiting.move_to_end(key)
            if len(self.waiting) > 16:
                self.waiting.popitem(last=False)
            if not self.timer.isActive():
                self.timer.start(60)
        return None

    def poll(self):
        changed = False
        while not self.output.empty():
            key, cancel, item = self.output.get()
            self.jobs.pop(key, None)
            if cancel.is_set() or self.suspended:
                changed = changed or not self.suspended
                continue
            self.items[key] = item
            self.used += item.size
            while self.used > MAX_BYTES or len(self.items) > 32:
                victim, evicted = self.items.popitem(last=False)
                self.used -= evicted.size
                self.deferred[victim] = time.monotonic() + 8
                if len(self.deferred) > 64:
                    self.deferred.popitem(last=False)
            changed = True
        while (
            self.waiting
            and len(self.jobs) < 2
            and time.monotonic() >= self.settle_after
        ):
            key, (src, loc) = self.waiting.popitem()
            if (
                src.cancel.is_set()
                or (not self.local_reader and (not src.node.active or not src.node.conn))
                or src.node.generation != src.generation
            ):
                continue
            mode = "sftp" if src.fallback else src.config.get("mode", "auto")
            reader = self.local_reader() if self.local_reader else Reader(
                src.job.board.logdir, src.config.get("recursive", True), mode
            )
            cancel = threading.Event()
            self.jobs[key] = (cancel, reader)
            background(
                load, reader, None if self.local_reader else src.node.conn.transport, loc, key, cancel, self.output
            )
        if not self.jobs and not self.waiting:
            self.timer.stop()
        if changed:
            self.changed.emit()

    def suspend(self):
        self.suspended = True
        self.waiting.clear()
        for cancel, reader in self.jobs.values():
            if not cancel.is_set():
                cancel.set()
                background(reader.close)
        # Frequent renders of other panels must not postpone cache eviction.
        if not self.prune.isActive():
            self.prune.start(3000)

    def clear(self):
        self.prune.stop()
        self.waiting.clear()
        self.used = 0
        self.items.clear()
        self.deferred.clear()
        self.cursor = None

    def resume(self):
        self.suspended = False
        self.prune.stop()
