"""Read-only, stdlib TensorBoard scalar reader for SSH and local SFTP streams.

The SSH host runs this file verbatim. Each request/response is one ASCII JSON
line. The caller owns the cursor and only advances it after a complete response.
"""

import json
import math
import os
import posixpath
import re
import stat
import struct
import sys
import time
from collections import deque

MAX_RECORD = 2 * 1024 * 1024
MAX_BYTES = 8 * 1024 * 1024
MAX_RECORDS = 12000
MAX_POINTS = 16000
MAX_FILES = 512
MAX_TAGS = 4096
MAX_NAMES = 384 * 1024
MAX_REQUEST = 4 * 1024 * 1024
MAX_RESPONSE = 8 * 1024 * 1024
PREFIX = b"RA_EVENTS "


def _crc_entry(n):
    for _ in range(8):
        n = (n >> 1) ^ (0x82F63B78 if n & 1 else 0)
    return n


_CRC_TABLE = tuple(map(_crc_entry, range(256)))


def masked_crc(data):
    """TFRecord uses masked Castagnoli CRC, distinct from zlib.crc32."""
    crc = 0xFFFFFFFF
    for byte in data:
        crc = _CRC_TABLE[(crc ^ byte) & 255] ^ (crc >> 8)
    crc ^= 0xFFFFFFFF
    return (((crc >> 15) | (crc << 17)) + 0xA282EAD8) & 0xFFFFFFFF


def _varint(data, start):
    value = 0
    for i in range(10):
        if start + i >= len(data):
            break
        byte = data[start + i]
        value |= (byte & 127) << (i * 7)
        if byte < 128 and value < 1 << 64:
            return value, start + i + 1
    raise ValueError("invalid varint")


def _signed(number, bits):
    high = 1 << (bits - 1)
    return (number & (high - 1)) - (number & high)


def _fields(data):
    """Only walk explicitly selected protobuf submessages. Never recurse."""
    pos = 0
    while pos < len(data):
        key, pos = _varint(data, pos)
        wire = key & 7
        if key < 8 or key >= 1 << 32:
            raise ValueError("invalid field")
        if wire == 0:
            value, pos = _varint(data, pos)
        else:
            if wire == 2:
                length, pos = _varint(data, pos)
            elif wire in (1, 5):
                length = 8 if wire == 1 else 4
            else:
                raise ValueError("unknown wire type")
            if length > len(data) - pos:
                raise ValueError("short field")
            value = data[pos : pos + length]
            pos += length
        yield key >> 3, wire, value


# TensorFlow DataType -> struct code, corresponding repeated TensorProto field.
_TYPES = {
    1: ("f", 5),
    2: ("d", 6),
    3: ("i", 7),
    4: ("B", 7),
    5: ("h", 7),
    6: ("b", 7),
    9: ("q", 10),
    10: ("?", 11),
    14: ("H", 13),
    17: ("H", 7),
    19: ("e", 13),
    22: ("I", 16),
    23: ("Q", 17),
}


def _singleton(shape):
    for field, wire, value in _fields(shape):
        if field == 3 and value:  # unknown_rank
            return False
        if (
            field == 2
            and wire == 2
            and not any(f == 1 and w == 0 and x == 1 for f, w, x in _fields(value))
        ):
            return False
    return True


def _tensor(data):
    dtype = 0
    content = None
    values = {}
    for field, wire, value in _fields(data):
        if field == 1 and wire == 0:
            dtype = value
        elif field == 2 and wire == 2 and not _singleton(value):
            return None
        elif field == 4 and wire == 2:
            content = value
        elif field in (5, 6, 7, 10, 11, 13, 16, 17):
            if field in values:
                return None
            values[field] = (wire, value)
    if dtype not in _TYPES:
        return None
    fmt, field = _TYPES[dtype]
    if not content:
        if field not in values:
            return None
        wire, raw = values[field]
        if field in (5, 6):
            if wire not in (2, 5 if field == 5 else 1):
                return None
            content = raw
        else:
            if wire == 2:
                integer, end = _varint(raw, 0)
                if end != len(raw):
                    return None
            elif wire == 0:
                integer = raw
            else:
                return None
            if field != 13:
                if fmt in "bhiq":
                    integer = _signed(integer, 8 * struct.calcsize("<" + fmt))
                return float(integer)
            content = struct.pack("<H", integer & 65535)
    if len(content) != struct.calcsize("<" + fmt):
        return None
    if dtype == 14:  # bfloat16 stores the high half of a float32
        return struct.unpack("<f", b"\0\0" + content)[0]
    return float(struct.unpack("<" + fmt, content)[0])


