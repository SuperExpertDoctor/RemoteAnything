"""Shared axis model for painting, printing, spreadsheets and numeric exports."""

from __future__ import annotations

import csv
import io
import os
import tempfile
from dataclasses import dataclass
from pathlib import Path

from i18n import tr

from .. import archive
from .model import display, field_title
from .sources import Reader


@dataclass(frozen=True)
class Entry:
    idx: int
    metric: int | None
    stat: str | None
    path: tuple
    labels: tuple


def axis(values, fields, plan, measures, split):
    titles = [field_title(k) for k in fields]
    if measures and len(plan.metrics) > 1:
        titles.append(tr("指标"))
    if measures and split:
        titles.append(tr("统计量"))
    if not titles:
        titles = [tr("汇总")]
    result = []
    choices = (
        [
            (i, k)
            for i, m in enumerate(plan.metrics)
            for k in (m.stats if split else [None])
        ]
        if measures
        else [(None, None)]
    )
    for idx, row in enumerate(values):
        for i, k in choices:
            labels = [display(f, v) for f, v in zip(fields, row)]
            if fields is plan.cols:
                for level, field in enumerate(fields):
                    if field in (
                        "lr",
                        "learning_rate",
                        "seed",
                        "aux_loss",
                        "batch_size",
                    ):
                        labels[level] = (
                            {
                                "lr": "lr",
                                "learning_rate": "lr",
                                "seed": "Seed",
                                "aux_loss": "Aux",
                                "batch_size": "Batch",
                            }[field]
                            + " "
                            + labels[level]
                        )
            path = list(row)
            if measures:
                m = plan.metrics[i]
                if len(plan.metrics) > 1:
                    path.append(m.id)
                    labels.append(
                        m.title
                        if split
                        else m.title
                        + " · "
                        + ("μ ± SD" if plan.style == "pm" else m.stat_title(m.stats[0]))
                    )
                if split:
                    path.append(k)
                    labels.append(m.stat_title(k))
            result.append(
                Entry(idx, i, k, tuple(path or [None]), tuple(labels or [tr("全部")]))
            )
    return titles, result


def spans(entries, level):
    i = 0
    while i < len(entries):
        key = entries[i].path[: level + 1]
        j = i + 1
        while j < len(entries) and entries[j].path[: level + 1] == key:
            j += 1
        yield i, j, entries[i].labels[level]
        i = j


class Layout:
    def __init__(self, result, plan, split=None):
        self.plan = plan
        self.result = result
        byrow = plan.axis == "row"
        if split is None:
            split = plan.style == "split"
        self.left, self.rows = axis(result.rows, plan.rows, plan, byrow, split)
        self.top, self.cols = axis(result.cols, plan.cols, plan, not byrow, split)

    def at(self, y, x):
        a, b = self.rows[y], self.cols[x]
        m = a if a.metric is not None else b
        return (a.idx, b.idx, m.metric), m.stat


def safe(value):
    if not isinstance(value, str):
        return value
    value = value.replace("\t", " ").replace("\r", " ").replace("\n", " ")
    return "'" + value if value.lstrip().startswith(("=", "+", "-", "@")) else value


def matrix(result, plan):
    """Numeric rectangle, with a separate row or column for every requested statistic."""
    byrow = plan.axis == "row"
    head = list(plan.rows) or [tr("记录")]
    if byrow:
        head.extend([tr("指标"), tr("统计量")])
    stats = [
        (i, k, m.title + " / " + m.scope(), m.stat_title(k))
        for i, m in enumerate(plan.metrics)
        for k in m.stats
    ]
    for col in result.cols:
        fields = " / ".join(
            field_title(f) + "=" + display(f, v) for f, v in zip(plan.cols, col)
        )
        if byrow:
            head.append(fields or tr("数值"))
        else:
            head.extend(
                " / ".join(filter(None, (fields, tag, title)))
                for _, _, tag, title in stats
            )
    yield head
    for i, row in enumerate(result.rows):
        left = [display(f, v) for f, v in zip(plan.rows, row)] or [tr("全部")]
        if byrow:
            for mi, k, tag, title in stats:
                yield (
                    left
                    + [tag, title]
                    + [
                        result.cell(i, j, mi).stats.get(k)
                        for j in range(len(result.cols))
                    ]
                )
        else:
            yield left + [
                result.cell(i, j, mi).stats.get(k)
                for j in range(len(result.cols))
                for mi, k, _, _ in stats
            ]


