"""Rebuildable offline scalar index. SQLite lives beside the original TFRecords."""

from __future__ import annotations

import sqlite3
from contextlib import closing

from .analysis import Group, finite
from .archive import check, params, read_json, safe_path, manifest, MiB

SCHEMA = """
CREATE TABLE points(run TEXT,tag TEXT,step INTEGER,wall REAL,value REAL,PRIMARY KEY(run,tag,step)) WITHOUT ROWID;
CREATE TABLE series(run TEXT,tag TEXT,n INTEGER,PRIMARY KEY(run,tag)) WITHOUT ROWID;
"""


def build(folder, cancel, limit, configs):
    from training import events
    from training.rich_data import flatten, merge
    from .archive import write_json

    rich = {}
    request = {"path": (folder / "events").as_posix(), "rich": True}
    warnings = set()
    hparams = {}
    check(cancel)
    with closing(sqlite3.connect(folder / "index.sqlite3")) as db:
        db.executescript(SCHEMA)
        # The entire staging directory is disposable until the atomic swap.
        db.execute("PRAGMA journal_mode=OFF")
        db.execute("PRAGMA max_page_count=" + str(max(1, limit // 4096)))
        db.execute("PRAGMA cache_size=-4096")
        while True:
            check(cancel)
            page = events.scan(request)
            for record in page["rich"]:
                if record["type"] == "hparams":
                    record["value"] = params(record["value"])
            rich = merge(rich, page["rich"], set(page["resets"]), page["purges"])
            for key in (
                "corrupt",
                "partial",
                "limited",
                "skipped",
                "nonfinite",
                "inaccessible",
            ):
                if page["stats"][key]:
                    warnings.add(key)
            for run in page["resets"]:
                db.execute("DELETE FROM points WHERE run=?", (run,))
                hparams.pop(run, None)
            for run, purge in page["purges"].items():
                for tag, step in purge.items():
                    if tag == "*":
                        db.execute(
                            "DELETE FROM points WHERE run=? AND step>=?", (run, step)
                        )
                    else:
                        db.execute(
                            "DELETE FROM points WHERE run=? AND tag=? AND step>=?",
                            (run, tag, step),
                        )
            for run, tags in page["points"].items():
                for tag, points in tags.items():
                    db.executemany(
                        "INSERT OR REPLACE INTO points VALUES (?,?,?,?,?)",
                        (
                            (
                                run,
                                tag,
                                step,
                                wall if finite(wall) else 0,
                                v if finite(v) else None,
                            )
                            for step, wall, v in points
                        ),
                    )
            for record in page["rich"]:
                if record["type"] == "hparams":
                    hparams[record["run"]] = params(record["value"])
            if not page["backlog"]:
                break
            if request.get("state") == page["state"]:
                raise ValueError("事件读取没有进展，请检查源文件")
            request["state"] = page["state"]
        db.execute(
            "INSERT INTO series SELECT run,tag,count(*) FROM points GROUP BY run,tag"
        )
        scalar_count = db.execute("SELECT COUNT(DISTINCT tag) FROM series").fetchone()[
            0
        ]
        db.commit()
    for run in page["runs"]:
        merged = dict(configs.get(".", {}))
        if run != ".":
            for n in range(1, len(run.split("/")) + 1):
                merged.update(configs.get("/".join(run.split("/")[:n]), {}))
        merged.update(hparams.get(run, {}))
        hparams[run] = params(merged)
    write_json(folder / "summaries.json", flatten(rich))
    return sorted(warnings), hparams, scalar_count


def read(
    folder,
    identity,
    cancel=None,
    budget=60000,
    tags=None,
    steps=(),
    *,
    observations=False,
):
    """Load a fixed-size preview, retaining full tails at requested comparison steps."""
    meta = manifest(folder)
    params_map = read_json(folder / "parameters.json")
    resources = read_json(folder / "resources.json", 24 * MiB)
    if observations:
        path = safe_path(folder, "observations.json")
        if path.is_file():
            from .runstate import validate

            records = read_json(path, 24 * MiB)
            if not isinstance(records, dict):
                raise ValueError("运行记录无效")
            for name, record in records.items():
                validate(record)
                if name != record["name"]:
                    raise ValueError("运行记录无效")
            meta["observations"] = records
    index = safe_path(folder, "index.sqlite3")
    points = {}
    with closing(
        sqlite3.connect(index.as_uri() + "?mode=ro&immutable=1", uri=True)
    ) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("PRAGMA query_only=1")
        db.execute("PRAGMA cache_size=-2048")
        db.set_progress_handler(lambda: int(bool(cancel and cancel.is_set())), 20000)
        series = list(
            db.execute("SELECT run,tag,n FROM series ORDER BY run,tag LIMIT 4097")
        )
        meta["tags"] = sorted({t for _, t, _ in series})
        series = [row for row in series if tags is None or row[1] in tags]
        cap = max(8, budget // max(1, len(series)))
        for run, tag, n in series:
            check(cancel)
            if n <= cap:
                records = db.execute(
                    "SELECT step,wall,value FROM points WHERE run=? AND tag=? ORDER BY step",
                    (run, tag),
                ).fetchall()
            else:
                # A decimated trajectory is only for display. Preserve the last
                # five real measurements at each budget for exact statistics.
                stride = (n + cap - 1) // cap
                records = dict(
                    (s, (s, t, v))
                    for s, t, v in db.execute(
                        "SELECT step,wall,value FROM (SELECT step,wall,value,row_number() OVER(ORDER BY step) AS i FROM points WHERE run=? AND tag=?) WHERE (i-1)%?=0",
                        (run, tag, stride),
                    )
                )
                for step in {None, *steps}:
                    rows = db.execute(
                        "SELECT step,wall,value FROM points WHERE run=? AND tag=? AND step<=? ORDER BY step DESC LIMIT 5",
                        (run, tag, step if step is not None else 2**63 - 1),
                    )
                    records.update((row[0], row) for row in rows)
                records = [records[k] for k in sorted(records)]
                meta["sampled"] = True
            points[run, tag] = records
    return Group(
        identity,
        meta["name"],
        points,
        params_map,
        resources,
        meta["origin"],
        "archived",
        meta,
    )
