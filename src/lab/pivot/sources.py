"""Read-only curve catalog and bounded, cancellable queries over exact archive points."""

from __future__ import annotations

import csv
import hashlib
import io
import math
import sqlite3
from contextlib import ExitStack
from dataclasses import dataclass
from pathlib import Path

from .. import archive
from .model import FIXED, MAX_FIELDS, MAX_RUNS, ident, source_key, valid

MAX_SERIES = 32768
MAX_CSV_BYTES = 24 * archive.MiB
MAX_CSV_ROWS = 250000


@dataclass
class Run:
    key: str
    run: str
    fields: dict[str, str]
    tags: dict[str, int]
    uid: str


class Dataset:
    def __init__(
        self, runs, paths, versions, *, points=None, filename="", skipped=0, warnings=()
    ):
        if not runs:
            raise ValueError("未找到有效标量，请选择其他归档或导入曲线长表")
        self.runs = runs
        self.paths = paths
        self.versions = versions
        self.sources = list(versions)
        self.fields = list(dict.fromkeys(k for r in runs for k in r.fields))
        self.tags = list(dict.fromkeys(t for r in runs for t in r.tags))
        if len(self.fields) > MAX_FIELDS:
            raise ValueError("字段过多，请减少实验数量或筛选超参数")
        self.points = points
        self.csv = points is not None
        self.filename = filename
        self.skipped = skipped
        self.warnings = warnings
        self.count = sum(n for r in runs for n in r.tags.values())

    def dimensions(self, plan):
        return list(
            dict.fromkeys(
                [*self.fields, *(k for d in plan.overrides.values() for k in d)]
            )
        )

    def values(self, k, plan=None):
        change = plan.overrides if plan else {}
        return list(
            dict.fromkeys(
                change.get(r.uid, {}).get(k, r.fields.get(k, "")) for r in self.runs
            )
        )

    def verify(self):
        for k, path in self.paths.items():
            if version_stamp(path, k) != self.versions[k]:
                raise ValueError("归档已更新，请重新载入统计数据")


def version_stamp(path, key):
    meta = archive.manifest(path)
    if meta["key"] != key.split("@")[0]:
        raise ValueError("归档索引无效")
    file = archive.safe_path(path, "index.sqlite3")
    if not file.is_file():
        raise ValueError("归档索引无效")
    st = file.stat()
    return ident(key, meta["created"], st.st_size, st.st_mtime_ns)


def connect(path, cancel):
    db = sqlite3.connect(
        archive.safe_path(path, "index.sqlite3").resolve().as_uri()
        + "?mode=ro&immutable=1",
        uri=True,
    )
    try:
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("PRAGMA query_only=ON")
        db.execute("PRAGMA cache_size=-1024")
        db.set_progress_handler(lambda: int(bool(cancel and cancel.is_set())), 10000)
        return db
    except BaseException:
        db.close()
        raise


def read_archives(root, keys, cancel=None, names=None):
    if not 1 <= len(keys) <= 64 or len(keys) != len(set(keys)):
        raise ValueError("请选择 1 至 64 份归档")
    runs = []
    paths = {}
    versions = {}
    warnings = []
    count = 0
    for key in keys:
        archive.check(cancel)
        path = archive.version(root, key)
        paths[key] = path
        stamp = versions[key] = version_stamp(path, key)
        meta = archive.manifest(path)
        configs = archive.read_json(archive.safe_path(path, "parameters.json"))
        name = (names or {}).get(key) or meta["name"]
        if not isinstance(configs, dict):
            raise ValueError("归档索引无效")  # noqa: TRY004 - malformed on-disk data
        if meta.get("warnings"):
            warnings.append(name)
        by_run = {}
        db = connect(path, cancel)
        try:
            for run, tag, n in db.execute(
                "SELECT run,tag,n FROM series ORDER BY run,tag LIMIT ?",
                (MAX_SERIES - count + 1,),
            ):
                archive.check(cancel)
                if (
                    not valid(run, 2048)
                    or not valid(tag, 2048)
                    or not isinstance(n, int)
                    or n < 1
                ):
                    raise ValueError("归档索引无效")
                count += 1
                if count > MAX_SERIES:
                    raise ValueError("曲线过多，请减少同时选择的归档")
                if run not in by_run:
                    if len(runs) >= MAX_RUNS:
                        raise ValueError("运行过多，请分批选择实验")
                    props = {
                        "experiment": name,
                        "run_id": run,
                        "source": meta["origin"],
                        "archive_id": key,
                    }
                    for k, v in archive.params(configs.get(run, {})).items():
                        if valid(k, 512) and valid(str(v), 512, True):
                            props[
                                "param." + k
                                if k in (*FIXED, "step", "tag", "value")
                                else k
                            ] = str(v)
                    item = Run(key, run, props, {}, ident(key, run))
                    by_run[run] = item
                    runs.append(item)
                by_run[run].tags[tag] = n
        finally:
            db.close()
        if stamp != version_stamp(path, key):
            raise ValueError("归档已更新，请重新载入统计数据")
    return Dataset(runs, paths, versions, warnings=warnings)


