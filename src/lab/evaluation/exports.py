"""Stream the selected columns, keeping source counts and absolute Steps."""

from __future__ import annotations

import csv
import io
import os
import tempfile
from pathlib import Path

from i18n import tr
from .. import archive
from ..pivot.reports import safe


def columns(view, path=0):
    summary = tr("核心指标")
    return [(summary, c) for c in view.summary(path)] + [
        (g.title, c) for g in view.report.groups for c in g.columns
    ]


def flat_rows(view, selected, path=0, cancel=None):
    base = [view.data.name, view.data.run, view.data.scope, view.data.origin]
    head = [
        tr(x)
        for x in ["实验名称", "运行", "评估集", "来源", "Step", "选中", "检查点名称"]
    ]
    cols = columns(view, path)
    for label, c in cols:
        name = label + " / " + c.name
        if c.base:
            head.extend(
                [
                    name + " / " + tr("分子") + " · " + c.tag,
                    name + " / " + tr("分母") + " · " + c.base,
                    name + " (%)",
                ]
            )
        else:
            head.append(
                name
                + (" · " + c.tag if c.name != c.tag else "")
                + (" (%)" if view.data.units.get(c.tag) else "")
            )
    yield head
    for i, s in enumerate(view.steps):
        if i % 128 == 0:
            archive.check(cancel)
        row = base + [s, tr("是") if s == selected else "", view.data.labels.get(s, "")]
        for _, c in cols:
            if c.base:
                row.extend(view.counts(c, s))
            row.append(view.number(c, s))
        yield row


def write_csv(stream, view, step, path=0, cancel=None):
    writer = csv.writer(stream)
    for row in flat_rows(view, step, path, cancel):
        writer.writerow(
            [
                int(x)
                if isinstance(x, float) and x.is_integer() and abs(x) < 1e15
                else safe(x)
                for x in row
            ]
        )


def csv_text(view, step, path=0):
    buf = io.StringIO(newline="")
    write_csv(buf, view, step, path)
    return buf.getvalue()


def write_excel(tmp, view, step, path, cancel):
    import xlsxwriter

    opts = {
        "constant_memory": True,
        "strings_to_formulas": False,
        "strings_to_urls": False,
    }
    with xlsxwriter.Workbook(tmp, opts) as book:
        head = book.add_format(
            {
                "bold": True,
                "bg_color": "#EAF0FF",
                "font_color": "#243A65",
                "valign": "vcenter",
                "text_wrap": True,
            }
        )
        current = book.add_format(
            {"bold": True, "bg_color": "#E1F7F0", "font_color": "#006C63"}
        )
        sheet = book.add_worksheet(tr("模型评估"))
        sheet.freeze_panes(1, 5)
        sheet.set_row(0, 55)
        for i, row in enumerate(flat_rows(view, step, path, cancel)):
            if i == 0:
                sheet.set_column(0, len(row) - 1, 23)
                sheet.set_column(4, 5, 12)
                sheet.autofilter(0, 0, len(view.steps), len(row) - 1)
            if i and row[4] > 999999999999999:
                row[4] = str(row[4])
            fmt = head if not i else current if row[5] else None
            sheet.write_row(i, 0, row, fmt)
        schema = book.add_worksheet(tr("数据口径"))
        schema.freeze_panes(1, 0)
        schema.set_column(0, 4, 32)
        schema.write_row(
            0, 0, [tr(x) for x in ("分组", "列名", "指标", "分母", "格式")], head
        )
        for i, (label, c) in enumerate(columns(view, path), 1):
            schema.write_row(i, 0, [label, c.name, c.tag, c.base, c.format])


def save(filename, view, step, path=0, cancel=None):
    file = Path(filename)
    archive.check(cancel)
    if file.suffix.lower() == ".pdf":
        from .paper import save_pdf

        save_pdf(file, view, step, path, cancel)
        return
    if len(view.steps) * len(columns(view, path)) > 12_000_000:
        raise ValueError("表格太大，请缩小 Step 范围或移除部分列")
    fd, tmp = tempfile.mkstemp(dir=file.parent, suffix=".tmp")
    os.close(fd)
    try:
        if file.suffix.lower() == ".xlsx":
            write_excel(tmp, view, step, path, cancel)
        elif file.suffix.lower() == ".csv":
            with open(tmp, "w", encoding="utf-8-sig", newline="") as stream:
                write_csv(stream, view, step, path, cancel)
        else:
            raise ValueError("不支持的导出格式")
        archive.check(cancel)
        os.replace(tmp, file)
    finally:
        Path(tmp).unlink(missing_ok=True)
