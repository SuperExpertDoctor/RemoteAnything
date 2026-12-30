"""Landscape, vector PDF with repeated headers, pagination and highlighted checkpoint."""

from __future__ import annotations

from PySide6.QtCore import QIODevice, QRectF, QSaveFile, Qt
from PySide6.QtGui import QColor, QPageLayout, QPageSize, QPainter, QPdfWriter
from i18n import tr
from .. import archive
from visual import INK, GRAY, BLUE, TEAL
from .drawing import COLORS, chart, text, outcome
from .model import raw


def save_pdf(filename, view, step, path=0, cancel=None):
    if len(view.steps) > 400:
        raise ValueError("PDF 最多展示 400 个检查点，请缩小 Step 范围或使用表格导出")
    device = QSaveFile(str(filename))
    if not device.open(QIODevice.WriteOnly):
        raise OSError(device.errorString())
    try:
        writer = QPdfWriter(device)
        writer.setPageSize(QPageSize(QPageSize.A4))
        writer.setPageOrientation(QPageLayout.Landscape)
        writer.setCreator("RemoteAnything")
        writer.setTitle(view.data.name + " · " + tr("模型评估"))
        writer.setResolution(150)
        painter = QPainter(writer)
        if not painter.isActive():
            raise OSError("无法创建 PDF")
        try:
            paint(writer, painter, view, step, path, cancel)
        finally:
            painter.end()
            del writer
        archive.check(cancel)
        if not device.commit():
            raise OSError(device.errorString())
    except BaseException:
        device.cancelWriting()
        raise


def paint(writer, p, view, step, path, cancel):
    p.setRenderHint(QPainter.Antialiasing)
    width = 1280
    height = int(writer.height() * width / writer.width())
    inner = width - 42
    bottom = height - 52
    report = view.report
    route = report.summary.paths[path] if report.summary.paths and path >= 0 else None
    page = 0
    data = view.data

    def put(x, y, w, h, label, size=13, col=INK, bold=False, align=Qt.AlignLeft):
        text(p, QRectF(x, y, w, h), label, size, col, bold, align, True)

    def start():
        nonlocal page
        archive.check(cancel)
        if page and not writer.newPage():
            raise OSError("无法创建 PDF")
        p.resetTransform()
        p.scale(writer.width() / width, writer.width() / width)
        page += 1
        put(
            20,
            15,
            inner - 330,
            32,
            data.name + "  /  " + tr("模型评估报告"),
            22,
            INK,
            True,
        )
        put(inner - 307, 16, 328, 30, f"Step {step:,}", 16, TEAL, True, Qt.AlignRight)
        put(
            20,
            50,
            inner,
            20,
            "   ·   ".join(
                x for x in [data.origin, data.run, data.scope, data.note] if x
            ),
            12,
            GRAY,
        )
        p.fillRect(QRectF(20, bottom + 8, inner, 1), QColor("#D7E2F0"))
        put(
            20,
            bottom + 13,
            inner - 42,
            24,
            "RemoteAnything     /     "
            + tr("按 Step 精确对齐。缺失读数和零分母显示为 —。"),
            11,
            GRAY,
        )
        put(inner - 20, bottom + 13, 42, 24, str(page), 12, BLUE, True, Qt.AlignRight)
        return 83

    y = start()
    p.fillRect(QRectF(20, y, inner, 122), QColor("#F3F7FC"))
    summary = view.summary(path)
    span = (inner - (360 if route else 0)) / len(summary)
    for i, c in enumerate(summary):
        x = 37 + i * span
        put(x, y + 12, span - 26, 20, c.name, 14, GRAY)
        put(x, y + 33, span - 117, 43, view.display(c, step), 23, COLORS[i], True)
        chart(
            p,
            QRectF(x + span - 125, y + 37, 88, 34),
            view,
            c,
            step,
            COLORS[i],
            printing=True,
        )
        a, b = view.counts(c, step)
        put(
            x,
            y + 79,
            span - 30,
            22,
            (raw(a) + " / " + raw(b) + "    " if c.base else "") + c.tag,
            12,
            GRAY,
        )
        if route and i < 2:
            put(x + span - 32, y + 38, 22, 27, "≈" if i == 0 else "×", 18, GRAY)
    if route:
        outcome(p, QRectF(inner - 308, y + 20, 310, 78), view, step, path, True)
    y += 131

    for group in report.groups:
        if group.trend:
            n = min(3, len(group.columns))
            for i in range(0, len(group.columns), n):
                if y + 220 > bottom:
                    y = start()
                if i == 0 or y == 83:
                    put(22, y, inner, 39, group.title, 17, INK, True)
                    y += 39
                for j, c in enumerate(group.columns[i : i + n]):
                    x = 20 + j * inner / n
                    w = inner / n - 12
                    put(x + 3, y, w * 0.65, 22, c.name, 13, INK, True)
                    put(
                        x + 0.65 * w,
                        y,
                        w * 0.35,
                        22,
                        view.display(c, step),
                        13,
                        TEAL,
                        True,
                        Qt.AlignRight,
                    )
                    chart(
                        p,
                        QRectF(x, y + 27, w, 132),
                        view,
                        c,
                        step,
                        COLORS[j],
                        True,
                        True,
                    )
                y += 173
            continue
        for offset in range(0, len(group.columns), 7):
            cols = group.columns[offset : offset + 7]
            # Reserve the full numeric step even for a 64-bit checkpoint.
            step_width = max(
                155 if data.labels else 118, 10 * len(str(view.steps[-1])) + 28
            )
            span = (inner - step_width) / len(cols)
            pos = 0
            while pos < len(view.steps):
                if y + 116 > bottom:
                    y = start()
                suffix = (
                    f"  ·  {offset + 1}–{offset + len(cols)}"
                    if len(group.columns) > 7
                    else ""
                )
                put(21, y, inner - 5, 38, group.title + suffix, 17, INK, True)
                y += 38
                p.fillRect(QRectF(20, y, inner, 33), QColor("#F2F5FA"))
                put(32, y, 106, 33, "Step", 12, GRAY, True)
                for j, c in enumerate(cols):
                    put(
                        13 + step_width + j * span,
                        y,
                        span - 7,
                        33,
                        c.name,
                        12,
                        GRAY,
                        True,
                        Qt.AlignRight,
                    )
                y += 33
                while pos < len(view.steps) and y + 32 <= bottom:
                    s = view.steps[pos]
                    if s == step:
                        p.fillRect(QRectF(20, y, inner, 32), QColor("#E5F7F2"))
                    ink = TEAL if s == step else INK
                    text(
                        p,
                        QRectF(32, y, step_width - 20, 32),
                        data.checkpoint(s),
                        13,
                        ink,
                        s == step,
                        printing=True,
                        elide=Qt.ElideRight,
                    )
                    for j, c in enumerate(cols):
                        put(
                            13 + step_width + j * span,
                            y,
                            span - 7,
                            32,
                            view.display(c, s),
                            13,
                            ink,
                            s == step,
                            Qt.AlignRight,
                        )
                    p.fillRect(QRectF(20, y + 31, inner, 1), QColor("#E0E8F3"))
                    pos += 1
                    y += 32
                y += 7
        details = [
            c.name + " = " + c.tag + " / " + c.base for c in group.columns if c.base
        ]
        for expression in details:
            if y + 20 > bottom:
                y = start()
            put(27, y, inner - 16, 20, expression, 11, GRAY)
            y += 20
    archive.check(cancel)