def _scalar(data):
    tag = node = b""
    number = None
    for field, wire, value in _fields(data):
        if field == 1 and wire == 2:
            tag = value
        elif field == 7 and wire == 2:
            node = value
        elif field == 2 and wire == 5:
            number = struct.unpack("<f", value)[0]
        elif field == 8 and wire == 2:
            number = _tensor(value)
    if number is not None and (tag or node):
        return (tag or node).decode("utf8", "replace"), number


def parse_event(data):
    wall, step, start, scalars = 0.0, 0, False, []
    for field, wire, value in _fields(data):
        if field == 1 and wire == 1:
            wall = struct.unpack("<d", value)[0]
            if not math.isfinite(wall):
                raise ValueError("invalid wall time")
        elif field == 2 and wire == 0:
            step = _signed(value, 64)
        elif field == 7 and wire == 2:
            start = any(f == 1 and w == 0 and x == 1 for f, w, x in _fields(value))
        elif field == 5 and wire == 2:
            for f, w, item in _fields(value):
                if f == 1 and w == 2:
                    scalar = _scalar(item)
                    if scalar:
                        scalars.append(scalar)
                        if len(scalars) > MAX_TAGS:
                            raise OverflowError("too many values")
    return step, wall, start, scalars


def _encoded_size(text):
    return len(json.dumps(text))


class Local:
    """The same scanner can use any read-only filesystem with these operations."""

    resolve = staticmethod(os.path.expanduser)
    stat = staticmethod(os.stat)

    @staticmethod
    def entries(path):
        with os.scandir(path) as items:
            for item in items:
                try:
                    attr = item.stat(follow_symlinks=False)
                except OSError:
                    attr = None
                yield item.name, attr

    @staticmethod
    def open(path):
        return open(path, "rb", buffering=65536)


def _discover(fs, root, recursive, stats, deadline):
    attr = fs.stat(root)
    if stat.S_ISREG(attr.st_mode):
        return {posixpath.basename(root): (root, attr)}
    if not stat.S_ISDIR(attr.st_mode):
        raise ValueError("invalid path")

    files = {}
    folders = deque([""])
    directories, entries, names = 1, 0, 0
    while folders:
        if time.monotonic() >= deadline:
            stats["limited"] += 1
            break
        relative = folders.popleft()
        base = posixpath.join(root, relative) if relative else root
        try:
            for name, info in fs.entries(base):
                entries += 1
                if entries > 50000 or time.monotonic() >= deadline:
                    stats["limited"] += 1
                    return files
                if not name or name in (".", "..") or "/" in name:
                    continue
                if info is None or not info.st_mode:
                    stats["inaccessible"] += 1
                    continue
                key = posixpath.join(relative, name)
                if stat.S_ISDIR(info.st_mode) and recursive:
                    if directories >= 1024 or key.count("/") >= 32 or len(key) > 4096:
                        stats["limited"] += 1
                        continue
                    directories += 1
                    folders.append(key)
                elif (
                    stat.S_ISREG(info.st_mode)
                    and "tfevents" in name
                    and not name.endswith((".profile-empty", ".tmp"))
                ):
                    names += _encoded_size(key)
                    if len(files) >= MAX_FILES or names > MAX_NAMES:
                        stats["limited"] += 1
                        return files
                    files[key] = (posixpath.join(base, name), info)
        except (PermissionError, FileNotFoundError):
            if not relative:
                raise
            stats["inaccessible"] += 1
    return files


def _run(key):
    return posixpath.dirname(key) or "."


def _event_order(key):
    # A writer's numeric suffix .10 follows .9, even within the same second.
    return [
        int(part) if i % 2 else part
        for i, part in enumerate(re.split(r"([0-9]+)", key))
    ]


def _info(attr):
    stamp = getattr(attr, "st_mtime_ns", None)
    if stamp is None:
        stamp = int(attr.st_mtime or 0) * 1000000000
    inode = f"{attr.st_dev}:{attr.st_ino}" if hasattr(attr, "st_ino") else ""
    return {
        "id": inode,
        "stamp": stamp,
        "size": attr.st_size,
        "pos": 0,
        "tail": "",
        "partial": False,
    }


def _changed(old, new):
    return (
        old["id"] != new["id"]
        or old["size"] > new["size"]
        or old["size"] == new["size"]
        and old["stamp"] != new["stamp"]
    )


