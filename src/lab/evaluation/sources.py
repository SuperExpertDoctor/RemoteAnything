"""Bounded, read-only adapters for archived event files, live scalars and user tables."""

from __future__ import annotations

import csv
import io
import json
import math
import re
import stat
from contextlib import closing
from pathlib import Path

from i18n import tr
from .. import archive
from ..pivot.sources import connect
from .model import Data, MAX_TAGS, MAX_VALUES, title

MAX_BYTES = 16 * archive.MiB
MAX_RUNS = 512
MISSING = {"", "na", "null", "n/a", "nan", "-", "—", "none"}
NUM = re.compile(r"^[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:e[+-]?\d+)?$", re.I)


def step_value(x):
    if (
        isinstance(x, bool)
        or not (
            isinstance(x, int)
            or (isinstance(x, str) and len(x) < 20 and x.isascii() and x.isdecimal())
        )
        or not 0 <= int(x) <= 2**63 - 1
    ):
        raise ValueError("Step 必须为非负整数")
    return int(x)


def value(x):
    if isinstance(x, bool):
        raise ValueError("指标只能是数值")
    s = str(x).strip()
    if s.lower() in MISSING:
        return None, ""
    unit = "%" if s.endswith("%") else ""
    if unit:
        s = s[:-1].strip()
    if len(s) > 64 or not NUM.fullmatch(s):
        raise ValueError("发现无法识别的指标数值")
    v = float(s)
    if not math.isfinite(v) or abs(v) > 1e100:
        raise ValueError("指标数值超出范围")
    return v, unit


def object_pairs(items):
    d = {}
    for k, v in items:
        if k in d:
            raise ValueError("JSON 字段重复")
        d[k] = v
    return d


def flatten(data, level=0, prefix=""):
    if not isinstance(data, dict) or level > 8:
        raise ValueError("日志应为含 Step 的 JSON 记录")
    result = {}
    for k, v in data.items():
        field = title(k.strip(), 2048)
        tag = prefix + field
        if isinstance(v, dict):
            children = flatten(
                v, level + 1, "" if level == 0 and field == "metrics" else tag + "/"
            )
        elif isinstance(v, list):
            raise ValueError("请只导入标量，移除列表字段")
        else:
            children = {tag: v}
        if children.keys() & result.keys():
            raise ValueError("JSON 字段重复")
        result.update(children)
    return result


def records(text):
    if text.startswith(("{", "[")):
        try:
            data = json.loads(text, object_pairs_hook=object_pairs)
        except json.JSONDecodeError:
            for line in text.splitlines():
                if line.strip():
                    yield flatten(json.loads(line, object_pairs_hook=object_pairs))
        else:
            for row in data if isinstance(data, list) else [data]:
                yield flatten(row)
        return
    separator = "\t" if "\t" in text.split("\n", 1)[0] else ","
    stream = csv.reader(io.StringIO(text, newline=""), delimiter=separator, strict=True)
    keys = [title(k.strip(), 2048) for k in next(stream, [])]
    if len(set(keys)) != len(keys) or not keys or len(keys) > MAX_TAGS + 8:
        raise ValueError("列名重复或列数过多")
    for row in stream:
        if not any(s.strip() for s in row):
            continue
        if len(row) != len(keys):
            raise ValueError(tr("第 {0} 行列数不一致").format(stream.line_num))
        yield dict(zip(keys, row))


def pop_label(row, keys, default):
    found = [k for k in row if k.casefold() in keys]
    if not found:
        return default
    if len(found) > 1:
        raise ValueError("数据含重复的标识字段")
    v = row.pop(found[0])
    return title(str(v).strip(), 2048) if v is not None and str(v).strip() else default


