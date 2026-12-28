"""Small per-server launch ledger. Do not persist argv, raw markers or rule grants."""

import os
import time
from collections import deque


FIELDS = (
    "pid",
    "name",
    "script",
    "start",
    "uid",
    "boot",
    "mode",
    "receipt",
    "cwd",
    "since",
    "ended",
    "running",
    "failed",
    "code",
    "interpreter",
    "has_args",
)
LIMIT = 64


def restore(engine, node):
    key = engine.w.log_key(node)
    if getattr(node, "ledger_key", None) == key:
        return
    if getattr(node, "ledger_key", None) is not None:
        node.launches.clear()
    node.ledger_key = key
    if not node.launches:
        saved = engine.load("jobs/" + key, [])
        if isinstance(saved, list):
            for row in saved[:LIMIT]:
                if (
                    isinstance(row, dict)
                    and row.get("receipt")
                    and row.get("boot")
                    and all(
                        k in row
                        for k in (
                            "pid",
                            "name",
                            "uid",
                            "start",
                            "script",
                            "mode",
                            "since",
                            "running",
                            "cwd",
                        )
                    )
                ):
                    node.launches.append({k: row[k] for k in FIELDS if k in row})


def persist(engine, node):
    engine.save(
        "jobs/" + engine.w.log_key(node),
        [
            {k: row[k] for k in FIELDS if k in row}
            for row in node.launches[:LIMIT]
            if row.get("receipt") and row.get("boot")
        ],
    )


def identity(row):
    return row.get("boot"), row.get("uid"), row["pid"], row["start"]


def reconcile(engine, node, state):
    """Only two complete negative samples can retire a launch."""
    frame = state.frame
    if not frame.get("complete") or not frame.get("boot"):
        state.missing.clear()
        return
    seen = {identity(r) for r in frame["rows"]}
    missing = set()
    dirty = False
    for r in node.launches:
        key = identity(r)
        if not r["running"] or key in seen or r["since"] > state.sample_started:
            continue
        if key in state.missing:
            r.update(running=False, ended=time.time())
            dirty = True
        else:
            missing.add(key)
    state.missing = missing
    if dirty:
        persist(engine, node)
    # Only keep recent traces of the most memory-intensive visible jobs.
    traces = state.job_traces
    groups = sorted(
        (g for g in state.groups.get("job", ()) if is_task(g)),
        key=lambda r: r.get("rss") or 0,
        reverse=True,
    )[:128]
    keys = {x["key"] for x in groups}
    for old in traces.keys() - keys:
        del traces[old]
    for x in groups:
        series = traces.setdefault(x["key"], deque(maxlen=120))
        series.append(
            (
                frame["stamp"],
                *(
                    x[k] / 1024 if x.get(k) is not None else None
                    for k in ("vram", "rss")
                ),
            )
        )


def is_task(r):
    return bool(
        r.get("managed")
        or r.get("script")
        or r.get("launcher")
        or r.get("gpu")
        or r.get("origin") in ("tmux", "nohup", "screen", "Slurm")
        or len(r.get("children", ())) > 1
    )


def combined(node, groups):
    records = {identity(r): r for r in node.launches if r.get("running")}
    linked = set()
    result = []
    for group in groups:
        if not is_task(group):
            continue
        item = group.copy()
        if group.get("managed"):
            record = records.get(identity(group))
            if record:
                item.update(record=record, script=os.path.basename(record["script"]))
                linked.add(identity(record))
        item["status"] = "运行中"
        result.append(item)
    for r in node.launches:
        key = identity(r)
        if key in linked:
            continue
        state = (
            ("待核实" if node.active else "离线")
            if r["running"]
            else ("失败" if r.get("failed") else "已结束")
        )
        result.append(
            dict(
                r,
                script=os.path.basename(r["script"]),
                key=str(key),
                record=r,
                origin=r["mode"],
                status=state,
                member="",
                children=[],
                gpu=None,
                cpu_rate=None,
                vram=None,
                rss=None,
                elapsed=max(0, r.get("ended", r["since"]) - r["since"]) / 60,
            )
        )
    return result


def duration(r):
    if not r.get("elapsed"):
        return "-"
    h, rest = divmod(int(r["elapsed"] * 60), 3600)
    return f"{h:02d}:{rest // 60:02d}:{rest % 60:02d}"
