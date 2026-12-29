"""A run owns observations, not a server or a chart. No Qt or SSH dependencies."""

from __future__ import annotations

import copy
import re
import time
import uuid
from collections import deque
from dataclasses import dataclass, field

from .analysis import finite
from .archive import params

# Seconds, percent of one device, GiB and percent of one CPU core.
DEFAULT = dict(
    interval=5,
    vram=90,
    rss=32,
    cpu=0,
    duration=120,
    stall=300,
    invalid=True,
    exit=True,
    notify=True,
    enabled=True,
    log="",
    config="",
    items=[],
    archive_log=False,
    watch_tag="",
)
TITLES = {
    "vram": "显存持续偏高",
    "rss": "内存持续偏高",
    "cpu": "CPU 持续偏高",
    "exit": "进程已退出",
    "invalid": "指标出现 NaN / Inf",
    "stall": "训练步数停止更新",
    "silent": "指标停止写入",
    "params": "超参数变更",
}
CATEGORIES = {
    "vram": "进程资源",
    "rss": "进程资源",
    "cpu": "进程资源",
    "params": "超参数",
}
MAX_LOG = 2 * 1024 * 1024
MAX_LINES = 2000
MAX_EVENTS = 96
MAX_POINTS = 1440


def identities(items):
    result = []
    seen = set()
    for x in items:
        if not isinstance(x, dict) or not all(
            type(x.get(k)) is int and x[k] >= 0 for k in ("pid", "start", "uid")
        ):
            continue
        if not x.get("boot") or x["pid"] in seen or x["pid"] < 2:
            continue
        seen.add(x["pid"])
        result.append(
            dict(
                pid=x["pid"],
                start=x["start"],
                uid=x["uid"],
                boot=str(x["boot"])[:64],
                name=str(x.get("name", "-"))[:96],
                cwd=str(x.get("cwd", "-"))[:512],
            )
        )
        if len(result) >= 32:
            break
    return sorted(result, key=lambda x: x["pid"])


def options(values=None):
    c = copy.deepcopy(DEFAULT)
    for k, v in (values or {}).items():
        if k == "items" and isinstance(v, list):
            c[k] = identities(v)
        elif k in c and type(v) is type(c[k]):
            if type(v) is int:
                c[k] = min(86400, max(0, v))
            elif isinstance(v, str):
                c[k] = v[:4096]
            else:
                c[k] = v
    c["interval"] = max(2, min(60, c["interval"]))
    c["vram"] = min(100, c["vram"])
    return c


def signature(items):
    return [(x["pid"], x["start"], x["boot"], x["uid"]) for x in items]


def combine(sample, previous):
    """Return a complete sample, with nulls for unavailable channels. CPU is a delta."""
    wall = sample["monotonic"]
    delta = wall - previous.get("monotonic", wall)
    old = {r["pid"]: r for r in previous.get("rows", []) if r.get("state") == "alive"}
    devices, rows = {}, []
    for raw in sample["rows"]:
        row = dict(raw)
        rows.append(row)
        if row["state"] != "alive":
            continue
        prior = old.get(row["pid"])
        row["cpu"] = None
        if (
            delta > 0
            and prior
            and signature([row]) == signature([prior])
            and row["ticks"] >= prior["ticks"]
            and sample["hz"] > 0
        ):
            row["cpu"] = round(
                100 * (row["ticks"] - prior["ticks"]) / sample["hz"] / delta, 2
            )
        for idx, (used, total) in (row.get("gpu") or {}).items():
            if total <= 0 or not finite(total) or not finite(used):
                continue
            dev = devices.setdefault(idx, {"used": 0, "total": total, "pids": []})
            dev["used"] += used
            dev["pids"].append(row["pid"])
    alive = [r for r in rows if r["state"] == "alive"]
    complete = len(alive) == len(rows) and bool(alive)
    cards = complete and all(r.get("gpu") is not None for r in alive)
    return dict(
        rows=rows,
        devices=devices if cards else {},
        cpu=sum(r["cpu"] for r in alive)
        if complete and all(finite(r["cpu"]) for r in alive)
        else None,
        rss=sum(r["rss"] for r in alive) / 1024 if complete else None,
        vram=sum(d["used"] for d in devices.values()) / 1024 if cards else None,
    )