def details(data, plan, result):
    stats = list(dict.fromkeys(k for m in plan.metrics for k in m.stats))
    fields = data.dimensions(plan)
    yield [
        "status",
        *fields,
        "tag",
        "metric_label",
        "window",
        "start_step",
        "end_step",
        "last_n",
        "first_valid_step",
        "last_valid_step",
        "scale",
        "candidate_count",
        "chosen_manually",
        "source_version",
        "n_points",
        *["stat_" + k for k in stats],
    ]
    for (i, j, mi), cell in result.cells.items():
        m = plan.metrics[mi]
        if cell.owner:
            f = {**cell.owner.fields, **plan.overrides.get(cell.owner.uid, {})}
        else:
            f = {
                **dict(zip(plan.rows, result.rows[i])),
                **dict(zip(plan.cols, result.cols[j])),
                **{k: items[0] for k, items in plan.pick.items() if len(items) == 1},
            }
        yield [
            cell.status,
            *(f.get(k) for k in fields),
            cell.tag or m.tag,
            m.title,
            m.window,
            m.start if m.window == "step" else None,
            m.end if m.window == "step" else None,
            m.last if m.window == "last" else None,
            cell.stats.get("lo"),
            cell.stats.get("hi"),
            m.scale,
            len(cell.options),
            int(cell.pinned),
            data.versions[cell.owner.key] if cell.owner else None,
            cell.stats.get("n"),
            *(cell.stats.get(k) if k in m.stats else None for k in stats),
        ]


def raw(data, plan, result, cancel, only=None):
    fields = data.dimensions(plan)
    yield [*fields, "tag", "step", "value"]
    seen = set()
    with Reader(data, cancel) as reader:
        for c in [only] if only else result.cells.values():
            if not c.owner or (c.owner.uid, c.tag) in seen:
                continue
            seen.add((c.owner.uid, c.tag))
            values = {**c.owner.fields, **plan.overrides.get(c.owner.uid, {})}
            left = [values.get(f) for f in fields] + [c.tag]
            for step, val in reader.rows(c.owner, c.tag):
                yield left + [step, val]


def clipboard(result, plan):
    out = io.StringIO()
    writer = csv.writer(out, delimiter="\t", lineterminator="\n")
    for row in matrix(result, plan):
        writer.writerow([safe(v) for v in row])
        if out.tell() > 4000000:
            raise ValueError("表格过大，请使用文件导出")
    return out.getvalue()


def conditions(plan):
    return "    ".join(
        field_title(k) + " = " + ", ".join(display(k, s) for s in v)
        for k, v in plan.pick.items()
    )


