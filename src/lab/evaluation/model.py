"""Report definitions contain field names and layout only. Never save raw series in them."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
import math
from itertools import chain

from i18n import tr
from .. import archive

MAX_GROUPS = 16
MAX_COLS = 12
MAX_TEMPLATES = 48
MAX_PATHS = 8
MAX_TAGS = 4096
MAX_VALUES = 400_000
FORMATS = ("value", "pair", "percent", "both")
TEMPLATES = "evaluation-templates.json"
EMPTY = "—"


@dataclass
class Data:
    name: str
    run: str
    scope: str
    origin: str
    lines: dict[str, dict[int, float]]
    units: dict[str, str] = field(default_factory=dict)
    note: str = ""
    labels: dict[int, str] = field(default_factory=dict)

    def checkpoint(self, step, fmt=""):
        caption = self.labels.get(step, "")
        return format(step, fmt) + (" · " + caption if caption else "")


@dataclass
class Column:
    tag: str
    title: str = ""
    base: str = ""
    format: str = "value"

    @property
    def name(self):
        return self.title or self.tag

    @property
    def fields(self):
        return (self.tag, self.base) if self.base else (self.tag,)


@dataclass
class Group:
    title: str
    columns: list[Column]
    trend: bool = False


@dataclass
class Breakdown:
    total: str
    stage: str
    success: str
    name: str

    def columns(self):
        return [
            Column(self.success, tr("任务成功率"), self.total, "percent"),
            Column(self.stage, tr("{0}率").format(self.name), self.total, "percent"),
            Column(self.success, tr("条件成功率"), self.stage, "percent"),
        ]


@dataclass
class Summary:
    picks: list[Column] = field(default_factory=list)
    paths: list[Breakdown] = field(default_factory=list)


@dataclass
class Report:
    groups: list[Group]
    summary: Summary

    def needed(self):
        return {
            key
            for col in chain(
                self.summary.picks,
                *(p.columns() for p in self.summary.paths),
                *(g.columns for g in self.groups),
            )
            for key in col.fields
        }


def tags(data):
    return sorted(data.lines, key=str.casefold)


def title(value, limit=80):
    if (
        not isinstance(value, str)
        or not value.strip()
        or len(value) > limit
        or any(ord(c) < 32 for c in value)
    ):
        raise ValueError("名称为空、过长或含控制字符")
    return value


def parse_report(obj):
    def array(items, limit, smallest=0):
        if not isinstance(items, list) or not smallest <= len(items) <= limit:
            raise ValueError("报告字段数量无效")
        return items

    def col(c):
        if not isinstance(c, dict) or set(c) - {"tag", "title", "base", "format"}:
            raise ValueError("指标定义无效")
        tag = title(c.get("tag"), 2048)
        label = c.get("title", "")
        base = c.get("base", "")
        fmt = c.get("format", "value")
        if label != "":
            title(label, 2048)
        if base != "":
            title(base, 2048)
        if fmt not in FORMATS or (fmt == "value") != (not base) or base == tag:
            raise ValueError("比率需要两个不同的计数指标")
        return Column(tag, label, base, fmt)

    try:
        groups = []
        for g in array(obj["groups"], MAX_GROUPS, 1):
            name = title(g["title"])
            cols = [col(c) for c in array(g["columns"], MAX_COLS, 1)]
            trend = g.get("trend", False)
            if type(trend) is not bool or any(name == old.title for old in groups):
                raise ValueError("分组名称不能重复")
            if len({c.name for c in cols}) != len(cols):
                raise ValueError("同组中有重名的列，请修改列名")
            groups.append(Group(name, cols, trend))
        top = obj["summary"]
        picks = [col(c) for c in array(top.get("picks", []), 3)]
        paths = []
        for item in array(top.get("paths", []), MAX_PATHS):
            keys = tuple(title(item[k], 2048) for k in ("total", "stage", "success"))
            name = title(item["name"], 48)
            if len(set(keys)) != 3 or any(name == p.name for p in paths):
                raise ValueError("请使用不同的计数指标和拆解名称")
            paths.append(Breakdown(*keys, name))
        if not picks and not paths:
            raise ValueError("请至少选择一项核心指标")
        return Report(groups, Summary(picks, paths))
    except (AttributeError, TypeError, KeyError) as exc:
        raise ValueError("模型评估模板格式无效") from exc


def default_report(data):
    """Only choose directly observed metrics. A conditional rate always needs opt-in."""
    grouped = {}
    labels = {}
    for key in data.lines:
        head, sep, rest = key.partition("/")
        category = head.strip()[:55] if sep and head.strip() else tr("模型表现")
        grouped.setdefault(category, []).append(key)
        labels[key] = rest if sep and rest.strip() else key
    groups = []
    remaining = list(grouped.items())
    # Reserve one place for every family where possible before adding more columns.
    while remaining and len(groups) < MAX_GROUPS:
        previous = remaining
        remaining = []
        for cat, keys in previous:
            if len(groups) == MAX_GROUPS:
                break
            name = cat
            i = 1
            while any(g.title == name for g in groups):
                i += 1
                name = f"{cat} · {i}"
            batch = keys[:7]
            cols = [Column(k, labels[k]) for k in batch]
            if len({c.name for c in cols}) != len(cols):
                cols = [Column(k) for k in batch]
            groups.append(Group(name, cols))
            if len(keys) > 7:
                remaining.append((cat, keys[7:]))
    if not groups:
        raise ValueError("当前运行暂无标量指标")
    picks = list(chain.from_iterable(g.columns for g in groups))[:3]
    return Report(
        groups,
        Summary(
            [
                Column(
                    c.tag, c.title if len({x.name for x in picks}) == len(picks) else ""
                )
                for c in picks
            ]
        ),
    )


def raw(n):
    if n is None or not math.isfinite(n):
        return EMPTY
    if n == 0:
        return "0"
    if abs(n) >= 1e9 or abs(n) < 0.0001:
        return f"{n:.5g}"
    if float(n).is_integer():
        return str(int(n))
    return f"{n:.7g}"


def checked_ratio(a, b):
    if a is None or b is None or b <= 0:
        return None
    return (a / b) * 100.0


def validate_ratio(data, col):
    if data.units.get(col.tag) or data.units.get(col.base):
        raise ValueError("比率需要原始计数，不能使用百分比作为计数")
    top, base = data.lines[col.tag], data.lines[col.base]
    for k, n in top.items():
        d = base.get(k)
        if n < 0 or (d is not None and d < n):
            raise ValueError(
                f"Step {k} · {col.tag} / {col.base} · " + tr("分子超出分母范围")
            )
    if any(d < 0 for d in base.values()):
        raise ValueError("分母不能为负数")


class View:
    """Indexed by exact integer Step. No interpolation or previous-value fill."""

    def __init__(self, data, report):
        self.data = data
        self.report = parse_report(asdict(report))
        used = self.report.needed()
        missing = used - data.lines.keys()
        if missing:
            raise ValueError(tr("缺少指标") + " · " + ", ".join(sorted(missing)[:3]))
        checked = set()
        for c in chain(
            self.report.summary.picks,
            *(p.columns() for p in self.report.summary.paths),
            *(g.columns for g in self.report.groups),
        ):
            if c.base and (c.tag, c.base) not in checked:
                validate_ratio(data, c)
                checked.add((c.tag, c.base))
        self.steps = tuple(
            sorted(set(chain.from_iterable(data.lines[k] for k in used)))
        )
        self._traces = {}
        if not self.steps:
            raise ValueError("选中指标暂无检查点")

    def visible_columns(self, group):
        return self.report.groups[group].columns

    def counts(self, col, step):
        source = self.data.lines
        return source[col.tag].get(step), source[col.base].get(
            step
        ) if col.base else None

    def number(self, col, step):
        a, b = self.counts(col, step)
        return checked_ratio(a, b) if col.base else a

    def display(self, col, step):
        a, b = self.counts(col, step)
        if a is None:
            return EMPTY
        if not col.base:
            return raw(a) + self.data.units.get(col.tag, "")
        result = checked_ratio(a, b)
        if result is None:
            return EMPTY
        if col.format == "percent":
            return f"{result:.2f}%"
        pair = f"{raw(a)} / {raw(b)}"
        return pair if col.format == "pair" else f"{pair} · {result:.1f}%"

    def outcomes(self, step, path=0):
        p = self.report.summary.paths[path]
        total, stage, success = (
            self.data.lines[k].get(step) for k in (p.total, p.stage, p.success)
        )
        if None in (total, stage, success) or total <= 0:
            return None
        return success, stage - success, total - stage

    def series(self, col):
        return [(s, self.number(col, s)) for s in self.steps]

    def trace(self, col):
        """Limit drawing work without discarding exact readings in tables or exports."""
        from bisect import bisect_left

        key = (col.tag, col.base)
        if key in self._traces:
            return self._traces[key]
        steps = sorted(self.data.lines[col.tag])
        stride = max(1, (len(steps) + 399) // 400)
        result = []
        previous = None
        for i in range(0, len(steps), stride):
            group = steps[i : i + stride]
            values = [(k, n) for k in group if (n := self.number(col, k)) is not None]
            if not values:
                continue
            # Never draw over an omitted step. Sparse blocks show isolated points.
            start = bisect_left(self.steps, values[0][0])
            last = bisect_left(self.steps, values[-1][0])
            gap = last - start + 1 != len(values)
            if previous is not None and previous + 1 != start:
                result.append((values[0][0], None))
            previous = last
            if stride == 1:
                result.append(values[0])
                continue

            def extreme(p):
                return p[1]

            for s, n in sorted(
                {
                    values[0],
                    min(values, key=extreme),
                    max(values, key=extreme),
                    values[-1],
                }
            ):
                if gap and result:
                    result.append((s, None))
                result.append((s, n))
        self._traces[key] = result
        return result

    def summary(self, path=0):
        top = self.report.summary
        if path < 0 or not top.paths:
            return top.picks
        return top.paths[path].columns()


def templates_path(root):
    return archive.safe_path(root, TEMPLATES)


def load_templates(root):
    path = templates_path(root)
    if not path.exists():
        return {}
    data = archive.read_json(path, 2 * archive.MiB)
    if (
        not isinstance(data, dict)
        or data.get("version") != 1
        or not isinstance(data.get("items"), dict)
    ):
        raise ValueError("评估模板库格式无效，已保留原文件")
    return {title(k): parse_report(v) for k, v in data["items"].items()}


def save_templates(root, items):
    if len(items) > MAX_TEMPLATES:
        raise ValueError("评估模板已满，请先整理旧模板")
    data = {title(k): asdict(parse_report(asdict(v))) for k, v in items.items()}
    archive.write_json(
        templates_path(root), {"version": 1, "items": data}, 2 * archive.MiB
    )
