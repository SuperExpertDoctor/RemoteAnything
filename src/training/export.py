"""Export observed samples separately from visual trends."""

import csv
import math
import os
import tempfile
from pathlib import Path
from PySide6.QtCore import QSize, QSizeF, QRect, QMarginsF
from PySide6.QtGui import QPageSize, QPainter, QPdfWriter, QImage, QColor
from PySide6.QtSvg import QSvgGenerator
from PySide6.QtWidgets import QFileDialog, QMessageBox
from i18n import tr
from .model import stats


def records(lines, tag):
    yield ("Run", "Tag", "Step", "Wall time (s)", "Raw value")
    for name, color, points in lines:
        for step, stamp, value in points:
            yield (name, tag, step, stamp, value)


def safe(text):
    if isinstance(text, str) and text.lstrip().startswith(("=", "+", "-", "@")):
        return "'" + text
    return text


def spreadsheet(path, rows):
    from xlsxwriter import Workbook

    with Workbook(
        str(path),
        dict(constant_memory=True, strings_to_formulas=False, strings_to_urls=False),
    ) as book:
        page = book.add_worksheet("Scalars")
        page.freeze_panes(1, 2)
        page.set_column(0, 4, 24)
        heading = book.add_format(
            dict(bg_color="#3759DB", font_color="white", bold=True)
        )
        for i, row in enumerate(rows):
            page.write_row(
                i,
                0,
                [
                    str(v) if isinstance(v, float) and not math.isfinite(v) else v
                    for v in row
                ],
                heading if not i else None,
            )


def latex(path, lines, high):
    def quoted(s):
        return "".join(
            (
                "\\" + c
                if c in "&$%#_{}"
                else " "
                if c in "\n\r"
                else {
                    "\\": r"\textbackslash{}",
                    "~": r"\textasciitilde{}",
                    "^": r"\textasciicircum{}",
                }.get(c, c)
            )
            for c in s
        )

    with open(path, "w", encoding="utf8") as f:
        f.write("\\begin{tabular}{lrrr}\nRun & Latest & Best & Step \\\\\n\\hline\n")
        for name, _, values in lines:
            s = stats(values, high)
            if s:
                f.write(
                    f"{quoted(name)} & {s['latest']:.5g} & {s['best']:.5g} & {s['step']} \\\\\n"
                )
        f.write("\\end{tabular}\n")


def picture(chart, path, fmt):
    opt = chart.options
    dpi = opt.get("dpi", 300)
    width = 950
    height = int(width / opt.get("ratio", 1.75))
    if fmt == "svg":
        dev = QSvgGenerator()
        dev.setFileName(str(path))
        dev.setSize(QSize(width, height))
        dev.setViewBox(QRect(0, 0, width, height))
    elif fmt == "pdf":
        dev = QPdfWriter(str(path))
        dev.setResolution(144)
        dev.setPageSize(QPageSize(QSizeF(width / 2, height / 2), QPageSize.Point))
        dev.setPageMargins(QMarginsF(0, 0, 0, 0))
    else:
        scale = dpi / 144
        dev = QImage(int(width * scale), int(height * scale), QImage.Format_RGB32)
        dev.setDotsPerMeterX(int(dpi / 0.0254))
        dev.setDotsPerMeterY(int(dpi / 0.0254))
    painter = QPainter(dev)
    if not painter.isActive():
        raise OSError(tr("无法写入文件"))
    try:
        painter.scale(dev.width() / width, dev.height() / height)
        painter.fillRect(0, 0, width, height, QColor("white"))
        chart.paint(painter, width, height, True)
    finally:
        painter.end()
    if fmt == "png" and not dev.save(str(path), "PNG"):
        raise OSError(tr("无法写入文件"))


def write(chart, fmt, path):
    if fmt == "csv":
        with path.open("w", encoding="utf-8-sig", newline="") as stream:
            writer = csv.writer(stream)
            for row in records(chart.lines, chart.tag):
                writer.writerow(list(map(safe, row)))
    elif fmt == "xlsx":
        spreadsheet(path, records(chart.lines, chart.tag))
    elif fmt == "tex":
        latex(path, chart.lines, chart.high)
    else:
        picture(chart, path, fmt)


def export(chart, fmt):
    dlg = QFileDialog(chart, tr("导出保留区间"))
    dlg.setAcceptMode(QFileDialog.AcceptSave)
    dlg.setDefaultSuffix(fmt)
    dlg.setNameFilter(fmt.upper() + " (*." + fmt + ")")
    dlg.selectFile("metrics." + fmt)
    if not dlg.exec():
        return
    path = Path(dlg.selectedFiles()[0])
    try:
        with tempfile.NamedTemporaryFile(
            dir=path.parent, delete=False, suffix="." + fmt
        ) as f:
            tmp = Path(f.name)
        try:
            write(chart, fmt, tmp)
            os.replace(tmp, path)
        finally:
            tmp.unlink(missing_ok=True)
    except Exception as e:
        QMessageBox.warning(chart, tr("导出失败"), str(e))
    finally:
        dlg.deleteLater()