class TextTail:
    """Bounded lines with receive time and byte position. Raw text never goes to preferences."""

    def __init__(self):
        self.cursor = None
        self.lines = deque()
        self.size = self.serial = 0
        self.clipped = self.partial = False
        self.rotations = 0

    def append(self, data, stamp):
        if data.get("rotated"):
            self.rotations += 1
            self.partial = False
        self.cursor = data["cursor"]
        self.clipped |= bool(data.get("clipped"))
        text = data["text"]
        if not text:
            return
        if self.partial and self.lines:
            last = self.lines.pop()
            text = last[2] + text
            self.size -= len(last[2].encode("utf-8"))
        self.partial = not text.endswith("\n")
        # Cap both a single unbroken line and the total number of displayed lines.
        lines = text.splitlines(keepends=True)
        if len(lines) > MAX_LINES:
            self.clipped = True
        for part in lines[-MAX_LINES:]:
            if len(part) > 16384:
                part = "…" + part[-16383:]
                self.clipped = True
            self.serial += 1
            self.lines.append([self.serial, stamp, part, self.rotations])
            self.size += len(part.encode("utf-8"))
        while len(self.lines) > MAX_LINES or self.size > MAX_LOG:
            self.size -= len(self.lines.popleft()[2].encode("utf-8"))
            self.clipped = True

    def nearby(self, stamp, margin=30):
        return [line for line in self.lines if abs(line[1] - stamp) <= margin][-9:]


