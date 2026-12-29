"""Deterministic, bounded Text Summary presentation. Inputs are always data."""

from dataclasses import dataclass, field
import json
import math
import re

MAX_FIELDS = 1024
MAX_COLS = 32
MAX_CELLS = 4096
MAX_DEPTH = 24
MAX_DETAIL = 256 * 1024
_MISSING = object()


@dataclass
class Document:
    raw: str
    kind: str = "普通文本"
    warning: str = ""
    fields: dict = field(default_factory=dict)
    headers: tuple = ()
    rows: list = field(default_factory=list)


def plain(v):
    if v is _MISSING:
        return "-"
    if isinstance(v, str):
        return v or '""'
    return json.dumps(v, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def _pairs(pairs):
    out = dict(pairs)
    if len(out) != len(pairs):
        raise ValueError("duplicate field")
    return out


def _validate(value, level=0):
    if level > MAX_DEPTH:
        raise ValueError("deep")
    if isinstance(value, (dict, list)):
        if len(value) > MAX_CELLS:
            raise ValueError("large")
        children = value.values() if isinstance(value, dict) else value
        if isinstance(value, dict):
            for k in value:
                if not k.strip() or len(k) > 512:
                    raise ValueError("invalid field")
                k.encode("utf8")
        for child in children:
            _validate(child, level + 1)
    elif isinstance(value, float) and not math.isfinite(value):
        raise ValueError("non-finite")
    elif isinstance(value, str):
        value.encode("utf8")


def _flatten(data, target, prefix=()):
    for k, v in data.items():
        name = prefix + (k,)
        if type(v) is dict and v:
            _flatten(v, target, name)
        else:
            target[name] = v
        if len(target) > MAX_FIELDS:
            raise ValueError("large")


def _matrix(raw, rows, kind):
    width = len(rows[0])
    if (
        not 0 < width <= MAX_COLS
        or len(rows) * width > MAX_CELLS
        or len(rows) > MAX_FIELDS
        or any(len(row) != width for row in rows)
    ):
        raise ValueError("shape")
    return Document(
        raw, kind, headers=tuple(str(i + 1) for i in range(width)), rows=rows
    )


def _tensor(raw, payload):
    shape, lengths = payload.get("shape"), payload.get("lengths")
    if (
        type(shape) is not list
        or len(shape) not in (1, 2)
        or any(type(n) is not int or n < 1 for n in shape)
        or type(lengths) is not list
        or not 1 <= len(lengths) <= MAX_FIELDS
        or math.prod(shape) != len(lengths)
    ):
        raise ValueError("shape")
    width = shape[-1] if len(shape) == 2 else 1
    parts, pos = [], 0
    for n in lengths:
        if type(n) is not int or n < 0 or pos + n > len(raw):
            raise ValueError("shape")
        parts.append(raw[pos : pos + n])
        pos += n + 1
    if "\n".join(parts) != raw:
        raise ValueError("cells")
    return _matrix(
        raw, [parts[i : i + width] for i in range(0, len(parts), width)], "文本张量"
    )


def _markdown(lines):
    if not 2 <= len(lines) <= MAX_FIELDS + 2 or not all("|" in line for line in lines):
        return

    def cells(line):
        row = line.strip().removeprefix("|").removesuffix("|")
        return [s.strip().replace(r"\|", "|") for s in re.split(r"(?<!\\)\|", row)]

    header, align = cells(lines[0]), cells(lines[1])
    if (
        not 2 <= len(header) <= MAX_COLS
        or not all(header)
        or len(header) != len(align)
        or len(lines) * len(header) > MAX_CELLS
        or not all(re.fullmatch(":?-{3,}:?", token) for token in align)
    ):
        return
    rows = [cells(line) for line in lines[2:]]
    if rows and all(len(row) == len(header) for row in rows):
        return tuple(header), rows


def parse(payload):
    raw = payload["text"]
    if payload.get("partial", len(raw.encode("utf8", "replace")) >= 4096):
        return Document(raw, "截断预览", "仅读取了部分内容，保留原文。")
    if len(raw) > MAX_DETAIL:
        return Document(raw, warning="文本超过表格预览上限。")
    if "lengths" in payload:
        try:
            return _tensor(raw, payload)
        except (ValueError, TypeError):
            return Document(raw, warning="无法确认文本张量的表格结构。")
    text = raw.strip().lstrip("\ufeff").strip()
    if text.startswith(("{", "[")):
        try:
            v = json.loads(text, object_pairs_hook=_pairs)
            _validate(v)
            if isinstance(v, dict) and v:
                fields = {}
                _flatten(v, fields)
                return Document(raw, "JSON 对象", fields=fields)
            if isinstance(v, list) and v and len(v) <= MAX_FIELDS:
                if all(type(row) is dict for row in v):
                    keys = tuple(dict.fromkeys(key for row in v for key in row))
                    if (
                        keys
                        and len(keys) <= MAX_COLS
                        and len(keys) * len(v) <= MAX_CELLS
                    ):
                        rows = [[row.get(k, _MISSING) for k in keys] for row in v]
                        return Document(raw, "JSON 对象数组", headers=keys, rows=rows)
                elif all(type(row) is list for row in v):
                    return _matrix(raw, v, "JSON 矩阵")
                elif all(type(row) not in (list, dict) for row in v):
                    return _matrix(raw, [[item] for item in v], "JSON 数组")
            return Document(raw, "JSON", "当前内容适合按原文查看。")
        except (ValueError, RecursionError, OverflowError):
            return Document(raw, warning="无法可靠解析 JSON，保留原文。")
    lines = text.splitlines()
    table = _markdown(lines)
    if table:
        return Document(raw, "Markdown 表格", headers=table[0], rows=table[1])
    # Recognise only flat config lines. Never evaluate YAML tags or embedded code.
    if 2 <= len(lines) <= MAX_FIELDS:
        pairs = [
            re.fullmatch(
                r"([a-zA-Z_][a-zA-Z0-9_.-]{0,127}):[ \t]+([^!#|>&*\[\]{}][^\n]*)", s
            )
            for s in lines
        ]
        if all(pairs):
            fields = {(p[1],): p[2] for p in pairs}
            if len(fields) == len(pairs):
                return Document(raw, "键值配置", fields=fields)
    return Document(raw)


def compare(documents):
    """Paths use tuples so a literal key 'a.b' cannot collide with a/b."""
    paths = dict.fromkeys(path for doc in documents for path in doc.fields)
    if len(paths) > MAX_FIELDS:
        return None
    result = []
    for path in paths:
        values = [d.fields.get(path, _MISSING) for d in documents]

        def signature(value):
            if value is _MISSING:
                return None
            return json.dumps(
                value, sort_keys=True, ensure_ascii=False, separators=(",", ":")
            )

        base = signature(values[0])
        changes = [False] + [signature(v) != base for v in values[1:]]
        values = [plain(v) for v in values]
        if any(changes):
            # Keep the difference between a number and a numeric string visible.
            for i, d in enumerate(documents):
                if isinstance(d.fields.get(path), str):
                    values[i] = json.dumps(d.fields[path], ensure_ascii=False)
        result.append((path, values, changes))
    return result
