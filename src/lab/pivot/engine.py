"""Exact statistics on preselected runs. Layout and number formatting never resample."""

from __future__ import annotations

import math
from collections import Counter, OrderedDict, defaultdict
from dataclasses import dataclass, field
from functools import cmp_to_key
from threading import Lock

from .. import archive
from .model import MAX_CELLS, MAX_COLS, MAX_FIELDS, ident
from .sources import Reader, Run


class Cache:
    """Small revision-aware cache, safe across cancelled background queries."""

    def __init__(self, limit=4096):
        self.lock = Lock()
        self.entries = OrderedDict()
        self.limit = limit

    def get(self, key):
        with self.lock:
            if key in self.entries:
                self.entries.move_to_end(key)
                return self.entries[key]

    def put(self, key, result):
        with self.lock:
            self.entries[key] = result
            if len(self.entries) > self.limit:
                self.entries.popitem(last=False)


@dataclass
class Cell:
    key: str
    status: str
    options: list[Run]
    owner: Run | None = None
    tag: str = ""
    stats: dict = field(default_factory=dict)
    pinned: bool = False
    best: set = field(default_factory=set)
    matched: int = 0


@dataclass
class Result:
    rows: list
    cols: list
    cells: dict = field(default_factory=dict)
    counts: Counter = field(default_factory=Counter)

    def cell(self, ri, ci, mi):
        return self.cells[ri, ci, mi]


def stats(reader, r, tag, m, cache=None):
    key = (
        reader.data.versions[r.key],
        r.uid,
        tag,
        m.window,
        m.start,
        m.end,
        m.last,
        m.scale,
        "med" in m.stats,
    )
    if cache:
        s = cache.get(key)
        if s is not None:
            return s
    n = 0
    mean = 0.0
    m2 = 0.0
    low = math.inf
    high = -math.inf
    for step, raw in reader.rows(r, tag, m):
        if n % 1024 == 0:
            archive.check(reader.cancel)
        value = raw * m.scale
        if not math.isfinite(value) or abs(value) > 1e145:
            raise ValueError("数值超出统计范围")
        n += 1
        if n == 1:
            first = value
            start = step
        delta = value - mean
        mean += delta / n
        m2 += delta * (value - mean)
        low = min(low, value)
        high = max(high, value)
    if n:
        var = max(0.0, m2) / (n - 1) if n > 1 else None
        s = {
            "avg": mean,
            "n": n,
            "var": var,
            "sd": math.sqrt(var) if var is not None else None,
            "pop": max(0.0, m2) / n,
            "first": first,
            "last": value,
            "diff": value - first,
            "min": low,
            "max": high,
            "lo": start,
            "hi": step,
        }
        if "med" in m.stats:
            s["med"] = reader.median(r, tag, m, n)
    else:
        s = {}
    if cache:
        cache.put(key, s)
    return s


def ordered(values, fields, plan):
    positions = [
        {v: j for j, v in enumerate(dict.fromkeys(t[i] for t in values))}
        for i in range(len(fields))
    ]

    def compare(a, b):
        for i, k in enumerate(fields):
            if a[i] == b[i]:
                continue
            direction = plan.directions.get(k)
            if not direction:
                return positions[i][a[i]] - positions[i][b[i]]

            def sort(v):
                try:
                    if math.isfinite(float(v)):
                        return (0, float(v), v)
                except (ValueError, OverflowError):
                    pass
                return (1, v.casefold(), v)

            return direction * (1 if sort(a[i]) > sort(b[i]) else -1)
        return 0

    return sorted(values, key=cmp_to_key(compare))