class _Batch:
    """Collapse a restarted suffix within this batch and mark cached rows for purge."""

    def __init__(self, last, byte_limit, deadline):
        self.last = last
        self.deadline = deadline
        self.byte_limit = byte_limit
        self.stats = {
            "bytes": 0,
            "records": 0,
            "corrupt": 0,
            "skipped": 0,
            "partial": 0,
            "nonfinite": 0,
            "inaccessible": 0,
            "limited": 0,
        }
        self.points = {}
        self.purges = {}
        self.resets = set()
        self.count = 0
        self.tags = sum(map(len, last.values()))
        self.names = sum(_encoded_size(tag) for tags in last.values() for tag in tags)

    def full(self):
        return (
            self.stats["records"] >= MAX_RECORDS
            or self.count >= MAX_POINTS
            or self.stats["bytes"] >= self.byte_limit
            or time.monotonic() >= self.deadline
        )

    def reset(self, run):
        self.resets.add(run)
        self.purges.pop(run, None)
        self.points.pop(run, None)
        tags = self.last.pop(run, {})
        self.tags -= len(tags)
        self.names -= sum(map(_encoded_size, tags))

    def purge(self, run, tag, step):
        cuts = self.purges.setdefault(run, {})
        cuts[tag] = min(step, cuts.get(tag, step))
        tags = self.points.get(run, {})
        for name in tags if tag == "*" else (tag,):
            series = tags.get(name)
            while series and series[-1][0] >= step:
                series.pop()

    def add(self, run, step, wall, start, scalars):
        last = self.last.setdefault(run, {})
        if start:
            self.purge(run, "*", step)
            for name, previous in last.items():
                if previous >= step:
                    last[name] = step - 1
        for tag, value in scalars:
            if tag not in last:
                length = _encoded_size(tag)
                if (
                    self.tags >= MAX_TAGS
                    or length > 4096
                    or self.names + length > MAX_NAMES
                ):
                    self.stats["limited"] += 1
                    continue
                self.tags += 1
                self.names += length
            elif step < last[tag]:
                self.purge(run, tag, step)
            last[tag] = step
            if not math.isfinite(value):
                self.stats["nonfinite"] += 1
                value = str(value)
            self.points.setdefault(run, {}).setdefault(tag, []).append(
                (step, wall, value)
            )
            self.count += 1


def _resync(stream, pos, size):
    """Search for a fresh checksummed header after damage, keeping 11 bytes overlap."""
    stream.seek(pos + 1)
    chunk = stream.read(min(65536, size - pos - 1))
    i = 0
    while i + 12 <= len(chunk):
        match = chunk.find(b"\0\0\0\0", i + 4)
        if match == -1 or match + 8 > len(chunk):
            break
        i = match - 4
        if masked_crc(chunk[i : i + 8]) == struct.unpack_from("<I", chunk, i + 8)[0]:
            return pos + 1 + i
        i += 1
    return pos + 1 + max(0, len(chunk) - 11)


class _Replaced(Exception):
    pass


def _read_file(fs, path, cursor, run, batch):
    pos, size = cursor["pos"], cursor["size"]
    stats = batch.stats
    cursor["partial"] = False
    with fs.open(path) as stream:
        # Detect truncate-and-regrow even when a writer reuses the same inode.
        tail = bytes.fromhex(cursor["tail"])
        stream.seek(pos - len(tail))
        if tail and stream.read(len(tail)) != tail:
            raise _Replaced()
        while pos < size and not batch.full():
            if size - pos < 12:
                cursor["partial"] = True
                break
            header = stream.read(12)
            if len(header) != 12:
                raise _Replaced()
            length, check = struct.unpack("<QI", header)
            if masked_crc(header[:8]) != check:
                stats["corrupt"] += 1
                target = _resync(stream, pos, size)
                stats["bytes"] += target - pos
                pos = target
                stream.seek(pos)
                cursor["tail"] = ""
                continue
            if length + 16 > size - pos:
                cursor["partial"] = True
                break
            pos += length + 16
            stats["records"] += 1
            if length > MAX_RECORD:
                stream.seek(pos)
                stats["bytes"] += 12
                stats["skipped"] += 1
                cursor["tail"] = ""
                continue
            data = stream.read(length + 4)
            if len(data) != length + 4:
                raise _Replaced()
            # Keep only the trailer CRC, never any bytes from the event body.
            cursor["tail"] = data[-4:].hex()
            stats["bytes"] += length + 16
            payload = data[:-4]
            if masked_crc(payload) != struct.unpack_from("<I", data, length)[0]:
                stats["corrupt"] += 1
                continue
            try:
                event = parse_event(payload)
            except ValueError:
                stats["corrupt"] += 1
            except OverflowError:
                stats["limited"] += 1
            else:
                batch.add(run, *event)
    cursor["pos"] = pos
    if cursor["partial"]:
        stats["partial"] += 1
    return pos < size and not cursor["partial"]


