"""Serializable statistical layouts. A cell always identifies at most one run."""

from __future__ import annotations

import copy
import hashlib
import json
import math
import uuid
from dataclasses import asdict, dataclass, field

from i18n import tr

from .. import archive

AXES = {"rows": "行", "cols": "列", "layers": "分层", "filters": "筛选"}
NAMES = {
    "experiment": "实验名称",
    "run_id": "运行 ID",
    "source": "来源服务器",
    "archive_id": "归档 ID",
    "benchmark": "Benchmark",
    "env": "Env",
    "task": "Task",
    "model": "模型",
    "lr": "学习率",
    "learning_rate": "学习率",
    "seed": "随机种子",
    "aux_loss": "辅助损失",
    "optimizer": "优化器",
    "batch_size": "批大小",
}
STATS = {
    "avg": "均值",
    "var": "样本方差",
    "pop": "总体方差",
    "sd": "样本标准差",
    "med": "中位数",
    "min": "最小值",
    "max": "最大值",
    "last": "末值",
    "first": "首值",
    "diff": "首尾变化",
    "n": "有效点数",
}
SHORT = {
    "var": "s²",
    "pop": "σ²",
    "sd": "SD",
    "med": "Med",
    "avg": "Mean",
    "min": "Min",
    "max": "Max",
    "n": "N",
    "diff": "Δ",
}
FIXED = ("archive_id", "experiment", "run_id", "source")
MAX_RUNS = 4096
MAX_COLS = 320
MAX_CELLS = 60000
MAX_FIELDS = 256


def field_title(k):
    return tr(NAMES.get(k, k))


def display(k, x):
    if not x:
        return tr("未标注")
    if k == "aux_loss" and x in ("0", "1"):
        return tr("开启" if x == "1" else "关闭")
    return x


def ident(*parts):
    return hashlib.sha256(
        json.dumps(parts, ensure_ascii=False, separators=(",", ":")).encode()
    ).hexdigest()


def compact(value):
    if value and value % 1000 == 0:
        return f"{value // 1000}k"
    return str(value)


def check(ok):
    if not ok:
        raise ValueError("统计方案无效，请检查字段和统计区间")


def valid(s, size=512, allow_empty=False):
    return (
        isinstance(s, str)
        and (allow_empty or s.strip())
        and len(s) <= size
        and all(ord(c) >= 32 and not 0xD800 <= ord(c) <= 0xDFFF for c in s)
    )


def source_key(k):
    if not valid(k, 120):
        return False
    if k.startswith("csv:"):
        return bool(archive.KEY.fullmatch(k[4:]))
    key, sep, stamp = k.partition("@")
    return bool(
        archive.KEY.fullmatch(key) and (not sep or archive.STAMP.fullmatch(stamp))
    )


@dataclass
class Metric:
    tag: str
    label: str = ""
    stats: list[str] = field(default_factory=lambda: ["avg", "var"])
    window: str = "all"
    start: int = 0
    end: int = 0
    last: int = 5
    scale: int = 1
    digits: int = 3
    goal: str = "max"
    tags: dict[str, str] = field(default_factory=dict)
    id: str = field(default_factory=lambda: uuid.uuid4().hex)

    @property
    def title(self):
        return self.label or self.tag

    def scope(self):
        if self.window == "all":
            return tr("全部有效点")
        if self.window == "last":
            return tr("末尾 {0} 点").format(self.last)
        return f"Step {compact(self.start)} – {compact(self.end)}"

    def unit(self, k):
        if k == "n":
            return ""
        if self.scale == 100:
            if k in ("var", "pop"):
                return tr("百分点²")
            if k in ("sd", "diff"):
                return tr("百分点")
            return "%"
        return tr("原单位²") if k in ("var", "pop") else ""

    def stat_title(self, k):
        unit = self.unit(k)
        return tr(STATS[k]) + (f" ({unit})" if unit else "")

    def format(self, k, v):
        if v is None or not math.isfinite(v):
            return "—"
        if k == "n":
            return str(v)
        if abs(v) >= 1e7 or 0 < abs(v) < 0.5 * 10 ** (-self.digits):
            return f"{v:.{max(2, self.digits)}e}"
        return f"{v:.{self.digits}f}"

    def validate(self):
        check(
            valid(self.tag, 2048)
            and valid(self.label, 160, True)
            and valid(self.id, 64)
        )
        check(
            isinstance(self.stats, list)
            and self.stats
            and all(isinstance(k, str) and k in STATS for k in self.stats)
            and len(self.stats) == len(set(self.stats))
        )
        check(
            self.window in ("all", "last", "step")
            and self.goal in ("min", "max", "none")
        )
        check(
            all(
                type(x) is int
                for x in (self.start, self.end, self.last, self.digits, self.scale)
            )
        )
        check(
            -(2**63) <= self.start <= self.end < 2**63
            and 1 <= self.last <= 10000000
            and 0 <= self.digits <= 9
            and self.scale in (1, 100)
        )
        check(
            isinstance(self.tags, dict)
            and len(self.tags) <= 64
            and all(
                source_key(s) and valid(t, 2048, True) for s, t in self.tags.items()
            )
        )