def compute(data, plan, cancel=None, cache=None):
    archive.check(cancel)
    plan.validate()
    dimensions = data.dimensions(plan)
    if len(dimensions) > MAX_FIELDS or any(
        k not in dimensions for k in plan.rows + plan.cols + plan.layers + plan.filters
    ):
        raise ValueError("字段已变更，请重新选择维度")
    if tuple(plan.sources) != tuple(data.sources):
        raise ValueError("实验来源已更改，请重新选择归档")
    filters = {k: set(items) for k, items in plan.pick.items()}
    row_keys = {}
    col_keys = {}
    match = defaultdict(list)
    for r in data.runs:
        custom = plan.overrides.get(r.uid, {})

        def get(k, custom=custom, fields=r.fields):
            return custom.get(k, fields.get(k, ""))

        if not all(get(k) in accepted for k, accepted in filters.items()):
            continue
        row = tuple(map(get, plan.rows))
        col = tuple(map(get, plan.cols))
        row_keys[row] = None
        col_keys[col] = None
        match[row, col].append(r)
    rows = ordered(row_keys, plan.rows, plan)
    cols = ordered(col_keys, plan.cols, plan)
    count = sum(len(m.stats) for m in plan.metrics)
    width = (
        count
        if plan.axis == "column" and plan.style == "split"
        else len(plan.metrics)
        if plan.axis == "column"
        else 1
    )
    if (
        len(rows) * len(cols) * count > MAX_CELLS
        or len(cols) * width > MAX_COLS
        or len(rows) * max(1, len(plan.rows)) > MAX_CELLS
    ):
        raise ValueError("表格过大，请把高基数字段移到分层或筛选区")
    result = Result(rows, cols)
    layout = ident(
        plan.sources,
        plan.rows,
        plan.cols,
        plan.layers,
        plan.filters,
        sorted(plan.pick.items()),
    )
    with Reader(data, cancel) as reader:
        for i, row in enumerate(rows):
            for mi, m in enumerate(plan.metrics):
                archive.check(cancel)
                strip = []
                for j, col in enumerate(cols):
                    runs = match.get((row, col), ())
                    options = [r for r in runs if m.tags.get(r.key, m.tag) in r.tags]
                    key = ident(layout, row, col, m.id)
                    pinned = plan.pins.get(key)
                    owner = (
                        options[0]
                        if len(options) == 1
                        else next((r for r in options if r.uid == pinned), None)
                    )
                    c = Cell(
                        key,
                        "conflict" if options else "missing",
                        options,
                        owner,
                        matched=len(runs),
                    )
                    if owner:
                        c.pinned = len(options) > 1
                        c.tag = m.tags.get(owner.key, m.tag)
                        c.stats = stats(reader, owner, c.tag, m, cache)
                        c.status = "one" if c.stats else "range"
                        if c.stats:
                            strip.append(c)
                    result.cells[i, j, mi] = c
                    result.counts[c.status] += 1
                if plan.highlight and m.goal != "none":
                    for k in m.stats:
                        if k == "n":
                            continue
                        values = [
                            c.stats[k] for c in strip if c.stats.get(k) is not None
                        ]
                        if len(values) < 2 or min(values) == max(values):
                            continue
                        top = (
                            min if m.goal == "min" or k in ("var", "pop", "sd") else max
                        )(values)
                        for c in strip:
                            if c.stats[k] == top:
                                c.best.add(k)
    return result


def trace(
    data, cell, m, cancel=None, *, page=0, limit=160, plot=True, total_known=None
):
    """Bound the chart and the visible page independently. Statistics use all valid samples."""
    start, end = cell.stats.get("lo"), cell.stats.get("hi")
    current = []
    points = {}
    total = 0
    stride = max(1, math.ceil(cell.owner.tags[cell.tag] / 350))
    with Reader(data, cancel) as reader:
        if not plot and total_known is not None:
            for step, raw in reader.page(cell.owner, cell.tag, page * limit, limit):
                current.append((step, raw, start is not None and start <= step <= end))
            return current, [], total_known
        high = low = None
        for step, raw in reader.rows(cell.owner, cell.tag):
            if total % 1024 == 0:
                archive.check(cancel)
            used = start is not None and start <= step <= end
            if page * limit <= total < (page + 1) * limit:
                current.append((step, raw, used))
            if plot:
                # A regular stride can hide a short spike. Keep each bucket's
                # extrema in Step order and preserve the analysis boundaries.
                if low is None or raw < low[1]:
                    low = step, raw
                if high is None or raw > high[1]:
                    high = step, raw
                if not total or step in (start, end):
                    points[step] = raw * m.scale
                if (total + 1) % stride == 0:
                    for x, y in (low, high):
                        points[x] = y * m.scale
                    low = high = None
            total += 1
        if plot and total:
            if low is not None:
                for x, y in (low, high):
                    points[x] = y * m.scale
            points[step] = raw * m.scale
    return current, sorted(points.items()), total