def scan(request, fs=Local, byte_limit=MAX_BYTES):
    """Discover files, read a bounded page, then atomically return its next cursor."""
    path = request["path"]
    if (
        not isinstance(path, str)
        or not path.strip()
        or len(path) > 4096
        or "\0" in path
    ):
        raise ValueError("invalid path")
    state = request.get("state") or {}
    previous = state.get("files", {})
    last = {run: tags.copy() for run, tags in state.get("last", {}).items()}
    # Reserve time for file reads even on a high-latency directory listing.
    deadline = time.monotonic() + 10
    batch = _Batch(last, byte_limit, deadline)
    files = _discover(
        fs, fs.resolve(path), request.get("recursive", True), batch.stats, deadline - 5
    )
    current = {key: _info(attr) for key, (_, attr) in files.items()}
    groups = {}
    for key in sorted(files, key=_event_order):
        groups.setdefault(_run(key), []).append(key)
    # Partial discovery cannot prove deletions. Preserve missing cursors in
    # that case, but never let their number grow across repeated partial scans.
    if batch.stats["limited"] or batch.stats["inaccessible"]:
        names = sum(map(_encoded_size, current))
        for key in previous.keys() - files.keys():
            names += _encoded_size(key)
            if len(current) < MAX_FILES and names <= MAX_NAMES:
                current[key] = previous[key]
            else:
                batch.reset(_run(key))
    else:
        for key in previous.keys() - files.keys():
            batch.reset(_run(key))
    for run, keys in groups.items():
        inserted = False
        for key in keys:
            old = previous.get(key)
            if not old:
                inserted = True
                continue
            cursor = current[key]
            # A late arrival before a consumed file changes the restart order.
            if _changed(old, cursor) or (inserted and old["pos"]):
                batch.reset(run)
                break
            cursor.update(
                pos=old["pos"],
                tail=old["tail"],
                partial=old["partial"] and old["size"] == cursor["size"],
            )

    runs = sorted(groups)
    resume = state.get("next")
    pivot = runs.index(resume) if resume in groups else 0
    pending = None
    for index, run in enumerate(runs[pivot:] + runs[:pivot], pivot):
        keys = groups[run]
        before = batch.stats["bytes"]
        for attempt in range(2):
            if run in batch.resets:
                for key in keys:
                    current[key] = _info(files[key][1])
            try:
                for key in keys:
                    cursor = current[key]
                    if cursor["partial"]:
                        batch.stats["partial"] += 1
                        continue
                    if cursor["pos"] >= cursor["size"]:
                        continue
                    try:
                        more = batch.full() or _read_file(
                            fs, files[key][0], cursor, run, batch
                        )
                    except (PermissionError, FileNotFoundError):
                        batch.stats["inaccessible"] += 1
                        continue
                    if more:
                        # Let other runs make progress during a long replay.
                        if pending is None:
                            advanced = int(batch.stats["bytes"] > before)
                            pending = runs[(index + advanced) % len(runs)]
                        break
            except _Replaced:
                if attempt:
                    raise OSError("file changed during read")
                batch.reset(run)
                continue
            break

    return {
        "points": batch.points,
        "files": len(files),
        "runs": runs,
        "backlog": pending is not None,
        "state": {"files": current, "last": batch.last, "next": pending},
        "resets": sorted(batch.resets),
        "purges": batch.purges,
        "stats": batch.stats,
    }


def query(request, fs=Local, byte_limit=MAX_BYTES):
    try:
        return scan(request, fs, byte_limit)
    except FileNotFoundError:
        return {"error": "missing"}
    except PermissionError:
        return {"error": "permission"}
    except (KeyError, ValueError, TypeError, AttributeError, OverflowError):
        return {"error": "invalid"}
    except OSError:
        return {"error": "read"}


def main():
    while True:
        line = sys.stdin.buffer.readline(MAX_REQUEST + 1)
        if not line or len(line) > MAX_REQUEST:
            break
        try:
            result = query(json.loads(line))
        except (ValueError, RecursionError):
            result = {"error": "invalid"}
        data = json.dumps(result, separators=(",", ":"), allow_nan=False).encode(
            "ascii"
        )
        if len(data) > MAX_RESPONSE:
            data = b'{"error":"large"}'
        sys.stdout.buffer.write(PREFIX + data + b"\n")
        sys.stdout.buffer.flush()


if __name__ == "__main__":
    main()