@dataclass
class Plan:
    sources: list[str]
    metrics: list[Metric]
    rows: list[str] = field(default_factory=list)
    cols: list[str] = field(default_factory=list)
    layers: list[str] = field(default_factory=list)
    filters: list[str] = field(default_factory=list)
    pick: dict[str, list[str]] = field(default_factory=dict)
    directions: dict[str, int] = field(default_factory=dict)
    overrides: dict[str, dict[str, str]] = field(default_factory=dict)
    pins: dict[str, str] = field(default_factory=dict)
    versions: dict[str, str] = field(default_factory=dict)
    name: str = ""
    id: str = ""
    style: str = "stack"
    axis: str = "column"
    highlight: bool = True

    def dump(self):
        return asdict(self)

    @classmethod
    def parse(cls, raw):
        try:
            p = cls(**dict(raw, metrics=[Metric(**m) for m in raw["metrics"]]))
            p.validate()
            return p
        except (KeyError, TypeError, AttributeError, ValueError, OverflowError) as e:
            raise ValueError("统计方案无效，请检查字段和统计区间") from e

    def validate(self):
        check(valid(self.name, 100, True) and valid(self.id, 64, True))
        check(
            isinstance(self.sources, list)
            and 1 <= len(self.sources) <= 64
            and all(source_key(k) for k in self.sources)
            and len(set(self.sources)) == len(self.sources)
        )
        check(isinstance(self.metrics, list) and 1 <= len(self.metrics) <= 16)
        for m in self.metrics:
            m.validate()
        check(len({m.id for m in self.metrics}) == len(self.metrics))
        check(
            self.style in ("stack", "split", "pm")
            and (
                self.style != "pm"
                or all(m.stats == ["avg", "sd"] for m in self.metrics)
            )
            and self.axis in ("row", "column")
            and type(self.highlight) is bool
        )
        fields = []
        for z in AXES:
            a = getattr(self, z)
            check(
                isinstance(a, list)
                and len(a) <= MAX_FIELDS
                and all(valid(k) for k in a)
            )
            fields.extend(a)
        check(len(fields) == len(set(fields)) and len(fields) <= MAX_FIELDS)
        for d in (self.pick, self.directions, self.pins, self.overrides, self.versions):
            check(isinstance(d, dict))
        check(all(k in fields and v in (-1, 1) for k, v in self.directions.items()))
        check(
            all(
                k in fields
                and isinstance(v, list)
                and v
                and len(v) <= MAX_RUNS
                and all(valid(t, 2048, True) for t in v)
                for k, v in self.pick.items()
            )
        )
        check(all(len(self.pick.get(k, ())) == 1 for k in self.layers))
        check(
            len(self.pins) <= MAX_CELLS
            and all(
                archive.KEY.fullmatch(k) and valid(v, 64) and archive.KEY.fullmatch(v)
                for k, v in self.pins.items()
            )
        )
        check(all(source_key(k) and valid(v, 128) for k, v in self.versions.items()))
        check(len(self.overrides) <= MAX_RUNS)
        for uid, values in self.overrides.items():
            check(
                archive.KEY.fullmatch(uid)
                and isinstance(values, dict)
                and len(values) <= MAX_FIELDS
                and all(
                    valid(k, 128)
                    and k not in (*FIXED, "tag", "step", "value")
                    and not archive.SECRET.search(k)
                    and valid(v, 256, True)
                    for k, v in values.items()
                )
            )

    def role(self, key):
        return next((z for z in AXES if key in getattr(self, z)), None)

    def move(self, key, dest, index=None, value=None):
        old = self.role(key)
        if old:
            getattr(self, old).remove(key)
        if dest:
            fields = getattr(self, dest)
            fields.insert(len(fields) if index is None else index, key)
        if dest == "layers":
            if value is None and not self.pick.get(key):
                raise ValueError("请选择分层值")
            self.pick[key] = [value if value is not None else self.pick[key][0]]
        elif not dest or old in ("layers", "filters") and dest in ("rows", "cols"):
            self.pick.pop(key, None)
        if not dest:
            self.directions.pop(key, None)
        self.pins.clear()


