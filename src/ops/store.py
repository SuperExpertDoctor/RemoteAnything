"""Bounded per-endpoint SQLite store. All I/O takes place off the UI thread."""

import csv
import json
import os
import sqlite3
import tempfile
import time
from contextlib import contextmanager, nullcontext
from datetime import datetime, timezone
from pathlib import Path


def encode(x):
    return json.dumps(x, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def clock(t):
    return (
        datetime.fromtimestamp(t, timezone.utc)  # noqa: UP017 - Python 3.10
        .astimezone()
        .isoformat(timespec="seconds")
        if t
        else ""
    )


SCHEMA = """
PRAGMA auto_vacuum=INCREMENTAL;
BEGIN;
CREATE TABLE IF NOT EXISTS proc(
  id INTEGER PRIMARY KEY, ident TEXT UNIQUE, job TEXT, uid INTEGER, pid INTEGER,
  name TEXT, owner TEXT, cwd TEXT, member TEXT, script TEXT, origin TEXT, evidence TEXT,
  launcher TEXT, session TEXT, since REAL, first REAL, last REAL, missing REAL, ended REAL, state TEXT,kind TEXT, entity TEXT);
CREATE INDEX IF NOT EXISTS ptime ON proc(last,since);
CREATE TABLE IF NOT EXISTS sample(
  p INTEGER NOT NULL, t INTEGER NOT NULL, span REAL, cpu REAL, rss REAL, vram REAL,
  gpu TEXT, util REAL, peak_rss REAL, peak_vram REAL, n INTEGER,j INTEGER,peak_cpu REAL,peak_cards INTEGER,cpu_span REAL,rss_n INTEGER,vram_n INTEGER,raw INTEGER,
  PRIMARY KEY(p,t)) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS stime ON sample(t);
CREATE TABLE IF NOT EXISTS events(
  id TEXT PRIMARY KEY, t REAL, status TEXT, data TEXT, analysis TEXT, tokens TEXT);
CREATE INDEX IF NOT EXISTS event_status ON events(status,t);
CREATE TABLE IF NOT EXISTS audit(t REAL, id TEXT, note TEXT, outcome TEXT);
CREATE INDEX IF NOT EXISTS atime ON audit(t);
CREATE INDEX IF NOT EXISTS aid ON audit(id,t);
CREATE TABLE IF NOT EXISTS gaps(begin REAL, finish REAL, reason TEXT);
CREATE TABLE IF NOT EXISTS meta(name TEXT PRIMARY KEY,value TEXT);
"""


class Cards:
    def __init__(self):
        self.cards = {}

    def step(self, v):
        if v and v != "{}":
            for k, n in json.loads(v).items():
                if k not in self.cards or (n or 0) > (self.cards[k] or 0):
                    self.cards[k] = n

    def finalize(self):
        return encode(self.cards) if self.cards else None


@contextmanager
def database(path, readonly=False):
    path = Path(path)
    if not readonly:
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    db = sqlite3.connect(
        path.resolve().as_uri() + "?mode=ro" if readonly else str(path),
        uri=readonly,
        timeout=8,
    )
    db.row_factory = sqlite3.Row
    db.create_aggregate("card_peak", 1, Cards)
    db.create_function("card_count", 1, lambda x: len(json.loads(x)) if x else None)
    try:
        if not readonly:
            # Start one transaction for the schema and migrations. Committing each
            # DDL separately makes first use slow and can leave a partial store.
            db.executescript(SCHEMA)
            if "tokens" not in {
                r["name"] for r in db.execute("PRAGMA table_info(events)")
            }:
                db.execute("ALTER TABLE events ADD COLUMN tokens TEXT")
            if not db.execute("PRAGMA user_version").fetchone()[0]:
                # First-run migration for pre-release sample stores. Old data
                # carries only PID evidence and is never relabelled as a task.
                existing = {r["name"] for r in db.execute("PRAGMA table_info(proc)")}
                if "kind" not in existing:
                    db.execute("ALTER TABLE proc ADD COLUMN kind TEXT DEFAULT 'pid'")
                    db.execute("ALTER TABLE proc ADD COLUMN entity TEXT")
                    db.execute("UPDATE proc SET entity=ident")
                    db.execute(
                        "UPDATE proc SET ident=json_array(kind,entity,member,job)"
                    )
                columns = {r["name"] for r in db.execute("PRAGMA table_info(sample)")}
                for field in (
                    "j INTEGER",
                    "peak_cpu REAL",
                    "peak_cards INTEGER",
                    "cpu_span REAL",
                    "rss_n INTEGER",
                    "vram_n INTEGER",
                    "raw INTEGER",
                ):
                    if field.split()[0] not in columns:
                        db.execute("ALTER TABLE sample ADD COLUMN " + field)
                if "raw" not in columns:
                    db.execute("""UPDATE sample SET peak_cpu=CASE WHEN n=1 THEN cpu END,
                       peak_cards=CASE WHEN n=1 THEN card_count(gpu) END,
                       cpu_span=CASE WHEN cpu IS NOT NULL THEN span ELSE 0 END,
                       rss_n=CASE WHEN rss IS NOT NULL THEN n ELSE 0 END,
                       vram_n=CASE WHEN vram IS NOT NULL THEN n ELSE 0 END,raw=(n=1)""")
                # A second executescript would commit the schema prematurely.
                db.execute(
                    "CREATE INDEX IF NOT EXISTS s_job ON sample(j,t) WHERE j IS NOT NULL"
                )
                db.execute(
                    "CREATE INDEX IF NOT EXISTS p_entity ON proc(entity,kind,last)"
                )
                db.execute("CREATE INDEX IF NOT EXISTS p_role ON proc(kind,last,id)")
                db.execute("PRAGMA user_version=1")
            db.commit()
            if os.name != "nt":
                os.chmod(path, 0o600)
        db.execute("PRAGMA cache_size=-2048")
        with db:
            yield db
    finally:
        db.close()


def simulate(path, rule, now=None):
    """Read raw samples only. No notifications, action callbacks or writes during trial."""
    from itertools import groupby

    from . import domain as d

    if not Path(path).is_file():
        return 0
    now = time.time() if now is None else now
    after, until = now - 86400, now + 1
    if any(cond[0] == "disk" for cond in rule["conditions"]):
        raise ValueError("目录空间仅支持当前样本试算")
    with database(path, True) as db:
        # A single scan in time order, bounded by the live collection limit. Exclude
        # downsampled points and flagged incomplete frames from the proof window.
        rows = db.execute(
            """
            SELECT t, p.entity AS key, p.pid, p.job, p.member, p.name, p.script,
                   p.launcher,p.origin,p.cwd,p.since,s.span,s.rss,s.vram,s.gpu,s.util,s.cpu AS cpu_rate
            FROM sample s INDEXED BY stime JOIN proc p ON p.id=s.p
            WHERE t>=? AND t<? AND p.kind='pid' AND s.raw=1 ORDER BY t
        """,
            (after, until),
        )
        gaps = iter(
            db.execute(
                "SELECT begin,finish FROM gaps WHERE finish>=? ORDER BY begin", (after,)
            )
        )
        gap = next(gaps, None)
        hits = set()
        spans = {}
        for stamp, group in groupby(rows, lambda r: r["t"]):
            while gap and gap["finish"] < stamp:
                gap = next(gaps, None)
                spans.clear()
            if gap and gap["begin"] < stamp:
                spans.clear()
                continue
            batch = []
            for line in group:
                r = dict(line)
                r.update(
                    stamp=stamp,
                    group=int(r["job"].split("/")[-2]),
                    elapsed=max(0, (stamp - r["since"]) / 60),
                    gpu=json.loads(r["gpu"]) if r["gpu"] else None,
                )
                batch.append(r)
            streak = {}
            for item in d.aggregate(batch, rule["scope"]):
                k = item["key"]
                if k in hits or d.matches(rule, item) is not True:
                    continue
                since = (
                    spans.get(k, stamp)
                    if all(p["span"] > 0 for p in item["children"])
                    else stamp
                )
                if stamp - since >= rule["hold"]:
                    hits.add(k)
                else:
                    streak[k] = since
            spans = streak
    return len(hits)


def case_log(path, ident):
    if not Path(path).is_file():
        return []
    with database(path, True) as db:
        return [
            dict(x)
            for x in db.execute(
                "SELECT t,note,outcome FROM audit WHERE id=? ORDER BY t DESC LIMIT 32",
                (ident,),
            )
        ]


def quota_for(path, options):
    """Share the global budget between managed databases. Never trim unrelated files."""
    import re

    total = max(16, options.get("max_total", 2048)) * 2**20
    cap = max(8, options.get("quota", 512)) * 2**20
    files = [
        f
        for f in Path(path).parent.glob("server-*.sqlite3")
        if re.fullmatch(r"server-[A-Za-z0-9._-]+-[a-f0-9]{16}\.sqlite3", f.name)
        and not f.is_symlink()
        and f.is_file()
        and f.stat().st_nlink == 1
    ]
    return max(2**20, min(cap, total // max(1, len(files)))), files


def byte_size(db, active_only=False):
    pages = db.execute("PRAGMA page_count").fetchone()[0]
    if active_only:
        pages -= db.execute("PRAGMA freelist_count").fetchone()[0]
    return pages * db.execute("PRAGMA page_size").fetchone()[0]


def shrink(db, budget):
    """Expire older samples first. Bound event-only stores even when sampling is off."""
    for _ in range(40):
        used = byte_size(db, True)
        if used <= budget * 0.94:
            return
        lo, hi = db.execute("SELECT min(t),max(t) FROM sample").fetchone()
        fraction = max(0.15, 1 - budget * 0.83 / used)
        if lo is not None and lo < hi:
            target = lo + max(1, int((hi - lo) * fraction))
            db.execute("DELETE FROM sample WHERE t<?", (target,))
            db.execute("DELETE FROM proc WHERE last<?", (target,))
            db.execute("DELETE FROM gaps WHERE finish<?", (target,))
            continue
        removed = 0
        for table, cond in (
            ("events", "status NOT IN ('等待退出','核验中')"),
            ("audit", "1"),
            ("gaps", "1"),
        ):
            n = db.execute(f"SELECT count(*) FROM {table} WHERE {cond}").fetchone()[0]
            if n > 1:
                order = "finish" if table == "gaps" else "t"
                removed += db.execute(
                    f"DELETE FROM {table} WHERE rowid IN (SELECT rowid FROM {table} WHERE {cond} ORDER BY {order},rowid LIMIT ?)",
                    (min(n - 1, max(1, int(n * fraction))),),
                ).rowcount
        if not removed:
            return


def fit(db, limit):
    if byte_size(db) > limit:
        shrink(db, limit)
        db.commit()
        db.execute("VACUUM")


def enforce_total(path, opt):
    """Apply the limit to old endpoints too, including when one went offline."""
    limit, files = quota_for(path, opt)
    for f in files:
        if f == Path(path) or f.stat().st_size <= limit:
            continue
        with database(f, True) as db:
            tables = {
                row[0]
                for row in db.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                )
            }
            if not {"sample", "proc", "events", "audit", "gaps", "meta"} <= tables:
                continue
        with database(f) as db:
            fit(db, limit)


def mark_gap(db, start, finish, reason):
    db.execute("INSERT INTO gaps VALUES(?,?,?)", (start, finish, reason))
    db.execute(
        "UPDATE proc SET state='unknown',missing=NULL WHERE state IN ('live','missing')"
    )


def ingest(path, rows, stamp, complete, opt):
    t = int(stamp)
    maintain = False
    with database(path) as db:
        db.execute("BEGIN IMMEDIATE")
        meta = dict(db.execute("SELECT name,value FROM meta"))
        last = int(meta.get("last") or 0)
        if last and (
            not complete
            or t - last > max(2.5 * opt["interval"], opt["interval"] + 6)
            or t < last
        ):
            mark_gap(
                db,
                min(last, t),
                max(last, t),
                "不完整采样" if not complete else "断采或时钟变化",
            )
        # A lost or truncated sample never proves that a process has exited.
        # Each task has an independent identity. A single-process task points at
        # its PID sample instead of keeping a second copy of the same numbers.
        from .domain import aggregate

        def upsert(r, kind):
            entity = r["key"]
            ident = encode((kind, entity, r["member"], r["job"]))
            return db.execute(
                """INSERT INTO proc(ident,job,uid,pid,name,owner,cwd,member,script,
                 origin,evidence,launcher,session,since,first,last,state,kind,entity)
                VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,'live',?,?)
                ON CONFLICT(ident) DO UPDATE SET last=excluded.last,state='live',missing=NULL,ended=NULL,
                origin=CASE WHEN proc.evidence='record' OR excluded.origin='unknown' THEN proc.origin ELSE excluded.origin END,
                evidence=CASE WHEN proc.evidence='record' OR excluded.origin='unknown' THEN proc.evidence ELSE excluded.evidence END,
                session=CASE WHEN proc.session='' THEN excluded.session ELSE proc.session END
                RETURNING id""",
                (
                    ident,
                    r["job"],
                    r["uid"],
                    r["pid"],
                    r["name"],
                    r["user"],
                    r["cwd"],
                    r["member"],
                    r["script"],
                    r["origin"],
                    r["evidence"],
                    r.get("launcher", ""),
                    (r.get("tmux") or {}).get("session", ""),
                    r["since"],
                    t,
                    t,
                    kind,
                    entity,
                ),
            ).fetchone()[0]

        def put(p, r, job):
            cpu = r["cpu_rate"]
            cards = r["gpu"]
            dt = round(r["dt"], 2)
            db.execute(
                """INSERT OR REPLACE INTO sample(p,t,span,cpu,rss,vram,gpu,util,peak_rss,
                peak_vram,n,j,peak_cpu,peak_cards,cpu_span,rss_n,vram_n,raw)
                VALUES(?,?,?,?,?,?,?,?,?,?,1,?,?,?,?,?,?,1)""",
                (
                    p,
                    t,
                    dt,
                    cpu,
                    r["rss"],
                    r["vram"],
                    encode(cards) if cards is not None else None,
                    r["util"],
                    r["rss"],
                    r["vram"],
                    job,
                    cpu,
                    len(cards) if cards is not None else None,
                    dt if cpu is not None else 0,
                    int(r["rss"] is not None),
                    int(r["vram"] is not None),
                ),
            )

        for group in aggregate(rows, "job"):
            job = upsert(group, "job")
            shared = len(group["children"]) == 1
            for r in group["children"]:
                put(upsert(r, "pid"), r, job if shared else None)
            if not shared:
                put(job, group, job)
        db.execute(
            """UPDATE proc AS p SET state='remapped',missing=NULL
                    WHERE last<? AND state IN ('live','missing','unknown') AND EXISTS
                    (SELECT 1 FROM proc q WHERE q.entity=p.entity AND q.kind=p.kind AND q.last=?)""",
            (t, t),
        )
        if complete:
            db.execute(
                "UPDATE proc SET state='gone', ended=missing WHERE last<? AND state='missing'",
                (t,),
            )
            db.execute(
                "UPDATE proc SET state='missing',missing=? WHERE last<? AND state IN ('live','unknown')",
                (t, t),
            )
        db.execute("INSERT OR REPLACE INTO meta VALUES('last',?)", (str(t),))
        if (
            t - int(meta.get("maintenance", 0)) >= 300
            or t < last
            or byte_size(db) > quota_for(path, opt)[0]
        ):
            maintain = True
            trim(db, t, opt, quota_for(path, opt)[0])
            db.execute("INSERT OR REPLACE INTO meta VALUES('maintenance',?)", (str(t),))
            db.commit()
            db.execute("PRAGMA incremental_vacuum(512)")
            if Path(path).stat().st_size > quota_for(path, opt)[0]:
                db.execute("VACUUM")
    if maintain:
        enforce_total(path, opt)


def trim(db, t, opt, budget=None):
    cutoff = t - max(1, opt["days"]) * 86400
    db.execute("DELETE FROM sample WHERE t<?", (cutoff,))
    db.execute("DELETE FROM proc WHERE last<?", (cutoff,))
    db.execute("DELETE FROM gaps WHERE finish<?", (cutoff,))
    # Bound raw storage; roll older complete minutes into weighted means and maxima.
    last = int(dict(db.execute("SELECT name,value FROM meta")).get("folded", 0))
    boundary = int(t - opt.get("raw_hours", 24) * 3600) // 60 * 60
    if boundary > last:
        db.execute(
            """CREATE TEMP TABLE blocks AS SELECT p,min(t),sum(span),
           sum(cpu*cpu_span)/NULLIF(sum(cpu_span),0),
           sum(rss*rss_n)/NULLIF(sum(rss_n),0),sum(vram*vram_n)/NULLIF(sum(vram_n),0),
           card_peak(gpu),max(util),max(peak_rss),max(peak_vram),sum(n),j,
           max(peak_cpu),max(peak_cards),sum(cpu_span),sum(rss_n),sum(vram_n),0
           FROM sample WHERE t>=? AND t<? GROUP BY p,j,t/60""",
            (last, boundary),
        )
        db.execute("DELETE FROM sample WHERE t>=? AND t<?", (last, boundary))
        db.execute("INSERT OR REPLACE INTO sample SELECT * FROM blocks")
        db.execute("DROP TABLE blocks")
        db.execute("INSERT OR REPLACE INTO meta VALUES('folded',?)", (str(boundary),))
    for table in ("events", "audit"):
        db.execute(
            f"DELETE FROM {table} WHERE t<?", (t - opt.get("retention", 180) * 86400,)
        )
    shrink(db, budget or max(8, opt.get("quota", 512)) * 2**20)


def query(db, params, offset=0, limit=100):
    start, end = params["from"], params["to"]
    kind = "job" if params.get("kind") == "job" else "pid"
    col = "j" if kind == "job" else "p"
    args = [kind, start, end]
    cond = ["p.kind=?", "p.last>=?", "p.first<?"]
    if params.get("started"):
        cond += ["p.since>=?", "p.since<?"]
        args.extend([start, end])
    for key in ("origin", "member", "state"):
        if params.get(key):
            cond.append("p." + key + "=?")
            args.append(params[key])
    if params.get("q"):
        cond.append(
            "instr(lower(p.name||' '||p.script||' '||p.cwd||' '||p.member||' '||p.owner||' '||p.pid||' '||p.session),lower(?))>0"
        )
        args.append(params["q"])
    if params.get("ids"):
        ids = params["ids"][:500]
        cond.append("p.id IN (" + ",".join("?" * len(ids)) + ")")
        args.extend(ids)
    # Page metadata first. Only the requested processes incur sample scans.
    cond.append(
        f"EXISTS(SELECT 1 FROM sample s WHERE s.{col}=p.id AND s.t>=? AND s.t<?)"
    )
    sql = f"""WITH page AS MATERIALIZED (
       SELECT p.* FROM proc p WHERE {" AND ".join(cond)}
       ORDER BY last DESC,id DESC LIMIT ? OFFSET ?)
       SELECT p.*,max(s.peak_rss) AS rss_peak,max(s.peak_vram) AS vram_peak,
        sum(s.cpu_span*s.cpu)/nullif(sum(s.cpu_span),0) AS cpu_mean,
        max(s.peak_cpu) cpu_peak,sum(s.rss*s.rss_n)/nullif(sum(s.rss_n),0) rss_mean,
        sum(s.vram*s.vram_n)/nullif(sum(s.vram_n),0) vram_mean,card_peak(s.gpu) cards,
        max(s.peak_cards) card_count,sum(s.span) observed,sum(s.n) samples,
        min(s.t) obs_begin,max(s.t) obs_end
        FROM page p CROSS JOIN sample s ON p.id=s.{col} AND s.t>=? AND s.t<?
        GROUP BY p.id ORDER BY p.last DESC,p.id DESC"""
    for item in db.execute(sql, args + [start, end, limit, offset, start, end]):
        row = dict(item)
        for k in ("cpu_mean", "rss_mean", "vram_mean"):
            if row[k] is not None:
                row[k] = round(row[k], 2)
        duration = min(end, row["ended"] or params.get("now", time.time())) - max(
            start, row["since"]
        )
        row["coverage"] = (
            round(min(100, row["observed"] * 100 / duration), 1)
            if duration > 0
            else None
        )
        yield row


def read(path, params, offset=0, limit=101):
    if not Path(path).exists():
        return [], [], None
    with database(path, True) as db:
        gaps = [
            tuple(x)
            for x in db.execute(
                "SELECT * FROM gaps WHERE finish>=? AND begin<? ORDER BY begin DESC LIMIT 256",
                (params["from"], params["to"]),
            )
        ]
        oldest = db.execute("SELECT min(t) FROM sample").fetchone()[0]
        return list(query(db, params, offset, limit)), gaps, oldest


def points(path, ident, a, b, width=600, kind="pid"):
    col = "j" if kind == "job" else "p"
    span = max(1, (b - a) // width)
    with database(path, True) as db:
        return [
            tuple(x)
            for x in db.execute(
                f"""SELECT min(t),max(peak_rss),max(peak_vram),avg(cpu),max(t)
           FROM sample WHERE {col}=? AND t>=? AND t<? GROUP BY cast((t-?)/? as integer) ORDER BY 1 LIMIT 1200""",
                (ident, a, b, a, span),
            )
        ]


PENDING = ("待复核", "等待退出", "未完成", "待核实", "核验中")
REVIEWABLE = ("待复核", "待核实", "未完成")
PENDING_SQL = "status IN (" + ",".join("?" for _ in PENDING) + ")"


def keywords(e):
    return (
        " ".join(
            str(e.get(k, ""))
            for k in ("id", "title", "task", "member", "pid", "origin")
        ).casefold()
        + " "
        + " ".join(r["name"].casefold() for r in e.get("rules", ()))
    )


def investigate(path, offset=0, ident="", scope=0, query=""):
    """Filter and locate a notification across all pages in a single read snapshot."""
    if not Path(path).is_file():
        return [], 0, (0, 0, 0)
    with database(path, True) as db:
        db.execute("BEGIN")
        where, values = "", []
        if query.strip():
            db.create_function("event_keywords", 1, lambda s: keywords(json.loads(s)))
            col = (
                "coalesce(tokens,event_keywords(data))"
                if "tokens"
                in {r["name"] for r in db.execute("PRAGMA table_info(events)")}
                else "event_keywords(data)"
            )
            where = " WHERE instr(" + col + ",?)>0"
            values = [query.strip().casefold()]
        total, opened = db.execute(
            "SELECT count(*),coalesce(sum(" + PENDING_SQL + "),0) FROM events" + where,
            (*PENDING, *values),
        ).fetchone()
        counts = (total, opened, total - opened)
        if scope:
            where += (
                (" AND " if where else " WHERE ")
                + ("" if scope == 1 else "NOT ")
                + PENDING_SQL
            )
            values.extend(PENDING)
        order = (
            " ORDER BY (status='等待退出') DESC,("
            + PENDING_SQL
            + ") DESC,t DESC,rowid DESC"
        )
        args = (*values, *PENDING)
        if ident:
            found = db.execute(
                "SELECT rank FROM (SELECT id,row_number() OVER ("
                + order
                + ")-1 AS rank FROM events"
                + where
                + ") WHERE id=?",
                (*PENDING, *values, ident),
            ).fetchone()
            if found:
                offset = found[0] // 100 * 100
        offset = max(0, min(offset, (counts[scope] - 1) // 100 * 100))
        rows = db.execute(
            "SELECT data,status,analysis FROM events"
            + where
            + order
            + " LIMIT 100 OFFSET ?",
            (*args, offset),
        )
        return (
            [
                dict(
                    json.loads(r["data"]),
                    status=r["status"],
                    analysis=r["analysis"] or "",
                )
                for r in rows
            ],
            offset,
            counts,
        )


def events(path, audit=False, offset=0, q=""):
    if not Path(path).is_file():
        return []
    with database(path, True) as db:
        if audit:
            return [
                dict(r)
                for r in db.execute(
                    """SELECT a.*, EXISTS(SELECT 1 FROM events e WHERE e.id=a.id) linked
                    FROM audit a WHERE ?='' OR instr(lower(a.note||' '||a.id||' '||a.outcome),lower(?))>0
                    ORDER BY a.t DESC,a.rowid DESC LIMIT 101 OFFSET ?""",
                    (
                        q,
                        q,
                        offset,
                    ),
                )
            ]
        return [
            dict(
                json.loads(r["data"]), status=r["status"], analysis=r["analysis"] or ""
            )
            for r in db.execute(
                "SELECT * FROM events ORDER BY t DESC,rowid DESC LIMIT 101 OFFSET ?",
                (offset,),
            )
        ]


def reconcile(path):
    """No stop timer or in-flight verification is inherited after a lost session."""
    if not Path(path).is_file():
        return 0
    with database(path) as db:
        db.execute("BEGIN IMMEDIATE")
        db.execute(
            """INSERT INTO audit SELECT ?, id, '会话已变化', '待核实' FROM events
                     WHERE status IN ('等待退出','核验中','已暂缓')""",
            (time.time(),),
        )
        return db.execute("""UPDATE events SET status='待核实'
                            WHERE status IN ('等待退出','核验中','已暂缓')""").rowcount


def mark_reviewed(path, incident, note):
    """Only acknowledge the exact evidence the user saw. No process action."""
    rid, status = incident["id"], incident["status"]
    if status not in REVIEWABLE or not Path(path).is_file():
        return False
    with database(path) as db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute(
            "SELECT data FROM events WHERE id=? AND status=?", (rid, status)
        ).fetchone()
        if not row:
            return False
        saved = json.loads(row["data"])
        if dict(saved, status=status, analysis="") != dict(incident, analysis=""):
            return False
        record(path, rid, "已复核", note.strip(), status="已复核", _connection=db)
        return True


def accept_analysis(path, event, analysis, mode, outcome, status, token):
    """Compare the exact evidence before changing state, in the same transaction as the audit."""
    if token.is_set() or not Path(path).is_file():
        return False
    with database(path) as db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute(
            "SELECT data,status FROM events WHERE id=?", (event["id"],)
        ).fetchone()
        if (
            not row
            or row["status"] != "待复核"
            or token.is_set()
            or json.loads(row["data"]) != event
        ):
            return False
        record(
            path,
            event["id"],
            mode,
            outcome,
            status=status,
            analysis=analysis,
            _connection=db,
        )
        return True


def withdraw(path, rid, reason):
    if not Path(path).is_file():
        return
    with database(path) as db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT status FROM events WHERE id=?", (rid,)).fetchone()
        if row and row[0] == "等待退出":
            record(path, rid, "取消自动退出", reason, status="待复核", _connection=db)


def claim(path, rid, automatic, pid):
    """Persist a one-shot intent before requesting an exit. Fail closed on stale events."""
    with database(path) as db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT status FROM events WHERE id=?", (rid,)).fetchone()
        expected = (
            ("等待退出",) if automatic else ("待复核", "待核实", "未完成", "等待退出")
        )
        if not row or row[0] not in expected:
            return False
        record(
            path,
            rid,
            "自动请求正常退出" if automatic else "人工请求正常退出",
            str(pid),
            status="核验中",
            _connection=db,
        )
        return True


def record_many(path, changes, opt):
    with database(path) as db:
        db.execute("BEGIN IMMEDIATE")
        for i, (rid, note, result, params) in enumerate(changes):
            record(
                path,
                rid,
                note,
                result,
                **params,
                opt=None if i else opt,
                _connection=db,
            )
        if opt:
            limit = quota_for(path, opt)[0]
            fit(db, limit)


def record(
    path,
    id,
    note,
    result="",
    *,
    event=None,
    status="",
    analysis="",
    opt=None,
    _connection=None,
):
    with database(path) if _connection is None else nullcontext(_connection) as db:
        now = time.time()
        if opt:
            last = db.execute(
                "SELECT value FROM meta WHERE name='audit_trim'"
            ).fetchone()
            if not last or now - float(last[0]) >= 900:
                for name in ("audit", "events"):
                    db.execute(
                        f"DELETE FROM {name} WHERE t<?",
                        (now - opt.get("retention", 180) * 86400,),
                    )
                    db.execute(
                        f"DELETE FROM {name} WHERE rowid IN (SELECT rowid FROM {name} ORDER BY t DESC LIMIT -1 OFFSET 16000)"
                    )
                db.execute(
                    "INSERT OR REPLACE INTO meta VALUES('audit_trim',?)", (str(now),)
                )
        if event:
            db.execute(
                """INSERT INTO events(id,t,status,data,analysis,tokens) VALUES(?,?,?,?,NULL,?)
                ON CONFLICT(id) DO UPDATE SET data=excluded.data, status=excluded.status,tokens=excluded.tokens,analysis=NULL
                WHERE events.status IN ('待复核','等待退出')""",
                (id, now, event["status"], encode(event), keywords(event)),
            )
        if status:
            db.execute(
                "UPDATE events SET status=? WHERE id=? AND status NOT IN ('已结束','已忽略','已取消','已复核') AND NOT (? IN ('已恢复','待核实') AND status IN ('核验中','未完成') AND ? = '自动')",
                (
                    status,
                    id,
                    status,
                    "自动" if note.startswith(("条件", "采样", "证据")) else "人工",
                ),
            )
        if analysis:
            db.execute("UPDATE events SET analysis=? WHERE id=?", (analysis, id))
        db.execute(
            "INSERT INTO audit VALUES(?,?,?,?)",
            (now, id, note[:256], str(result)[:512]),
        )


def clean(path, kind, cutoff, confirm=False):
    if not Path(path).exists():
        return 0
    if kind not in ("history", "events", "audit"):
        raise ValueError("未知数据类型")
    with database(path, not confirm) as db:
        table = "sample" if kind == "history" else kind
        count = db.execute(
            f"SELECT count(*) FROM {table} WHERE t<?"
            + (" AND (j IS NULL OR p!=j)" if kind == "history" else ""),
            (cutoff,),
        ).fetchone()[0]
        if confirm:
            db.execute(f"DELETE FROM {table} WHERE t<?", (cutoff,))
            if kind == "history":
                db.execute("DELETE FROM proc WHERE last<?", (cutoff,))
                db.execute("DELETE FROM gaps WHERE finish<?", (cutoff,))
            db.commit()
            db.execute("VACUUM")
        return count


COLUMNS = {
    "kind": "统计粒度",
    "owner": "Linux 用户",
    "member": "使用者",
    "name": "进程名",
    "pid": "PID",
    "script": "脚本",
    "cwd": "工作目录",
    "origin": "启动方式",
    "evidence": "依据",
    "launcher": "启动器",
    "session": "tmux",
    "job": "任务 ID",
    "since": "启动时间",
    "first": "首次发现",
    "last": "最后存活",
    "ended": "退出时间上界",
    "state": "状态",
    "observed": "观测秒数",
    "coverage": "覆盖率 %",
    "samples": "样本",
    "cpu_mean": "CPU 均值 %",
    "cpu_peak": "CPU 峰值 %",
    "rss_mean": "RSS 均值 MiB",
    "rss_peak": "RSS 峰值 MiB",
    "vram_mean": "显存均值 MiB",
    "vram_peak": "显存峰值 MiB",
    "cards": "逐卡峰值 MiB",
    "card_count": "同时使用卡数峰值",
}


def export(path, params, target, include_samples=False):
    import xlsxwriter

    path = Path(path)
    target = Path(target)
    if not path.exists():
        raise ValueError("所选范围暂无历史")
    ext = target.suffix.casefold()
    if ext not in (".json", ".csv", ".xlsx"):
        raise ValueError("请使用 .xlsx、.csv 或 .json")
    handle, tmp = tempfile.mkstemp(dir=target.parent, suffix=ext)
    os.close(handle)
    count = 0
    try:
        with database(path, True) as db:
            db.execute("BEGIN")
            gaps = [
                dict(g)
                for g in db.execute(
                    "SELECT * FROM gaps WHERE finish>=? AND begin<? LIMIT 10000",
                    (params["from"], params["to"]),
                )
            ]
            with open(
                tmp, "w", encoding="utf-8-sig" if ext == ".csv" else "utf8", newline=""
            ) as f:
                book = None
                if ext == ".xlsx":
                    f.close()
                    book = xlsxwriter.Workbook(
                        tmp,
                        {
                            "constant_memory": True,
                            "strings_to_formulas": False,
                            "strings_to_urls": False,
                        },
                    )
                    head = book.add_format(
                        {"bold": True, "bg_color": "#EBF1FF", "font_color": "#2448B5"}
                    )
                    sheet = book.add_worksheet("进程历史")
                    sheet.set_column(0, len(COLUMNS) - 1, 20)
                    sheet.set_column(11, 14, 30)
                    sheet.freeze_panes(1, 2)
                    sheet.write_row(0, 0, list(COLUMNS.values()), head)
                    extra = book.add_worksheet("区间与断采")
                    extra.set_column(0, 2, 32)
                    extra.write_row(0, 0, ["查询起点", "查询终点", "筛选"], head)
                    extra.write_row(
                        1,
                        0,
                        [
                            clock(params["from"]),
                            clock(params["to"]),
                            "期间启动" if params.get("started") else "期间运行过",
                        ],
                    )
                    extra.write_row(3, 0, ["缺口开始", "缺口结束", "原因"], head)
                    for i, g in enumerate(gaps):
                        extra.write_row(
                            i + 4,
                            0,
                            [clock(g["begin"]), clock(g["finish"]), g["reason"]],
                        )
                elif ext == ".csv":
                    writer = csv.writer(f)
                    writer.writerow(COLUMNS.values())
                else:
                    f.write(
                        '{"gaps":'
                        + encode(gaps)
                        + ',"from":'
                        + str(params["from"])
                        + ',"to":'
                        + str(params["to"])
                        + ',"rows":['
                    )
                try:
                    for row in query(db, params, 0, -1):
                        count += 1
                        if ext == ".json":
                            if count > 1:
                                f.write(",")
                            f.write(encode(row)[:-1])
                            if include_samples:
                                f.write(',"samples_detail":[')
                                for i, item in enumerate(
                                    db.execute(
                                        "SELECT * FROM sample WHERE "
                                        + ("j" if row["kind"] == "job" else "p")
                                        + "=? AND t>=? AND t<? ORDER BY t",
                                        (row["id"], params["from"], params["to"]),
                                    )
                                ):
                                    if i:
                                        f.write(",")
                                    f.write(encode(dict(item)))
                                f.write("]")
                            f.write("}")
                        else:
                            data = [
                                clock(row[k])
                                if k in ("since", "first", "last", "ended")
                                else row[k]
                                for k in COLUMNS
                            ]
                            if book:
                                if count >= 1048575:
                                    raise ValueError(
                                        "超出 Excel 行数限制，请使用 CSV 或缩小时间范围"
                                    )
                                sheet.write_row(count, 0, data)
                            else:
                                writer.writerow(
                                    [
                                        "'" + x
                                        if isinstance(x, str)
                                        and x.lstrip().startswith(("=", "+", "-", "@"))
                                        else x
                                        for x in data
                                    ]
                                )
                    if ext == ".json":
                        f.write("]}")
                finally:
                    if book:
                        book.close()
        if not count:
            raise ValueError("所选范围暂无历史")
        os.replace(tmp, target)
        return count
    finally:
        Path(tmp).unlink(missing_ok=True)