def read_csv(path, raw=None, cancel=None):
    """Validate each source/run's constant dimensions before indexing its scalar points."""
    archive.check(cancel)
    if raw is None:
        with Path(path).open("rb") as f:
            raw = f.read(MAX_CSV_BYTES + 1)
    if len(raw) > MAX_CSV_BYTES:
        raise ValueError("长表超过 24 MiB，请分批导入")
    key = "csv:" + hashlib.sha256(raw).hexdigest()
    assert source_key(key)
    text = raw.decode("utf-8-sig")
    reader = csv.reader(
        io.StringIO(text, newline=""),
        delimiter="\t" if "\t" in text.partition("\n")[0] else ",",
        strict=True,
    )
    keys = [k.strip() for k in next(reader, [])]
    if not {"run_id", "step", "tag", "value"}.issubset(keys):
        raise ValueError("长表需包含 run_id、tag、step、value 四列")
    if (
        len(keys) > MAX_FIELDS
        or len(keys) != len(set(keys))
        or not all(valid(k, 128) and not archive.SECRET.search(k) for k in keys)
    ):
        raise ValueError("字段为空、重复、过长或含敏感名称")
    runs = {}
    points = {}
    skipped = 0
    for i, row in enumerate(reader, 2):
        if i % 256 == 0:
            archive.check(cancel)
        if i > MAX_CSV_ROWS + 1:
            raise ValueError("长表超过 25 万行，请分批导入")
        if not row or not any(row):
            continue
        if len(row) != len(keys):
            raise ValueError("长表字段数不一致")
        x = dict(zip(keys, (s.strip() for s in row)))
        tag = x.pop("tag")
        step_text = x.pop("step")
        value = x.pop("value")
        if (
            not valid(tag, 2048)
            or not x["run_id"]
            or any(not valid(v, 512, True) for v in x.values())
        ):
            raise ValueError("长表缺少运行名或指标，或字段过长")
        if value.lower() in ("", "null", "na", "n/a"):
            skipped += 1
            continue
        try:
            step = int(step_text)
            v = float(value)
        except (ValueError, OverflowError) as e:
            raise ValueError("长表需要整数 Step 与数值型 value") from e
        if not -(2**63) <= step < 2**63:
            raise ValueError("Step 超出范围")
        if not math.isfinite(v):
            skipped += 1
            continue
        if abs(v) > 1e140:
            raise ValueError("数值超出统计范围")
        key_run = (x.get("archive_id", ""), x.get("source", ""), x["run_id"])
        if key_run not in runs:
            if len(runs) >= MAX_RUNS:
                raise ValueError("运行过多，请分批选择实验")
            runs[key_run] = Run(key, x["run_id"], x, {}, ident(key, *key_run))
        r = runs[key_run]
        if r.fields != x:
            raise ValueError("同一来源及运行的元数据不一致，请拆分运行 ID")
        curve = points.setdefault((r.uid, tag), [])
        if len(points) > MAX_SERIES:
            raise ValueError("曲线过多，请减少同时选择的归档")
        curve.append((step, v))
        r.tags[tag] = len(curve)
    for curve in points.values():
        archive.check(cancel)
        curve.sort()
        if any(curve[i][0] == curve[i - 1][0] for i in range(1, len(curve))):
            raise ValueError("同一条曲线存在重复 Step，请区分续训段")
    return Dataset(
        list(runs.values()),
        {},
        {key: key[4:]},
        points=points,
        filename=Path(path).name,
        skipped=skipped,
    )


def query(run, tag, metric):
    sql = "SELECT step,value FROM points WHERE run=? AND tag=? AND typeof(value) IN ('real','integer') AND value BETWEEN -1.7976931348623157e308 AND 1.7976931348623157e308"
    args = [run.run, tag]
    if metric and metric.window == "step":
        sql += " AND step BETWEEN ? AND ?"
        args.extend([metric.start, metric.end])
    if metric and metric.window == "last":
        sql = "SELECT step,value FROM (" + sql + " ORDER BY step DESC LIMIT ?)"
        args.append(metric.last)
    return sql, args


class Reader(ExitStack):
    """Open only selected databases. A refresh during a calculation invalidates its result."""

    def __init__(self, data, cancel=None):
        super().__init__()
        self.data = data
        self.cancel = cancel
        self.opened = {}

    def __enter__(self):
        archive.check(self.cancel)
        self.data.verify()
        return super().__enter__()

    def __exit__(self, *args):
        result = super().__exit__(*args)
        archive.check(self.cancel)
        if not args[0]:
            self.data.verify()
        return result

    def db(self, key):
        if key not in self.opened:
            db = connect(self.data.paths[key], self.cancel)
            self.callback(db.close)
            self.opened[key] = db
        return self.opened[key]

    def rows(self, run, tag, m=None):
        archive.check(self.cancel)
        if self.data.csv:
            points = self.data.points[run.uid, tag]
            if m and m.window == "last":
                return iter(points[-m.last :])
            if m and m.window == "step":
                return ((s, v) for s, v in points if m.start <= s <= m.end)
            return iter(points)
        sql, args = query(run, tag, m)
        return self.db(run.key).execute(sql + " ORDER BY step", args)

    def page(self, run, tag, start, count):
        """Page finite records, in the same order as the full-series query."""
        archive.check(self.cancel)
        if self.data.csv:
            return self.data.points[run.uid, tag][start : start + count]
        sql, args = query(run, tag, None)
        return self.db(run.key).execute(
            sql + " ORDER BY step LIMIT ? OFFSET ?", args + [count, start]
        )

    def median(self, r, tag, m, n):
        if self.data.csv:
            from statistics import median

            return median(v for _, v in self.rows(r, tag, m)) * m.scale
        # Limit the ordered query to the two middle points; no Python copy of a large curve.
        sql, args = query(r, tag, m)
        middle = self.db(r.key).execute(
            sql + " ORDER BY value LIMIT ? OFFSET ?", args + [2 - n % 2, (n - 1) // 2]
        )
        return sum(v * m.scale / (2 - n % 2) for _, v in middle)