def new_plan(data):
    """Use canonical parameter names when present. Never infer a seed from a path."""
    keys = set(data.fields)
    rows = [k for k in ("benchmark", "env", "task") if k in keys] or ["run_id"]
    cols = [
        next((k for k in ("model", "algorithm", "algo") if k in keys), "experiment")
    ]
    if data.csv and cols[0] not in keys:
        cols = []
    for k in ("lr", "learning_rate"):
        if k in keys:
            cols.append(k)
            break
    metric = Metric(data.tags[0])
    if "loss" in metric.tag.lower():
        metric.goal = "min"
    plan = Plan(
        list(data.sources),
        [metric],
        rows=rows,
        cols=cols,
        name=tr("实验指标对比"),
        versions=dict(data.versions),
    )
    if "seed" in keys:
        plan.move("seed", "layers", value=data.values("seed")[0])
    return plan


PRESETS = {
    "spread": "均值 ± 样本标准差",
    "var": "均值与样本方差",
    "seed": "逐种子展开",
    "aux_loss": "按辅助损失开关对照",
    "metrics": "多指标对照",
    "runs": "逐次运行",
}


def presets(data, plan):
    """Offer only layouts the current data actually support. Undo keeps the original."""
    options = {}
    for mode, stat in (("spread", "sd"), ("var", "var")):
        q = options[mode] = copy.deepcopy(plan)
        for m in q.metrics:
            m.stats = ["avg", stat]
        q.style = "pm" if stat == "sd" else "stack"
    keys = data.dimensions(plan)
    for by in ("seed", "aux_loss"):
        if by not in keys:
            continue
        q = options[by] = copy.deepcopy(plan)
        for k in ("lr", "learning_rate", "seed", "aux_loss"):
            if k != by and k in keys and q.role(k) != "layers":
                q.move(k, "layers", value=(q.pick.get(k) or data.values(k, plan))[0])
        q.move(by, "cols")
        q.pick.pop(by, None)
    if len(plan.metrics) == 1 and len(data.tags) > 1:
        q = options["metrics"] = copy.deepcopy(plan)
        tag = next(t for t in data.tags if t != q.metrics[0].tag)
        q.metrics.append(
            Metric(
                tag,
                stats=list(q.metrics[0].stats),
                goal="min" if "loss" in tag.lower() else "max",
            )
        )
    q = options["runs"] = copy.deepcopy(plan)
    q.pins.clear()
    q.rows = [k for k in ("source", "experiment", "run_id") if k in keys]
    q.cols = []
    q.filters = [k for k in q.pick if k not in q.rows]
    q.layers = []
    q.directions = {k: d for k, d in plan.directions.items() if k in q.rows}
    return options
