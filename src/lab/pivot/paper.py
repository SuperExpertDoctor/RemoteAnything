"""Paginated landscape PDF; repeat all row identifiers and column headers."""

from __future__ import annotations

import math

from PySide6.QtCore import QIODevice, QRectF, QSaveFile, Qt
from PySide6.QtGui import QColor, QFont, QPageLayout, QPageSize, QPainter, QPdfWriter

from i18n import tr

from .. import archive
from .reports import Layout, conditions, spans


def pdf(path, plan, result, cancel=None):
    a = Layout(result, plan, True)
    if not a.rows or not a.cols:
        raise ValueError("没有可供导出的数据")
    if max(len(a.left), len(a.top)) > 9:
        raise ValueError("打印层级过多，请将部分字段移至分层或筛选区")
    file = QSaveFile(str(path))
    if not file.open(QIODevice.WriteOnly):
        raise OSError(file.errorString())
    try:
        writer = QPdfWriter(file)
        writer.setPageSize(QPageSize(QPageSize.A4))
        writer.setPageOrientation(QPageLayout.Landscape)
        writer.setTitle(plan.name)
        writer.setCreator("RemoteAnything")
        writer.setResolution(150)
        painter = QPainter(writer)
        if not painter.isActive():
            raise OSError("无法创建 PDF")
        try:
            _draw(writer, painter, plan, a, cancel)
        finally:
            painter.end()
            del writer
        archive.check(cancel)
        if not file.commit():
            raise OSError(file.errorString())
    except BaseException:
        file.cancelWriting()
        raise


def _draw(writer, p, plan, a, cancel):
    ink, muted, dark = "#193050", "#4B6281", "#007863"
    height = math.floor(1500 * writer.height() / writer.width())
    left = len(a.left)
    top = len(a.top)
    row_w = min(110, 760 / left)
    min_width = max(90, 63 + 9 * max(m.digits for m in plan.metrics))
    x_count = max(1, int((1480 - left * row_w) / min_width))
    # Keep related subcolumns on a page whenever one complete group fits.
    groups = sum(len(m.stats) for m in plan.metrics) if plan.axis == "column" else 1
    if groups <= x_count:
        x_count -= x_count % groups
    y_count = max(1, int((height - 230 - 34 * top - 21 * len(plan.metrics)) / 40))
    total = math.ceil(len(a.rows) / y_count) * math.ceil(len(a.cols) / x_count)
    if total > 600:
        raise ValueError("打印页数过多，请筛选或导出数值矩阵")

    def write(x, y, w, h, msg, size=16, bold=False, color=ink, align=Qt.AlignCenter):
        font = QFont()
        font.setPixelSize(size)
        font.setBold(bold)
        p.setFont(font)
        p.setPen(QColor(color))
        while size > 11 and p.fontMetrics().horizontalAdvance(msg) > w - 6:
            size -= 1
            font.setPixelSize(size)
            p.setFont(font)
        p.drawText(
            QRectF(x + 3, y, w - 6, h),
            align | Qt.AlignVCenter,
            p.fontMetrics().elidedText(msg, Qt.ElideMiddle, max(1, int(w - 6))),
        )

    def rule(y, color, start=10):
        p.setPen(QColor(color))
        p.drawLine(int(start), int(y), 1490, int(y))

    n = 0
    for y0 in range(0, len(a.rows), y_count):
        for x0 in range(0, len(a.cols), x_count):
            archive.check(cancel)
            if n and not writer.newPage():
                raise OSError("无法创建 PDF")
            n += 1
            p.resetTransform()
            p.scale(writer.width() / 1500, writer.width() / 1500)
            cols = a.cols[x0 : x0 + x_count]
            rows = a.rows[y0 : y0 + y_count]
            cw = (1480 - row_w * left) / len(cols)
            x1 = 10 + row_w * left
            y1 = 108 + top * 34
            write(10, 15, 1480, 40, plan.name, 25, True)
            write(
                10, 58, 1480, 28, conditions(plan) or tr("全部运行"), 15, False, muted
            )
            rule(104, ink)
            for j, name in enumerate(a.left):
                write(10 + j * row_w, 110, row_w, 34 * top, name, 15, True)
            for level in range(top):
                for i, j, v in spans(cols, level):
                    if level == top - 1 and plan.axis == "column" and cols[i].stat:
                        key = cols[i].stat
                        m = plan.metrics[cols[i].metric]
                        if key in ("var", "pop", "sd"):
                            v = {"var": "s²", "pop": "σ²", "sd": "SD"}[key]
                            if m.scale == 100:
                                v += " (pp²)" if key != "sd" else " (pp)"
                    write(
                        x1 + i * cw,
                        108 + 34 * level,
                        cw * (j - i),
                        34,
                        v,
                        15 if level == 0 else 14,
                        level == 0,
                    )
                rule(
                    108 + 34 * (level + 1),
                    ink if level == top - 1 else "#CED8EA",
                    10 if level == top - 1 else x1,
                )
            for level in range(left):
                for i, j, v in spans(rows, level):
                    write(
                        10 + level * row_w,
                        y1 + 40 * i,
                        row_w,
                        40 * (j - i),
                        v,
                        15,
                        not level,
                    )
            for i in range(len(rows)):
                if i and rows[i].path[0] != rows[i - 1].path[0]:
                    rule(y1 + 40 * i, "#D7DFEC")
                for j in range(len(cols)):
                    pos, key = a.at(y0 + i, x0 + j)
                    cell = a.result.cells[pos]
                    m = plan.metrics[pos[2]]
                    value = (
                        tr("待选择")
                        if cell.status == "conflict"
                        else m.format(key, cell.stats.get(key))
                    )
                    bold = key in cell.best
                    write(
                        x1 + cw * j,
                        y1 + 40 * i,
                        cw,
                        40,
                        value,
                        16,
                        bold,
                        dark if bold else ink,
                    )
            y2 = y1 + 40 * len(rows)
            rule(y2, ink)
            for mi, m in enumerate(plan.metrics):
                title = (
                    f"{m.title}    /    {m.tag}    /    {m.scope()}    /    "
                    + ", ".join(m.stat_title(k) for k in m.stats)
                )
                write(
                    10,
                    y2 + 12 + 21 * mi,
                    1480,
                    22,
                    title,
                    14,
                    False,
                    muted,
                    Qt.AlignLeft,
                )
            write(
                10,
                height - 38,
                1180,
                30,
                tr("每格一条曲线。— 表示缺失或有效点数不足。"),
                14,
                False,
                muted,
                Qt.AlignLeft,
            )
            write(
                1180,
                height - 38,
                307,
                30,
                f"RemoteAnything   ·   {n} / {total}",
                14,
                False,
                muted,
                Qt.AlignRight,
            )
