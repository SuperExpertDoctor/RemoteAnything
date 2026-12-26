"""Atomic bounded snapshots. Each source has one file and a matching reader cursor."""

import gzip
import hashlib
import json
import math
import tempfile
import threading
import zlib
from pathlib import Path

LOCK = threading.Lock()
LIMIT = 16 * 1024 * 1024


def key(node, job):
    s = node.server
    fields = (s.host.lower(), s.ssh, s.user, job.board.logdir)
    return hashlib.sha256(json.dumps(fields).encode()).hexdigest()


def _validate_cursor(cursor):
    if not isinstance(cursor, dict) or not isinstance(cursor.get("last", {}), dict):
        raise TypeError
    files = cursor.get("files", {})
    if cursor.get("next") is not None and not isinstance(cursor["next"], str):
        raise TypeError
    if not isinstance(files, dict) or len(files) > 512:
        raise ValueError
    for info in files.values():
        if not (
            isinstance(info["size"], int)
            and isinstance(info["pos"], int)
            and 0 <= info["pos"] <= info["size"]
            and isinstance(info["stamp"], int)
            and isinstance(info["id"], str)
            and isinstance(info["partial"], bool)
            and len(bytes.fromhex(info["tail"])) <= min(12, info["pos"])
        ):
            raise ValueError
    for tags in cursor.get("last", {}).values():
        if not isinstance(tags, dict) or not all(
            isinstance(step, int) for step in tags.values()
        ):
            raise ValueError


def load(path):
    try:
        with gzip.open(path, "rb") as stream:
            raw = stream.read(LIMIT + 1)
            if len(raw) > LIMIT:
                raise ValueError
        obj = json.loads(raw)
        _validate_cursor(obj["cursor"])
        ts = float(obj["time"])
        if not math.isfinite(ts) or not 0 <= ts <= 32503680000:
            raise ValueError
        if len(obj["series"]) > 512:
            raise ValueError
        points = {}
        count = 0
        for run, tag, rows in obj["series"]:
            count += len(rows)
            if (
                count > 90000
                or not rows
                or not isinstance(run, str)
                or not isinstance(tag, str)
            ):
                raise ValueError
            series = []
            for step, wall, value in rows:
                if (
                    not isinstance(step, int)
                    or not isinstance(wall, (int, float))
                    or not math.isfinite(wall)
                    or not isinstance(value, (int, float))
                    or (series and step <= series[-1][0])
                ):
                    raise ValueError
                series.append((step, float(wall), float(value)))
            points[run, tag] = series
        return points, obj["cursor"], ts
    except (
        ValueError,
        KeyError,
        OSError,
        TypeError,
        EOFError,
        OverflowError,
        RecursionError,
        zlib.error,
    ):
        return {}, {}, 0


def trim(root, budget):
    if not root.is_dir():
        return
    size = 0
    for path in sorted(
        root.glob("*.scalars.gz"), key=lambda p: p.stat().st_mtime_ns, reverse=True
    ):
        size += path.stat().st_size
        if budget <= 0 or size > budget:
            path.unlink(missing_ok=True)


def save(path, points, cursor, ts, budget, cancel):
    """Serialize immutable snapshots off the GUI thread, superseding older writes."""
    try:
        if cancel.is_set():
            return False
        enc = json.dumps(
            {
                "time": ts,
                "series": [[r, t, v] for (r, t), v in points.items()],
                "cursor": cursor,
            },
            separators=(",", ":"),
        ).encode()
        if len(enc) > LIMIT:
            return False
        data = gzip.compress(enc, compresslevel=1)
        with LOCK:
            if cancel.is_set():
                return False
            path.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
                tmp = Path(stream.name)
            try:
                tmp.write_bytes(data)
                if cancel.is_set():
                    return False
                tmp.replace(path)
                trim(path.parent, budget)
                return True
            finally:
                tmp.unlink(missing_ok=True)
    except (OSError, ValueError, TypeError, OverflowError):
        return False