@dataclass
class Run:
    key: str
    name: str
    cfg: dict = field(default_factory=options)
    id: str = field(default_factory=lambda: uuid.uuid4().hex)
    since: float = field(default_factory=time.time)
    history: deque = field(default_factory=lambda: deque(maxlen=MAX_POINTS))
    versions: list = field(default_factory=list)
    events: list = field(default_factory=list)
    log: TextTail = field(default_factory=TextTail)
    current: dict = field(default_factory=dict)
    previous: dict = field(default_factory=dict)
    pending: dict = field(default_factory=dict)
    unresolved: dict = field(default_factory=dict)
    alerts: list = field(default_factory=list)
    errors: dict = field(default_factory=dict)
    last: float = 0
    last_metric: float = 0
    last_progress: float = 0
    last_write: float = 0
    last_contact: float = 0
    step: int | None = None
    revision: int = 0
    batch: int = 0
    generation: int = -1
    next_sample: float = 0
    next_config: float = 0
    last_snapshot: float = 0
    active: bool = False
    offline: bool = False
    evaluating: bool = False
    dirty: bool = False
    scan_done: bool = False
    cursor_ready: bool = False
    outstanding: bool = False
    waiting: int = 0
    suggestions: list = field(default_factory=list)
    pinned: bool = False
    prior: list = field(default_factory=list)

    def successor(self):
        # Preserve compact evidence, never attach historical PID curves to a new batch.
        new = Run(self.key, self.name)
        if self.events or self.history or self.versions or self.log.lines:
            tags = (
                "stamp",
                "kind",
                "scope",
                "value",
                "limit",
                "step",
                "reviewed",
                "recovered",
                "peak",
                "pids",
            )
            snapshot = dict(
                id=self.id,
                since=self.since,
                last=max(self.last, self.last_metric, self.last_contact),
                pids=[p["pid"] for p in self.cfg["items"]],
                step=self.step,
                events=[{k: e.get(k) for k in tags} for e in self.events[:32]],
            )
            new.prior = [snapshot, *self.prior[:7]]
        else:
            new.prior = self.prior
        return new

    @property
    def params(self):
        return self.versions[-1]["values"] if self.versions else {}

    def changed(self):
        self.dirty = True
        self.revision += 1

    def pause(self):
        self.previous = {}
        self.pending.clear()
        self.last_metric = self.last_progress = self.last_write = 0
        self.cursor_ready = False
        self.evaluating = False
        self.revision += 1

    def configure(self, values):
        cfg = options(values)
        if cfg["log"] != self.cfg["log"]:
            self.log = TextTail()
            self.errors.pop("log", "")
        if cfg["config"] != self.cfg["config"]:
            self.errors.pop("config", "")
        # Revised rules apply to later samples. Do not call a superseded alert recovered.
        for code, event in list(self.unresolved.items()):
            key = event["kind"]
            keys = {"interval", "duration", key}
            if key in ("silent", "stall", "invalid"):
                keys = {"watch_tag", "stall", "invalid"}
            if any(cfg.get(k) != self.cfg.get(k) for k in keys):
                event["superseded"] = True
                self.unresolved.pop(code)
        self.cfg = cfg
        self.pause()
        self.batch += 1
        self.next_sample = self.next_config = 0
        self.changed()

    def parameters(self, values, stamp, source):
        clean = params(values)
        if not clean or (
            self.params == clean and self.versions[-1]["source"] == source
        ):
            return
        version = self.versions[-1]["version"] + 1 if self.versions else 1
        before = self.params
        self.versions.append(
            dict(stamp=stamp, source=source, values=clean, version=version)
        )
        del self.versions[:-32]
        if before and before != clean:
            diff = {
                k: [before.get(k), clean.get(k)]
                for k in sorted(set(clean) | set(before))
                if before.get(k) != clean.get(k)
            }
            self.record("params", stamp, changes=diff)
        self.changed()

    def record(self, kind, stamp, **fields):
        row = dict(
            id=uuid.uuid4().hex,
            kind=kind,
            stamp=stamp,
            step=self.step,
            reviewed=0,
            params=self.versions[-1] if self.versions else {},
            last=stamp,
            recovered=0,
            pids=[p["pid"] for p in self.cfg["items"]],
            **fields,
        )
        self.events.insert(0, row)
        if len(self.events) > MAX_EVENTS:
            # Preserve unresolved incidents preferentially, never let an event storm grow RAM.
            idx = next(
                (
                    i
                    for i in range(len(self.events) - 1, 0, -1)
                    if self.events[i]["kind"] == "params"
                    or self.events[i].get("recovered")
                ),
                len(self.events) - 1,
            )
            dropped = self.events.pop(idx)
            if self.unresolved.get(dropped.get("code")) is dropped:
                self.unresolved.pop(dropped["code"])
        if kind != "params" and self.cfg["notify"] and len(self.alerts) < 8:
            self.alerts.append(row)
        self.changed()
        return row

    def condition(
        self,
        kind,
        stamp,
        value,
        limit,
        seconds=0,
        *,
        scope="",
        pids=None,
        bad=None,
        **info,
    ):
        """Confirmation requires consecutive valid observations on the same identity."""
        code = kind + ":" + scope
        active = self.unresolved.get(code)
        if value is None:
            self.pending.pop(code, None)
            return
        if bad is None:
            bad = value > limit
        if not bad:
            self.pending.pop(code, None)
            if active:
                active.update(recovered=stamp, last=stamp)
                self.unresolved.pop(code)
                self.changed()
            return
        if active:
            active.update(peak=max(active["peak"], value), last=stamp)
            self.changed()
            return
        since, prior, peak = self.pending.get(code, (stamp, stamp, value))
        if stamp < prior or stamp - prior > max(3 * self.cfg["interval"], 12):
            since = stamp
            peak = value
        self.pending[code] = (since, stamp, max(peak, value))
        if stamp - since + 0.001 < seconds:
            return
        self.pending.pop(code)
        row = self.record(
            kind,
            stamp,
            code=code,
            scope=scope,
            value=value,
            limit=limit,
            seconds=seconds,
            start=since,
            peak=max(peak, value),
            **info,
        )
        if pids is not None:
            row["pids"] = pids
        self.unresolved[code] = row

    def resource(self, sample, stamp):
        config = self.cfg
        if [r["pid"] for r in sample["rows"]] != [r["pid"] for r in config["items"]]:
            self.pause()
            self.errors["sample"] = "进程信息暂不可用"
            return
        for i, row in enumerate(sample["rows"]):
            if row["state"] == "alive" and signature([row]) != signature(
                [config["items"][i]]
            ):
                sample["rows"][i] = {"pid": row["pid"], "state": "replaced"}
        if not 0 < stamp - self.last <= max(3 * config["interval"], 12):
            self.pending.clear()
            self.previous = {}
        self.current = combine(sample, self.previous)
        self.previous = sample
        self.last = stamp
        self.errors.pop("sample", "")
        point = {k: self.current[k] for k in ("cpu", "rss", "vram")}
        point.update(
            stamp=stamp,
            gpu={
                i: round(d["used"] * 100 / d["total"], 3)
                for i, d in self.current["devices"].items()
            },
        )
        self.history.append(point)
        if config["exit"]:
            for row in self.current["rows"]:
                bad = row["state"] in ("gone", "replaced")
                self.condition(
                    "exit",
                    stamp,
                    None if row["state"] == "unknown" else int(bad),
                    0,
                    config["interval"] * 0.65,
                    scope=str(row["pid"]),
                    pids=[row["pid"]],
                )
        for key in ("rss", "cpu"):
            if config[key]:
                self.condition(key, stamp, point[key], config[key], config["duration"])
        if config["vram"]:
            seen = set(point["gpu"])
            for idx, value in point["gpu"].items():
                dev = self.current["devices"][idx]
                self.condition(
                    "vram",
                    stamp,
                    value,
                    config["vram"],
                    config["duration"],
                    scope=idx,
                    pids=dev["pids"],
                    used=dev["used"],
                    total=dev["total"],
                )
            for code in list(set(self.pending) | set(self.unresolved)):
                if code.startswith("vram:") and code[5:] not in seen:
                    self.condition(
                        "vram",
                        stamp,
                        0 if finite(point["vram"]) else None,
                        config["vram"],
                        scope=code[5:],
                    )
        self.changed()

    def metrics(self, series, stamp, delta=None, interval=10):
        """Only a fresh poll may advance health clocks. Never alert on an initial import."""
        rows = {tag: v[-1] for tag, v in series.items() if v}
        if not rows:
            self.last_metric = 0
            return
        key = self.cfg["watch_tag"]
        if key and key not in rows:
            self.last_metric = 0
            return
        chosen = [rows[key]] if key else list(rows.values())
        step = max(row[0] for row in chosen)
        wall = max(row[1] for row in chosen)
        reset = (
            not self.last_metric
            or not 0 < stamp - self.last_metric <= max(90, 3 * interval)
            or self.evaluating
        )
        if reset or self.step != step:
            self.last_progress = stamp
        if (
            reset
            or wall > getattr(self, "metric_wall", 0)
            or (delta and (delta.get(key) if key else any(delta.values())))
        ):
            self.last_write = stamp
        self.step, self.last_metric, self.metric_wall = step, stamp, wall
        if self.cfg["invalid"] and not reset:
            for tag, batch in (delta or {}).items():
                if not batch or (key and tag != key):
                    continue
                # A single bad point must survive a later finite point in the same batch.
                invalid = next((r for r in batch if not finite(r[2])), None)
                if invalid:
                    self.condition(
                        "invalid", stamp, 1, 0, scope=tag, invalid_step=invalid[0]
                    )
                if finite(batch[-1][2]):
                    self.condition("invalid", stamp, 0, 0, scope=tag)
        delay = self.cfg["stall"]
        confirmed = self.current.get("rows", [])
        valid = (
            confirmed
            and len(confirmed) == len(self.cfg["items"])
            and all(r["state"] == "alive" for r in confirmed)
            and not any(k in self.errors for k in ("sample", "connection"))
            and abs(stamp - (self.last_contact or self.last))
            <= max(15, 3 * self.cfg["interval"])
        )
        if not valid:
            self.last_progress = self.last_write = stamp
        if delay and not reset and valid:
            silent = stamp - self.last_write
            stalled = stamp - self.last_progress
            self.condition("silent", stamp, silent, delay, bad=silent >= delay)
            self.condition(
                "stall", stamp, stalled, delay, bad=stalled >= delay and silent < delay
            )
        self.revision += 1

    def receive(self, reply):
        stamp = reply["time"]
        self.last_contact = time.time()
        self.errors.pop("connection", None)
        for key in ("log", "config", "sample"):
            if key + "Error" in reply:
                self.errors[key] = reply[key + "Error"]
                if key == "sample":
                    self.pending.clear()
                    self.previous = {}
            elif key in reply:
                self.errors.pop(key, None)
        if "config" in reply:
            self.parameters(reply["config"]["fields"], stamp, self.cfg["config"])
        if "log" in reply:
            log = reply["log"]
            self.log.append(log, stamp)
            if log.get("rotated"):
                self.evaluating = False
                self.last_metric = 0
            if self.cursor_ready and log["text"] and not log.get("rotated"):
                # Explicit transitions only. A historical tail is not a current phase.
                for line in log["text"].splitlines()[-256:]:
                    if re.search(
                        r"(?i)\b(?:evaluation|validation|checkpoint)\s+(?:started|begin|saving)\b|开始评估|开始保存检查点",
                        line,
                    ):
                        self.evaluating = True
                    if re.search(
                        r"(?i)\b(?:evaluation|validation|checkpoint)\s+(?:ended|done|saved|finished)\b|评估完成|检查点保存完成",
                        line,
                    ):
                        self.evaluating = False
                        self.last_metric = 0
            self.cursor_ready = True
        if "sample" in reply:
            self.resource(reply["sample"], stamp)
        self.revision += 1

    def export(self, logs=False, resources=True, config=True):
        # Explicit opt-in controls every raw log byte. Notification text contains no file output.
        result = dict(
            id=self.id,
            name=self.name,
            since=self.since,
            step=self.step,
            cfg={
                **self.cfg,
                "items": self.cfg["items"] if resources else [],
                "config": self.cfg["config"] if config else "",
            },
            prior=self.prior if resources else [],
            pinned=self.pinned,
            history=list(self.history) if resources else [],
            current=self.current if resources else {},
            versions=self.versions if config else [],
            last=self.last if resources else 0,
            events=[
                dict(
                    e,
                    params=e["params"] if config else {},
                    pids=e["pids"] if resources else [],
                )
                for e in self.events
                if (config or e["kind"] != "params")
                and (resources or e["kind"] not in ("rss", "cpu", "vram", "exit"))
            ],
        )
        if logs and self.log.lines:
            result["lines"] = list(self.log.lines)
            result["clipped"] = self.log.clipped
        return copy.deepcopy(result)

    @classmethod
    def load(cls, key, obj, offline=False):
        validate(obj)
        run = cls(key, obj["name"], options(obj.get("cfg")), obj["id"], obj["since"])
        run.prior = obj.get("prior", [])[:8]
        run.pinned = obj.get("pinned") is True
        run.last = obj.get("last", 0)
        run.current = obj.get("current", {})
        run.step = obj.get("step")
        run.history.extend(obj.get("history", [])[-MAX_POINTS:])
        run.versions = obj.get("versions", [])[-32:]
        run.events = obj.get("events", [])[:MAX_EVENTS]
        run.unresolved = {
            r["code"]: r
            for r in run.events
            if r.get("code") and not r.get("recovered") and not r.get("superseded")
        }
        run.offline = offline
        if offline:
            for line in obj.get("lines", [])[-MAX_LINES:]:
                run.log.lines.append(line)
                run.log.serial = line[0]
                run.log.size += len(line[2].encode())
            run.log.clipped = obj.get("clipped", False)
            if run.log.lines:
                run.log.rotations = run.log.lines[-1][3]
        return run