def parse_table(text, name="本地模型", scope="", origin="本地表格", cancel=None):
    if not isinstance(text, str) or len(text.encode("utf-8")) > MAX_BYTES:
        raise ValueError("请将文件分成 16 MiB 以内的表格")
    runs = {}
    steps = set()
    count = 0
    fields = 0
    try:
        for i, row in enumerate(records(text.strip("\r\n \ufeff")), 1):
            if i % 1000 == 0:
                archive.check(cancel)
            step = step_value(pop_label(row, {"step", "检查点", "步数"}, ""))
            key = (
                pop_label(row, {"model", "模型"}, name),
                pop_label(row, {"run", "run_id", "运行"}, "."),
                pop_label(row, {"eval_set", "dataset", "scope", "评估集"}, scope),
            )
            if key not in runs:
                if len(runs) >= MAX_RUNS:
                    raise ValueError("运行过多，请分批导入")
                runs[key] = Data(*key, origin, {})
            data = runs[key]
            label = pop_label(row, {"checkpoint_label", "step_label", "检查点名称"}, "")
            if label and data.labels.setdefault(step, title(label, 80)) != label:
                raise ValueError("同一检查点的名称不一致")
            long_format = "tag" in row and "value" in row
            if long_format:
                if row.keys() - {
                    "tag",
                    "value",
                    "wall_time",
                    "wall",
                    "wall_time_s",
                    "timestamp",
                }:
                    raise ValueError("长表含未识别的字段，请确认 Tag 和数值列")
                row = {title(str(row["tag"] or "").strip(), 2048): row["value"]}
            else:
                if (key, step) in steps:
                    raise ValueError(
                        f"Step {step} · " + tr("重复，请分开不同运行或评估集")
                    )
                steps.add((key, step))
            for tag, x in row.items():
                count += 1
                if count > MAX_VALUES:
                    raise ValueError("数据过多，请按运行或 Step 分批导入")
                if tag not in data.lines:
                    fields += 1
                    if fields > MAX_TAGS * 2 or len(data.lines) >= MAX_TAGS:
                        raise ValueError("指标数量过多")
                    data.lines[title(tag, 2048)] = {}
                points = data.lines[tag]
                if step in points:
                    raise ValueError(f"Step {step} · {tag} · " + tr("重复记录"))
                v, u = value(x)
                if v is None:
                    continue
                if data.units.setdefault(tag, u) != u:
                    raise ValueError(f"{tag} · " + tr("百分比与普通数值混用"))
                points[step] = v
    except (csv.Error, RecursionError, json.JSONDecodeError) as exc:
        raise ValueError("请检查 CSV、TSV 或 JSON 日志格式") from exc
    if not runs or not any(any(d.lines.values()) for d in runs.values()):
        raise ValueError("没有可用的指标读数")
    return [d for d in runs.values() if any(d.lines.values())]


def load_file(filename, cancel=None):
    path = Path(filename)
    if archive.link(path) or not stat.S_ISREG(path.stat().st_mode):
        raise ValueError("请选择本地普通文件")
    with path.open("rb") as file:
        raw = file.read(MAX_BYTES + 1)
    if len(raw) > MAX_BYTES:
        raise ValueError("请将文件分成 16 MiB 以内的表格")
    return parse_table(
        raw.decode("utf-8-sig"), path.stem, origin=path.name, cancel=cancel
    )


def _collect(records, run, name, origin, cancel, note="", scope=""):
    lines = {}
    count = 0
    for tag, s, v in records:
        count += 1
        if count % 1000 == 0:
            archive.check(cancel)
        if count > MAX_VALUES:
            raise ValueError("当前范围超过 40 万个标量，请缩小 Step 范围")
        if not isinstance(v, (int, float)) or not math.isfinite(v):
            continue
        if tag not in lines:
            if len(lines) >= MAX_TAGS:
                raise ValueError("指标数量过多")
            lines[title(tag, 2048)] = {}
        # TensorBoard rewrites at the same step use the most recent observation.
        lines[tag][step_value(s)] = v
    if not lines:
        raise ValueError("当前范围没有标量，检查运行和 Step 范围")
    return Data(name, run, scope, origin, lines, note=note)


def in_range(data, start, end, cancel):
    """Subset imported rows without changing their full-resolution source."""
    if start == 0 and end == 2**63 - 1:
        return data
    lines = {}
    for k, points in data.lines.items():
        archive.check(cancel)
        lines[k] = {s: v for s, v in points.items() if start <= s <= end}
    if not any(lines.values()):
        raise ValueError("当前范围没有标量，检查运行和 Step 范围")
    return Data(
        data.name,
        data.run,
        data.scope,
        data.origin,
        lines,
        data.units,
        data.note,
        {s: t for s, t in data.labels.items() if start <= s <= end},
    )


def from_points(
    points, run, name, origin, cancel=None, start=0, end=2**63 - 1, note="", scope=""
):
    rows = (
        (tag, s, v)
        for (r, tag), pts in points.items()
        if r == run
        for s, _, v in pts
        if start <= s <= end
    )
    return _collect(rows, run, name, origin, cancel, note, scope)


def read_index(
    folder, run, name, origin, cancel, start=0, end=2**63 - 1, note="", scope=""
):
    archive.check(cancel)
    with closing(connect(folder, cancel)) as db:
        rows = db.execute(
            "SELECT tag,step,value FROM points WHERE run=? AND step BETWEEN ? AND ? ORDER BY tag,step LIMIT ?",
            (run, start, end, MAX_VALUES + 1),
        )
        return _collect(rows, run, name, origin, cancel, note, scope)


def archive_runs(folder, cancel):
    archive.check(cancel)
    with closing(connect(folder, cancel)) as db:
        names = [
            title(x[0], 2048)
            for x in db.execute(
                "SELECT DISTINCT run FROM series ORDER BY run LIMIT ?", (MAX_RUNS + 1,)
            )
        ]
    if len(names) > MAX_RUNS:
        raise ValueError("运行过多，请分批导入")
    if not names:
        raise ValueError("此归档尚无标量指标")
    return names
