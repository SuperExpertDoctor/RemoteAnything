"""Read-only, stdlib TensorBoard event reader for SSH and local SFTP streams.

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


# Media are addressed by an event locator, never serialized during polling.
# Keep the event reader standalone: it is also packaged into all three mobile
# clients and run without installing TensorFlow, protobuf or a server agent.
RICH_RECORD = 6 * 1024 * 1024
MEDIA_LIMIT = 5 * 1024 * 1024
RICH_BUDGET = 448 * 1024
PLUGINS = ("histograms", "images", "text", "audio", "hparams")


def _value(data, field, wire=2, default=b""):
    return next((v for f, w, v in _fields(data) if f == field and w == wire), default)


def _strings(tensor, limit=10):
    out = []
    for f, w, v in _fields(tensor):
        if f == 8 and w == 2:
            out.append(v)
            if len(out) >= limit:
                break
    return out


TEXT_PREVIEW = 8192
TEXT_DETAIL = 256 * 1024
TEXT_CELLS = 1024


def _text_item(tensor):
    """Preserve scalar text exactly. Do not guess the shape of a string tensor."""
    pieces = _strings(tensor, TEXT_CELLS + 1)
    if not pieces:
        return
    shape = []
    for f, w, value in _fields(_value(tensor, 2)):
        if f == 3 and value:
            return {
                "text": pieces[0][:TEXT_PREVIEW].decode("utf8", "replace"),
                "partial": True,
            }
        if f == 2 and w == 2:
            shape.append(_value(value, 1, 0, 0))
            if len(shape) > 8:
                break
    parts, lengths = [], []
    left = TEXT_PREVIEW
    for piece in pieces[:TEXT_CELLS]:
        if left < 0:
            break
        part = piece[:left].decode("utf8", "replace")
        parts.append(part)
        lengths.append(len(part))
        left -= len(piece) + 1
    truncated = (
        left < -1
        or len(parts) < len(pieces)
        or bool(shape and math.prod(shape) != len(pieces))
    )
    result = dict(text="\n".join(parts), partial=truncated)
    if len(pieces) > 1:
        result.update(shape=shape or [len(pieces)], lengths=lengths)
    elif (
        truncated
        and len(pieces[0]) > TEXT_PREVIEW
        and (not shape or math.prod(shape) == 1)
    ):
        if len(pieces[0]) <= TEXT_DETAIL:
            result.update(slot=0, format="utf8", bytes=len(pieces[0]))
    return result


def _hparams(plugin):
    start = _value(plugin, 3)
    values = {}
    for f, w, pair in _fields(start):
        if f != 1 or w != 2:
            continue
        key = _value(pair, 1)[:120].decode("utf8", "replace")
        if not key:
            continue
        for n, t, val in _fields(_value(pair, 2)):
            if n == 2 and t == 1:
                value = struct.unpack("<d", val)[0]
                if not math.isfinite(value):
                    continue
            elif n == 3 and t == 2:
                value = val[:180].decode("utf8", "replace")
            elif n == 4 and t == 0:
                value = bool(val)
            else:
                continue
            values[key] = value
        if len(values) >= 64:
            break
    return values


def _packed(data, field, fmt="d"):
    values = []
    size = struct.calcsize("<" + fmt)
    for f, w, v in _fields(data):
        if f != field or w not in (2, 1 if size == 8 else 5):
            continue
        if len(v) % size or len(v) // size + len(values) > 12288:
            raise ValueError("invalid bins")
        values.extend(x[0] for x in struct.iter_unpack("<" + fmt, v))
    return values


def _histogram(data, tensor):
    if tensor:
        typ = _value(data, 1, 0, 0)
        if typ not in (1, 2):
            return
        fmt, field = _TYPES[typ]
        values = _packed(data, 4, fmt) or _packed(data, field, fmt)
        if len(values) % 3 or not values:
            return
        triples = list(zip(values[::3], values[1::3], values[2::3]))
        low, high = triples[0][0], triples[-1][1]
    else:
        low = struct.unpack("<d", _value(data, 1, 1, b"\0" * 8))[0]
        high = struct.unpack("<d", _value(data, 2, 1, b"\0" * 8))[0]
        limits = _packed(data, 6)
        weights = _packed(data, 7)
        if not limits or len(limits) != len(weights) or len(weights) > 4096:
            return
        # SummaryWriter may retain an empty bucket ending below the minimum
        # to describe the first real bin's lower limit.
        first = low if weights[0] else limits[0]
        triples = zip([first] + limits, limits, weights)
    if not math.isfinite(high - low) or low > high:
        return
    samples = []
    for a, b, n in triples:
        if not math.isfinite(n) or n < 0 or math.isnan(a) or math.isnan(b) or b < a:
            return
        if n > 0:
            if b < low or a > high:
                return
            samples.append((max(a, low), min(b, high), n))
    total = sum(x[2] for x in samples)
    if not samples or not math.isfinite(total):
        return
    # Re-bin by overlap, not by index. Old-format buckets are not equidistant.
    bins = [0.0] * 32
    probs = (0.1, 0.25, 0.5, 0.75, 0.9)
    quant = []
    acc = 0.0
    for a, b, n in samples:
        frac = n / total
        while len(quant) < 5 and acc + frac >= probs[len(quant)]:
            quant.append(a + (b - a) * min(1, max(0, (probs[len(quant)] - acc) / frac)))
        acc += frac
        if high <= low:
            bins[16] += frac
        elif b <= a:
            bins[min(31, max(0, int((a - low) / (high - low) * 32)))] += frac
        else:
            left = (a - low) / (high - low) * 32
            right = (b - low) / (high - low) * 32
            if right <= left:
                bins[min(31, int(left))] += frac
            else:
                for k in range(max(0, int(left)), min(32, math.ceil(right))):
                    bins[k] += (
                        frac * max(0, min(k + 1, right) - max(k, left)) / (right - left)
                    )
    return dict(
        low=low,
        high=high,
        total=total,
        bins=[round(v, 6) for v in bins],
        q=quant + [high] * (5 - len(quant)),
    )


def _media(raw):
    if raw.startswith((b"GIF87a", b"GIF89a")):
        return "video", "gif"
    if raw.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image", "png"
    if raw.startswith(b"\xff\xd8\xff"):
        return "image", "jpeg"
    if raw[:4] == b"RIFF" and raw[8:12] == b"WAVE":
        return "audio", "wav"
    if raw[:4] == b"RIFF" and raw[8:12] == b"WEBP":
        return "image", "webp"
    return None, None


def _binaries(item):
    legacy = _value(item, 4) or _value(item, 6)
    if legacy:
        yield _value(legacy, 4)
    else:
        tensor = _value(item, 8)
        # TF2 images include width and height as the first two strings.
        for value in _strings(tensor):
            if _media(value)[0]:
                yield value


def _rich_items(item, plugins, run):
    tag = (_value(item, 1) or _value(item, 7))[:1024].decode("utf8", "replace")
    if not tag:
        return
    meta = _value(_value(item, 9), 1)
    name = _value(meta, 1)[:64].decode("utf8", "replace")
    key = run + "\0" + tag
    if name in PLUGINS and len(key) < 256 and len(plugins) < 384:
        plugins[key] = name
    if not name:
        name = plugins.get(key, "")
    tensor = _value(item, 8)
    old = _value(item, 5)
    if name == "hparams" or tag.startswith("_hparams_/"):
        params = _hparams(_value(meta, 2))
        if params:
            yield "hparams", "hparams", params
    elif old or name == "histograms":
        hist = _histogram(old or tensor, not old)
        if hist:
            yield tag, "histogram", hist
    elif name == "text" or tag.endswith("/text_summary"):
        result = _text_item(tensor)
        if result:
            yield tag, "text", result
    elif (
        _value(item, 4) or _value(item, 6) or (tensor and _value(tensor, 1, 0, 0) == 7)
    ):
        for slot, raw in enumerate(_binaries(item)):
            kind, fmt = _media(raw)
            if kind:
                yield (
                    tag + (("/" + str(slot)) if slot else ""),
                    kind,
                    {
                        "bytes": len(raw),
                        "format": fmt,
                        "slot": slot,
                    },
                )


def _summary_items(payload):
    for f, w, summary in _fields(payload):
        if f == 5 and w == 2:
            for field, wire, item in _fields(summary):
                if field == 1 and wire == 2:
                    yield item


def fetch_media(request, fs):
    import base64

    loc = request["media"]
    key = loc["file"]
    pos = int(loc["offset"])
    index = int(loc["index"])
    slot = int(loc["slot"])
    if (
        pos < 0
        or not 0 <= index < MAX_TAGS
        or not 0 <= slot < 10
        or not isinstance(key, str)
    ):
        raise ValueError("invalid locator")
    # Resolve via discovery so a forged/stale locator cannot escape its logdir
    # or read an unrelated file. Verify record length, both CRCs and media type.
    files = _discover(
        fs,
        fs.resolve(request["path"]),
        bool(request.get("recursive", True)),
        {"inaccessible": 0, "limited": 0},
        time.monotonic() + 5,
    )
    if key not in files:
        raise FileNotFoundError()
    path, attr = files[key]
    with fs.open(path) as stream:
        if pos + 16 > attr.st_size:
            raise ValueError("stale locator")
        stream.seek(pos)
        header = stream.read(12)
        if len(header) != 12:
            raise ValueError("short record")
        length, crc = struct.unpack("<QI", header)
        if length > RICH_RECORD or masked_crc(header[:8]) != crc:
            raise ValueError("invalid length")
        payload = stream.read(length)
        if (
            len(payload) != length
            or stream.read(4).hex() != loc["crc"]
            or struct.pack("<I", masked_crc(payload)).hex() != loc["crc"]
        ):
            raise ValueError("stale media")
    item = next((x for i, x in enumerate(_summary_items(payload)) if i == index), None)
    if item:
        if loc.get("format") == "utf8":
            tensor = _value(item, 8)
            plugin = _value(_value(_value(item, 9), 1), 1)
            if (
                slot != 0
                or plugin not in (b"", b"text")
                or _value(tensor, 1, 0, 0) != 7
            ):
                raise ValueError("invalid text")
            parts = _strings(tensor, 2)
            if (
                len(parts) != 1
                or len(parts[0]) != loc["bytes"]
                or len(parts[0]) > TEXT_DETAIL
            ):
                raise ValueError("stale text")
            return {
                "data": base64.b64encode(parts[0]).decode("ascii"),
                "format": "utf8",
            }
        for i, raw in enumerate(_binaries(item)):
            if i != slot:
                continue
            kind, fmt = _media(raw)
            if len(raw) > MEDIA_LIMIT:
                return {"error": "large"}
            if kind and fmt == loc["format"] and len(raw) == loc["bytes"]:
                return {"data": base64.b64encode(raw).decode("ascii"), "format": fmt}
    raise ValueError("missing media")


def parse_event(data, rich=None):
    wall, step, start, scalars = 0.0, 0, False, []
    index = 0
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
                    if index >= MAX_TAGS:
                        raise OverflowError("too many values")
                    scalar = _scalar(item)
                    if not scalar and rich is not None:
                        rich(index, item)
                    index += 1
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
        self.plugins = {}
        self.rich = []
        self.rich_size = 0
        self.multimedia = False
        self.purges = {}
        self.resets = set()
        self.count = 0
        self.tags = sum(map(len, last.values()))
        self.names = sum(_encoded_size(tag) for tags in last.values() for tag in tags)

    def full(self):
        return (
            self.stats["records"] >= MAX_RECORDS
            or self.count >= MAX_POINTS
            or self.rich_size >= RICH_BUDGET
            or len(self.rich) >= 1600
            or self.stats["bytes"] >= self.byte_limit
            or time.monotonic() >= self.deadline
        )

    def extras(self, key, pos, crc, payload, run):
        extracted = []
        size = 0

        def read(index, item):
            nonlocal size
            if size >= RICH_BUDGET or len(extracted) >= 1600:
                self.stats["limited"] += 1
                return
            try:
                for tag, kind, value in _rich_items(item, self.plugins, run):
                    if "slot" in value:
                        value.update(file=key, offset=pos, index=index, crc=crc)
                    entry = dict(run=run, tag=tag, type=kind, value=value)
                    size += len(json.dumps(entry)) + 60
                    if size > RICH_BUDGET:
                        self.stats["limited"] += 1
                        return
                    extracted.append(entry)
            except (
                ValueError,
                TypeError,
                IndexError,
                OverflowError,
                struct.error,
                ZeroDivisionError,
            ):
                self.stats["corrupt"] += 1

        event = parse_event(payload, read)
        self.add(run, *event)
        for entry in extracted:
            entry.update(step=event[0], wall=event[1])
            self.rich.append(entry)
        self.rich_size += size

    def reset(self, run):
        self.rich = [e for e in self.rich if e["run"] != run]
        self.plugins = {
            k: v for k, v in self.plugins.items() if not k.startswith(run + "\0")
        }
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
            self.rich = [e for e in self.rich if e["run"] != run or e["step"] < step]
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


def _read_file(fs, path, cursor, run, batch, key=""):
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
            if length > (RICH_RECORD if batch.multimedia else MAX_RECORD):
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
                if batch.multimedia:
                    batch.extras(key, pos - length - 16, cursor["tail"], payload, run)
                    continue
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
    batch.multimedia = bool(request.get("rich"))
    if batch.multimedia:
        batch.plugins = dict(state.get("plugins", {}))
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
                            fs, files[key][0], cursor, run, batch, key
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
        "state": {
            "files": current,
            "last": batch.last,
            "next": pending,
            **({"plugins": batch.plugins} if batch.multimedia else {}),
        },
        **({"rich": batch.rich} if batch.multimedia else {}),
        "resets": sorted(batch.resets),
        "purges": batch.purges,
        "stats": batch.stats,
    }


def query(request, fs=Local, byte_limit=MAX_BYTES):
    try:
        if "media" in request:
            return fetch_media(request, fs)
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
