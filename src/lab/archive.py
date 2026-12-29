"""Read-only SFTP/local input and transactional, relocatable experiment archives.

Manifests contain no SSH authentication material. Checkpoints are opaque bytes,
never deserialized. A cancelled refresh cannot damage the previous generation.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import posixpath
import re
import shutil
import stat
import threading
import time
import uuid
from functools import wraps
from collections import deque
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path, PurePosixPath, PureWindowsPath

MiB = 1024**2
GiB = 1024**3
CHUNK = 256 * 1024
SCHEMA = 1
MAX_MANIFEST = 8 * MiB
KEY = re.compile(r"[a-f0-9]{64}")
STAMP = re.compile(r"\d{8}-\d{6}-[a-f0-9]{8}")
SECRET = re.compile(
    r"password|passphrase|token|secret|private.?key|api.?key|credential|authorization|bearer|passwd|proxy|cookie|access.?key",
    re.I,
)
WEIGHTS = (
    ".pt",
    ".pth",
    ".ckpt",
    ".safetensors",
    ".onnx",
    ".h5",
    ".bin",
    ".weights",
    ".npz",
)
CONFIGS = {
    "args",
    "config",
    "params",
    "hparams",
    "hyperparameters",
    "train_args",
    "training_args",
    "settings",
    "parameters",
    "hyperparams",
    "options",
    "cfg",
    "hydra",
    "train",
    "flags",
}
_RESERVED = re.compile(r"^(con|prn|nul|aux|com[0-9¹²³]|lpt[0-9¹²³])(\..*)?$", re.I)


class Cancelled(Exception):
    pass


_WRITER = threading.Lock()


def serialized_write(fn):
    """Serialize cleanup, free-space checks and archive replacements in workers."""

    @wraps(fn)
    def guarded(*args, **kwargs):
        with _WRITER:
            check(kwargs.get("cancel"))
            return fn(*args, **kwargs)

    return guarded


def check(cancel):
    if cancel and cancel.is_set():
        raise Cancelled()


def component(name):
    """Require identical interpretation on Linux, Windows and POSIX SFTP."""
    if (
        not isinstance(name, str)
        or not name
        or name in (".", "..")
        or name.endswith((" ", "."))
        or _RESERVED.fullmatch(name)
        or PureWindowsPath(name).drive
        or len(name.encode()) > 255
        or any(c in '\\/:*?"<>|' or ord(c) < 32 for c in name)
    ):
        raise ValueError("文件名不能安全地保存在本机")
    return name


def relative(name):
    if not isinstance(name, str) or len(name) > 4096:
        raise ValueError("归档路径无效")
    return Path(*(component(part) for part in name.split("/")))


def link(path):
    return (
        path.is_symlink()
        or getattr(path, "is_junction", lambda: False)()
        or (
            os.name == "nt"
            and path.exists()
            and bool(
                path.lstat().st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT
            )
        )
    )


def safe_path(base, sub):
    path = base
    for part in relative(sub).parts:
        path = path / part
        if link(path):
            raise ValueError("归档路径不允许使用链接")
    return path


def read_json(path, limit=MAX_MANIFEST):
    if link(path):
        raise ValueError("归档路径不允许使用链接")
    with path.open("rb") as f:
        data = f.read(limit + 1)
    if len(data) > limit:
        raise ValueError("归档索引过大")
    return json.loads(data)


def write_json(path, data, limit=MAX_MANIFEST):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    raw = json.dumps(
        data, ensure_ascii=False, allow_nan=False, separators=(",", ":")
    ).encode()
    if len(raw) > limit:
        raise ValueError("归档索引过大")
    tmp = path.with_name("." + uuid.uuid4().hex + ".tmp")
    try:
        with tmp.open("xb") as f:
            if os.name != "nt":
                os.fchmod(f.fileno(), 0o600)
            f.write(raw)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def version(root, identity):
    key, sep, stamp = identity.partition("@")
    if not KEY.fullmatch(key) or (sep and not STAMP.fullmatch(stamp)):
        raise ValueError("归档标识无效")
    if link(root):
        raise ValueError("归档路径不允许使用链接")
    return safe_path(root, key + ("/snapshots/" + stamp if sep else "/current"))


def endpoint(user="", host="", port=None):
    """Only public SSH routing fields belong in an archive, never login data."""
    if (
        not isinstance(host, str)
        or not isinstance(user, str)
        or not host
        or not user
        or len(host) > 255
        or len(user) > 256
        or any(ord(c) < 32 for c in host + user)
        or type(port) is not int
        or not 0 < port <= 65535
    ):
        return {}
    return dict(user=user, host=host, port=port)


def display_endpoint(value):
    if not isinstance(value, dict):
        return ""
    info = endpoint(value.get("user"), value.get("host"), value.get("port"))
    if not info:
        return ""
    host = info["host"]
    if ":" in host and not host.startswith("["):
        host = "[" + host + "]"
    return f"{info['user']}@{host}:{info['port']}"


def manifest(folder):
    data = read_json(folder / "manifest.json")
    if (
        not isinstance(data, dict)
        or data.get("schema") != SCHEMA
        or not isinstance(data.get("files"), list)
        or len(data["files"]) > 4096
        or not isinstance(data.get("name"), str)
        or not isinstance(data.get("key"), str)
        or not KEY.fullmatch(data["key"])
        or not isinstance(data.get("origin"), str)
        or not isinstance(data.get("path"), str)
        or not isinstance(data.get("created"), (int, float))
        or not 0 <= data["created"] < 32503680000
        or any(
            type(data.get(k)) is not int or data[k] < 0
            for k in ("size", "runs", "event_count")
        )
        or ("scalar_count" in data and type(data["scalar_count"]) is not int)
        or not isinstance(data.get("server", ""), str)
    ):
        raise ValueError("归档索引无效")
    for item in data["files"]:
        if (
            not isinstance(item, dict)
            or not isinstance(item.get("size"), int)
            or item["size"] < 0
            or not isinstance(item.get("run"), str)
            or not isinstance(item.get("copied"), bool)
            or not isinstance(item.get("mtime"), int)
            or item.get("kind") not in ("events", "weights", "config", "log")
        ):
            raise ValueError("归档索引无效")
        relative(item.get("name"))
    return data


def versions(root):
    if not root.is_dir() or link(root):
        return
    for base in root.iterdir():
        if not KEY.fullmatch(base.name) or link(base) or not base.is_dir():
            continue
        yield base.name, base / "current"
        snapshots = base / "snapshots"
        if snapshots.is_dir() and not link(snapshots):
            for path in snapshots.iterdir():
                if STAMP.fullmatch(path.name):
                    yield base.name + "@" + path.name, path


def catalog(root):
    """Lightweight library rows only. Never retain every manifest or model in memory."""
    data, invalid = {}, 0
    for identity, folder in versions(root):
        try:
            if not folder.is_dir() or link(folder):
                continue
            meta = manifest(folder)
            if meta["key"] != identity.split("@")[0]:
                raise ValueError
            row = {
                k: meta.get(k)
                for k in (
                    "key",
                    "name",
                    "origin",
                    "path",
                    "created",
                    "size",
                    "runs",
                    "server",
                    "event_count",
                    "snapshot",
                    "warnings",
                    "scalar_count",
                )
            }
            row["ssh"] = display_endpoint(meta.get("endpoint"))
            weights = [item for item in meta["files"] if item["kind"] == "weights"]
            row["weight_count"] = len(weights)
            row["local_weights"] = sum(bool(f.get("copied")) for f in weights)
            data[identity] = row
        except (OSError, ValueError, KeyError, TypeError, RecursionError):
            invalid += 1
    return data, invalid


def occupied(path, cancel=None):
    total = 0
    if not path.is_dir() or link(path):
        return 0
    for parent, dirs, files in os.walk(path, followlinks=False):
        check(cancel)
        dirs[:] = [d for d in dirs if not link(Path(parent) / d)]
        for name in files:
            p = Path(parent) / name
            try:
                if not link(p):
                    total += p.stat().st_size
            except FileNotFoundError:
                pass
    return total


@serialized_write
def delete_version(root, identity):
    target = version(root, identity)
    data = manifest(target)
    if data["key"] != identity.split("@")[0]:
        raise ValueError("归档标识无效")
    _known_only(target, data)
    shutil.rmtree(target)


def _known_only(target, data):
    # Only delete a version whose complete contents are accounted for.
    known = {
        "manifest.json",
        "resources.json",
        "observations.json",
        "parameters.json",
        "index.sqlite3",
        "summaries.json",
    }
    known.update(f["kind"] + "/" + f["name"] for f in data["files"] if f.get("copied"))
    for base, dirs, files in os.walk(target, followlinks=False):
        if any(link(Path(base) / n) for n in dirs + files) or any(
            (Path(base) / n).relative_to(target).as_posix() not in known for n in files
        ):
            raise ValueError("归档目录内有额外文件，请先移出")


def params(obj, prefix="", depth=0):
    """Read primitive values only. Never expand YAML objects or executable configs."""
    if depth > 6 or not isinstance(obj, dict):
        return {}
    result = {}
    for k, v in obj.items():
        k = str(k).strip()[:120]
        if not k or SECRET.search(k):
            continue
        name = prefix + k
        if isinstance(v, dict):
            result.update(params(v, name + ".", depth + 1))
        elif isinstance(v, (int, float, bool)):
            if (isinstance(v, int) and abs(v) < 2**63) or (
                isinstance(v, float) and math.isfinite(v)
            ):
                result[name] = v
        elif (
            isinstance(v, str)
            and len(v) <= 256
            and not re.search(r"-----BEGIN|://\S+:\S+@|\bsk-[a-z0-9]{12,}", v, re.I)
        ):
            result[name] = v
        if len(result) >= 128:
            break
    return dict(list(result.items())[:128])


def parse_config(raw):
    text = raw.decode("utf-8-sig")
    try:
        return params(json.loads(text))
    except json.JSONDecodeError:
        pass
    # Accept the common indented mapping subset, ignoring anchors, arrays and tags.
    tree, stack = {}, []
    for line in text.splitlines()[:4096]:
        m = re.fullmatch(r"( *)([\w.-]+):\s*(.*)", line)
        if not m:
            continue
        sp, key, val = m.groups()
        while stack and stack[-1][0] >= len(sp):
            stack.pop()
        parent = stack[-1][1] if stack else tree
        val = val.split(" #")[0].strip()
        if not val:
            if len(stack) < 6:
                parent[key] = {}
                stack.append((len(sp), parent[key]))
        elif val[0] not in "!&*|>[{#":
            try:
                parent[key] = json.loads(val)
            except ValueError:
                parent[key] = val.strip("'\"")
    return params(tree)


@contextmanager
def connection(transport):
    """Own only the SFTP channel. Keep the original terminal and tunnels alive."""
    if transport is None:
        yield None
        return
    from paramiko import SFTPClient

    channel = transport.open_session(timeout=10)
    timer = threading.Timer(16, channel.close)
    timer.daemon = True
    try:
        channel.settimeout(15)
        timer.start()
        channel.invoke_subsystem("sftp")
        with SFTPClient(channel) as client:
            timer.cancel()
            yield client
    finally:
        timer.cancel()
        channel.close()


class Source:
    def __init__(self, root, client=None):
        self.client = client
        if client:
            if root == "~" or root.startswith("~/"):
                root = posixpath.join(client.normalize("."), root[1:].lstrip("/"))
            self.root = client.normalize(root)
            attr = client.lstat(self.root)
        else:
            self.root = Path(root).expanduser().resolve(strict=True)
            attr = self.root.stat()
        if not stat.S_ISDIR(attr.st_mode):
            raise ValueError("请选择实验目录")

    def path(self, name):
        if self.client:
            relative(name)
            return posixpath.join(self.root, name)
        return safe_path(self.root, name)

    def entries(self, name):
        path = self.path(name) if name else self.root
        if self.client:
            if self.client.normalize(path) != path:
                raise ValueError("远端路径已变更")
            for a in self.client.listdir_iter(path, read_aheads=8):
                yield a.filename, a
        else:
            with os.scandir(path) as scan:
                for entry in scan:
                    if not link(Path(entry.path)):
                        yield entry.name, entry.stat(follow_symlinks=False)

    def stat(self, name):
        path = self.path(name)
        if self.client:
            if self.client.normalize(path) != path:
                raise ValueError("远端路径已变更")
            a = self.client.lstat(path)
        else:
            a = path.stat(follow_symlinks=False)
        if not stat.S_ISREG(a.st_mode):
            raise ValueError("只可读取普通文件")
        return a

    def open(self, name):
        path = self.path(name)
        return (
            self.client.open(path, "rb", bufsize=65536)
            if self.client
            else path.open("rb")
        )


@dataclass(frozen=True)
class File:
    root: str
    name: str
    kind: str
    size: int
    mtime: int
    run: str


def discover(source, cancel=None, assets_only=False):
    files, folders = [], deque([""])
    total = 0
    seen = set()
    while folders:
        check(cancel)
        directory = folders.popleft()
        for name, a in source.entries(directory):
            total += 1
            if total > 50000 or a is None or not a.st_mode:
                raise ValueError("目录过大或文件属性不可读，请选择更具体的实验目录")
            if name in (".", "..", ".git", ".venv", "node_modules", "__pycache__"):
                continue
            key = posixpath.join(directory, name)
            if stat.S_ISDIR(a.st_mode):
                if len(folders) >= 2048 or key.count("/") >= 30:
                    raise ValueError("目录过大或文件属性不可读，请选择更具体的实验目录")
                component(name)
                folders.append(key)
                continue
            if not stat.S_ISREG(a.st_mode):
                continue
            low = name.lower()
            if (
                "tfevents" in name
                and not name.endswith((".profile-empty", ".tmp"))
                and not assets_only
            ):
                kind = "events"
            elif low.endswith(WEIGHTS):
                kind = "weights"
            elif (
                low.endswith((".json", ".yaml", ".yml"))
                and low.rsplit(".", 1)[0] in CONFIGS
                and a.st_size <= MiB
            ):
                kind = "config"
            elif low in (
                "train.log",
                "training.log",
                "output.log",
                "stdout.log",
                "nohup.out",
            ):
                kind = "log"
            else:
                continue
            relative(key)
            if key.casefold() in seen:
                raise ValueError("文件名称发生冲突")
            seen.add(key.casefold())
            files.append(
                File(
                    str(source.root),
                    key,
                    kind,
                    int(a.st_size),
                    int(a.st_mtime or 0),
                    directory or ".",
                )
            )
            if len(files) > 2048:
                raise ValueError("目录过大或文件属性不可读，请选择更具体的实验目录")
    return sorted(files, key=lambda f: f.name)


def choose(
    files, runs=None, weights="index", config=True, log=False, *, observed=False
):
    event_runs = {i.run for i in files if i.kind == "events" and i.run != "."}
    newest = {}
    if weights == "latest":
        for f in files:
            if f.kind == "weights":
                key = (f.root, f.run)
                prev = newest.get(key)
                if prev is None or (prev.mtime, prev.name) < (f.mtime, f.name):
                    newest[key] = f
    picked = []
    for f in files:
        if runs is not None and f.kind == "events" and f.run not in runs:
            continue
        if runs is not None and f.kind != "events" and f.run != ".":
            # Known per-run assets follow their run. Explicit external roots
            # can contain "checkpoints" instead of the event directory names.
            parent = f.run
            while (
                parent
                and parent not in event_runs
                and parent != posixpath.dirname(parent)
            ):
                parent = posixpath.dirname(parent)
            if parent and parent not in runs:
                continue
        if f.kind == "config" and not config or f.kind == "log" and not log:
            continue
        if f.kind == "weights":
            if weights == "none":
                continue
            if weights == "best" and not re.search(
                r"(^|[._-])best([._-]|$)", PurePosixPath(f.name).name, re.I
            ):
                continue
            if weights == "latest":
                if newest[f.root, f.run] != f:
                    continue
        picked.append(f)
    if not observed and not any(f.kind == "events" for f in picked):
        raise ValueError("未找到 TensorBoard 事件文件")
    if sum(f.kind == "events" for f in picked) > 512:
        raise ValueError("每次最多归档 512 个事件文件，请缩小选择范围")
    names = set()
    for f in picked:
        k = (f.kind, f.name.casefold())
        if k in names:
            raise ValueError("文件名称发生冲突")
        names.add(k)
    return picked


def _read(stream, amount):
    data = stream.read(amount)
    if len(data) != amount:
        raise ValueError("源文件已改变，请重新扫描")
    return data


def _reusable(reader, old, info, entry):
    if (
        not old
        or not old.is_file()
        or not info
        or not info.get("copied")
        or info["size"] > entry.size
        or old.stat().st_size != info["size"]
        or not info["size"]
    ):
        return 0
    if entry.size == info["size"] and entry.mtime != info.get("mtime"):
        return 0
    if entry.kind not in ("log", "events") and entry.size != info["size"]:
        return 0
    length = info["size"]
    # Check both boundaries of an old prefix before resuming a growing log.
    with old.open("rb") as local:
        for pos in sorted({0, max(0, length - 32768)}):
            reader.seek(pos)
            local.seek(pos)
            n = min(32768, length - pos)
            if _read(reader, n) != _read(local, n):
                return 0
    return length


def _copy(source, entry, dst, old, info, cancel, progress):
    a = source.stat(entry.name)
    if (
        a.st_size < entry.size
        or (int(a.st_mtime or 0) != entry.mtime and a.st_size == entry.size)
        or (entry.kind not in ("log", "events") and a.st_size != entry.size)
    ):
        raise ValueError("源文件已改变，请重新扫描")
    dst.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    digest = hashlib.sha256()
    with source.open(entry.name) as reader, dst.open("xb") as out:
        offset = _reusable(reader, old, info, entry)
        if offset:
            with old.open("rb") as local:
                while data := local.read(CHUNK):
                    check(cancel)
                    digest.update(data)
                    out.write(data)
            if digest.hexdigest() != info.get("sha256"):
                out.seek(0)
                out.truncate()
                offset = 0
                digest = hashlib.sha256()
        reader.seek(offset)
        pos = offset
        if offset:
            progress(offset, 0)
        while pos < entry.size:
            check(cancel)
            data = _read(reader, min(CHUNK, entry.size - pos))
            out.write(data)
            digest.update(data)
            pos += len(data)
            progress(len(data), len(data))
    end = source.stat(entry.name)
    if (
        end.st_size < entry.size
        or (end.st_size == entry.size and int(end.st_mtime or 0) != entry.mtime)
        or (
            entry.kind not in ("events", "log")
            and (end.st_size != entry.size or int(end.st_mtime or 0) != entry.mtime)
        )
    ):
        raise ValueError("源文件已改变，请重新扫描")
    return digest.hexdigest()


def _stage(
    root,
    target,
    previous,
    key,
    name,
    origin,
    path,
    items,
    sources,
    weights,
    snapshot,
    resources,
    quota,
    cancel,
    progress,
    stage,
    server,
    address,
    observations,
):
    from .index import build

    files = []
    transferred = processed = 0
    kinds = {(f.kind, f.name) for f in items}
    # Refresh retains unrelated runs and previously copied checkpoints.
    old = {(f["kind"], f["name"]): f for f in previous.get("files", [])}
    retained = [
        item
        for k, item in old.items()
        if k not in kinds
        or (k[0] == "weights" and weights == "index" and item.get("copied"))
    ]
    reused = {(i["kind"], i["name"]) for i in retained}
    items = [i for i in items if (i.kind, i.name) not in reused]
    total = sum(i.size for i in items if i.kind != "weights" or weights != "index")
    total += sum(i["size"] for i in retained if i.get("copied"))
    available = quota - occupied(root, cancel) + occupied(target, cancel)
    if total > available:
        raise ValueError("超出实验归档容量，请调整上限或减少所选文件")
    if total + 16 * MiB > shutil.disk_usage(root).free:
        raise ValueError("目标磁盘可用空间不足")

    def report(added, wire):
        nonlocal transferred, processed
        transferred += wire
        processed += added
        if progress:
            progress(processed, total, transferred)

    previous_config = read_json(target / "parameters.json") if previous else {}
    configs = {
        k: v
        for k, v in previous_config.items()
        if any(f["kind"] == "events" and f.get("run") == k for f in retained)
    }
    for entry in retained:
        check(cancel)
        files.append(entry)
        if not entry.get("copied"):
            continue
        rel = entry["kind"] + "/" + entry["name"]
        src = safe_path(target, rel)
        dest = safe_path(stage, rel)
        dest.parent.mkdir(parents=True, exist_ok=True)
        digest = hashlib.sha256()
        with src.open("rb") as f, dest.open("xb") as out:
            while chunk := f.read(CHUNK):
                check(cancel)
                out.write(chunk)
                digest.update(chunk)
                report(len(chunk), 0)
        if entry.get("sha256") != digest.hexdigest():
            raise ValueError("归档文件校验失败，保留原归档")

    for entry in items:
        check(cancel)
        source = sources[entry.root]
        rel = entry.kind + "/" + entry.name
        item = dict(
            name=entry.name,
            kind=entry.kind,
            run=entry.run,
            size=entry.size,
            mtime=entry.mtime,
            copied=False,
        )
        files.append(item)
        if entry.kind == "weights" and weights == "index":
            continue
        if entry.kind == "config":
            if source.stat(entry.name).st_size != entry.size:
                raise ValueError("源文件已改变，请重新扫描")
            with source.open(entry.name) as reader:
                raw = _read(reader, entry.size)
            try:
                cfg = parse_config(raw)
            except (ValueError, RecursionError):
                cfg = {}
            configs.setdefault(entry.run, {}).update(cfg)
            report(entry.size, entry.size)
            continue
        info = old.get((entry.kind, entry.name))
        item["sha256"] = _copy(
            source,
            entry,
            safe_path(stage, rel),
            safe_path(target, rel) if info else None,
            info,
            cancel,
            report,
        )
        item["copied"] = True
    check(cancel)
    if progress:
        progress(total, total, transferred)
    if len(files) > 4096 or sum(f["kind"] == "events" for f in files) > 512:
        raise ValueError("每次最多归档 512 个事件文件，请缩小选择范围")
    (stage / "events").mkdir(exist_ok=True)
    warnings, parameters, scalar_count = build(
        stage, cancel, available - occupied(stage), configs
    )
    records = {}
    prior_path = target / "observations.json"
    if previous and prior_path.is_file():
        records = read_json(prior_path, 24 * MiB)
    for run, snapshot_record in observations.items():
        old_record = records.get(run)
        if old_record and old_record.get("id") == snapshot_record.get("id"):
            # An incremental refresh must not erase an already archived tail.
            if "lines" not in snapshot_record and old_record.get("lines"):
                snapshot_record = dict(
                    snapshot_record,
                    lines=old_record["lines"],
                    clipped=old_record.get("clipped", False),
                )
        records[run] = snapshot_record
    if records:
        write_json(stage / "observations.json", records, 24 * MiB)
        for run, record in records.items():
            effective = parameters.setdefault(run, {})
            if record.get("versions"):
                effective.update(params(record["versions"][-1]["values"]))
    write_json(stage / "parameters.json", parameters)
    history = read_json(target / "resources.json", 24 * MiB) if previous else {}
    for k, points in resources.items():
        merged = dict(history.get(k, []))
        merged.update(points)
        history[k] = sorted(merged.items())[-7200:]
    write_json(stage / "resources.json", history, 24 * MiB)
    meta = dict(
        schema=SCHEMA,
        key=key,
        server=server,
        name=name,
        origin=origin,
        path=path,
        endpoint=endpoint(
            address.get("user"), address.get("host"), address.get("port")
        ),
        scalar_count=scalar_count,
        snapshot=snapshot,
        created=time.time(),
        files=files,
        warnings=warnings,
        event_count=sum(f["kind"] == "events" for f in files),
        runs=len(parameters),
        transferred=transferred,
        size=occupied(stage),
    )
    write_json(stage / "manifest.json", meta)
    meta["size"] += (stage / "manifest.json").stat().st_size
    write_json(stage / "manifest.json", meta)
    if occupied(stage) > available:
        raise ValueError("超出实验归档容量，请调整上限或减少所选文件")
    return meta


@serialized_write
def save(
    root,
    *,
    key,
    name,
    origin,
    path,
    items,
    client=None,
    weights="index",
    snapshot=False,
    resources=None,
    observations=None,
    quota=100 * GiB,
    cancel=None,
    progress=None,
    server="",
    address=None,
):
    if not observations and not any(i.kind == "events" for i in items):
        raise ValueError("未找到 TensorBoard 事件文件")
    identity = key + (
        "@" + time.strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:8]
        if snapshot
        else ""
    )
    root = Path(root).absolute()
    target = version(root, identity)
    parent = target.parent
    parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    backup = parent / ".previous"
    if not snapshot and backup.exists() and not link(backup) and not target.exists():
        if manifest(backup)["key"] == key:
            backup.rename(target)
    previous = manifest(target) if target.exists() else {}
    if previous:
        if previous["key"] != key or snapshot or backup.exists() or link(backup):
            raise ValueError("归档标识无效")
        _known_only(target, previous)
    sources = {p: Source(p, client) for p in {i.root for i in items}}
    stage = parent / (".stage-" + uuid.uuid4().hex)
    stage.mkdir(mode=0o700)
    try:
        meta = _stage(
            root,
            target,
            previous,
            key,
            name,
            origin,
            path,
            items,
            sources,
            weights,
            snapshot,
            resources or {},
            quota,
            cancel,
            progress,
            stage,
            server,
            address or previous.get("endpoint") or {},
            observations or {},
        )
        check(cancel)
        if previous:
            target.rename(backup)
        try:
            stage.rename(target)
        except BaseException:
            if previous and not target.exists():
                backup.rename(target)
            raise
        if previous:
            shutil.rmtree(backup)
        return identity, meta
    finally:
        if stage.exists() and not link(stage):
            shutil.rmtree(stage, ignore_errors=True)