def validate(data):
    """Fail in the I/O worker, before presenting damaged records to a Qt model."""

    def require(test):
        if not test:
            raise ValueError("运行记录无效")

    def time_ok(n):
        return type(n) in (float, int) and 0 <= n < 253402300800

    def array(obj, k, limit):
        xs = obj.get(k, [])
        require(isinstance(xs, list) and len(xs) <= limit)
        return xs

    def version(v):
        require(
            isinstance(v, dict)
            and type(v.get("version")) is int
            and time_ok(v.get("stamp"))
        )
        require(isinstance(v.get("source"), str) and isinstance(v.get("values"), dict))
        require(len(v["values"]) <= 256)

    def event(e, compact):
        require(
            isinstance(e, dict)
            and isinstance(e.get("kind"), str)
            and e["kind"] in TITLES
            and time_ok(e.get("stamp"))
        )
        require(all(type(p) is int for p in array(e, "pids", 32)))
        if compact:
            return
        require(
            isinstance(e.get("id"), str)
            and "step" in e
            and "reviewed" in e
            and "recovered" in e
        )
        require(e["step"] is None or type(e["step"]) is int)
        require(
            time_ok(e["last"]) and time_ok(e["recovered"]) and time_ok(e["reviewed"])
        )
        if e.get("params"):
            version(e["params"])
        if e["kind"] == "params":
            require(
                isinstance(e.get("changes"), dict)
                and all(
                    isinstance(v, list) and len(v) == 2 for v in e["changes"].values()
                )
            )
        else:
            require(isinstance(e.get("code"), str) and isinstance(e.get("scope"), str))
            require(
                all(
                    finite(e.get(k))
                    for k in ("value", "limit", "seconds", "start", "peak")
                )
            )
            if e["kind"] == "vram":
                require(
                    finite(e.get("used")) and finite(e.get("total")) and e["total"] > 0
                )

    try:
        require(isinstance(data, dict) and isinstance(data.get("name"), str))
        require(
            isinstance(data.get("id"), str)
            and re.fullmatch(r"[0-9a-f]{32}", data["id"])
        )
        require(time_ok(data.get("since")) and time_ok(data.get("last", 0)))
        require(data.get("step") is None or type(data["step"]) is int)
        require(
            isinstance(data.get("cfg", {}), dict)
            and isinstance(data.get("current", {}), dict)
        )
        for row in array(data.get("current", {}), "rows", 32):
            require(
                type(row.get("pid")) is int
                and row.get("state") in ("alive", "unknown", "replaced", "gone")
            )
            if row.get("gpu") is not None:
                require(
                    isinstance(row["gpu"], dict)
                    and all(
                        isinstance(pair, list)
                        and len(pair) == 2
                        and all(finite(n) for n in pair)
                        for pair in row["gpu"].values()
                    )
                )
        for p in array(data, "history", MAX_POINTS):
            require(
                time_ok(p["stamp"])
                and all(p[k] is None or finite(p[k]) for k in ("cpu", "rss", "vram"))
            )
            require(all(finite(n) for n in p.get("gpu", {}).values()))
        for v in array(data, "versions", 32):
            version(v)
        for e in array(data, "events", MAX_EVENTS):
            event(e, False)
        for batch in array(data, "prior", 8):
            require(
                time_ok(batch["since"])
                and time_ok(batch["last"])
                and "id" in batch
                and "step" in batch
            )
            require(
                "pids" in batch
                and all(type(p) is int for p in array(batch, "pids", 32))
            )
            for e in array(batch, "events", 32):
                event(e, True)
        size = 0
        for serial, ts, text, rotation in array(data, "lines", MAX_LINES):
            require(
                type(serial) is int
                and time_ok(ts)
                and isinstance(text, str)
                and type(rotation) is int
            )
            size += len(text.encode())
        require(size <= MAX_LOG)
    except (KeyError, TypeError, AttributeError, OverflowError, IndexError) as error:
        raise ValueError("运行记录无效") from error