def workbook(path, data, plan, result, cancel):
    import xlsxwriter

    a = Layout(result, plan, True)
    height = len(a.top)
    width = len(a.left)
    if (
        len(a.rows) * (len(a.left) + len(a.cols))
        + len(result.cells) * (len(data.dimensions(plan)) + 20)
        > 1400000
    ):
        raise ValueError("工作簿过大，请筛选后导出或使用 CSV")
    with xlsxwriter.Workbook(
        str(path), {"strings_to_formulas": False, "strings_to_urls": False}
    ) as wb:
        sheet = wb.add_worksheet(tr("指标统计"))
        sheet.hide_gridlines(2)
        sheet.set_landscape()
        sheet.fit_to_pages(1, 0)
        sheet.set_column(0, width - 1, 18)
        sheet.set_column(width, width + len(a.cols) - 1, 17)
        base = {
            "font_name": "Calibri",
            "font_size": 11,
            "valign": "vcenter",
            "align": "center",
            "bottom": 1,
            "bottom_color": "#DFE6F2",
            "font_color": "#1C3357",
        }
        head = wb.add_format(dict(base, bold=True, bg_color="#EBF1FF", text_wrap=True))
        side = wb.add_format(dict(base, bg_color="#F5F8FD", text_wrap=True))
        title = wb.add_format(dict(base, bold=True, font_size=15, align="left"))
        note = wb.add_format(
            dict(base, font_size=10, align="left", font_color="#4D6488", text_wrap=True)
        )
        formats = {}

        def put(top, left, bottom, right, text, fmt):
            if top == bottom and left == right:
                sheet.write(top, left, text, fmt)
            else:
                sheet.merge_range(top, left, bottom, right, text, fmt)

        last = width + len(a.cols) - 1
        put(0, 0, 0, last, plan.name, title)
        sheet.set_row(0, 27)
        put(1, 0, 1, last, conditions(plan)[:30000] or tr("全部运行"), note)
        sheet.set_row(1, 26)
        y0 = height + 2
        sheet.freeze_panes(y0, width)
        sheet.repeat_rows(0, y0 - 1)
        for j, name in enumerate(a.left):
            put(2, j, y0 - 1, j, name, head)
        for u in range(height):
            sheet.set_row(u + 2, 31)
            for start, end, label in spans(a.cols, u):
                put(u + 2, width + start, u + 2, width + end - 1, label, head)
        for u in range(width):
            for start, end, label in spans(a.rows, u):
                put(y0 + start, u, y0 + end - 1, u, label, side)
        for y in range(len(a.rows)):
            archive.check(cancel)
            sheet.set_row(y0 + y, 21)
            for x in range(len(a.cols)):
                pos, k = a.at(y, x)
                c = result.cells[pos]
                dec = plan.metrics[pos[2]].digits if k != "n" else 0
                value = c.stats.get(k)
                scientific = bool(
                    value and (abs(value) >= 1e7 or abs(value) < 0.5 * 10 ** (-dec))
                )
                opt = (k in c.best, dec, scientific)
                if opt not in formats:
                    opts = dict(
                        base,
                        num_format="0.00000E+00"
                        if scientific
                        else "0" + ("." + "0" * dec if dec else ""),
                    )
                    if opt[0]:
                        opts.update(bold=True, font_color="#007A6F", bg_color="#DBF6EF")
                    formats[opt] = wb.add_format(opts)
                sheet.write(y0 + y, width + x, c.stats.get(k), formats[opt])
        for i, m in enumerate(plan.metrics):
            y = y0 + len(a.rows) + 1 + i
            put(
                y,
                0,
                y,
                last,
                f"{m.title}   /   {m.tag}   /   {m.scope()}   /   "
                + ", ".join(m.stat_title(k) for k in m.stats),
                note,
            )
            sheet.set_row(y, 27)
        for name, rows in (
            (tr("数值矩阵"), matrix(result, plan)),
            (tr("统计明细"), details(data, plan, result)),
        ):
            ws = wb.add_worksheet(name)
            ws.freeze_panes(1, 1)
            for i, row in enumerate(rows):
                if i % 128 == 0:
                    archive.check(cancel)
                if not i:
                    ws.set_row(0, 42)
                    ws.set_column(0, len(row) - 1, 24)
                ws.write_row(i, 0, row, head if not i else None)
            ws.autofilter(0, 0, i, len(row) - 1)


def save(path, kind, data, plan, result, cancel=None, only=None):
    archive.check(cancel)
    if not result.cells:
        raise ValueError("没有可供导出的数据")
    path = Path(path)
    fd, t = tempfile.mkstemp(dir=path.parent, suffix=".tmp")
    os.close(fd)
    try:
        if kind == "xlsx":
            workbook(t, data, plan, result, cancel)
        else:
            if kind == "wide":
                rows = matrix(result, plan)
            elif kind == "long":
                rows = details(data, plan, result)
            elif kind == "points":
                rows = raw(data, plan, result, cancel, only)
            else:
                raise ValueError("不支持的导出格式")
            with open(t, "w", encoding="utf-8-sig", newline="") as out:
                writer = csv.writer(out)
                for n, row in enumerate(rows):
                    if n % 256 == 0:
                        archive.check(cancel)
                    writer.writerow([safe(v) for v in row])
                if n == 0:
                    raise ValueError("没有可供导出的数据")
        archive.check(cancel)
        os.replace(t, path)
    finally:
        Path(t).unlink(missing_ok=True)
