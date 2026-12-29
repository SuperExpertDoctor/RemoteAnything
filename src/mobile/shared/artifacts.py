"""Read-only SSH helper for a mobile experiment. Appended to mobile_rpc.py."""

import base64
import contextlib
import json
import math
import os
import re
import stat
import time
from collections import deque


_BLOCK = 1024 * 1024
_WEIGHT = re.compile(
    r".+\.(?:pt|pth|ckpt|safetensors|onnx|h5|keras|weights|npz|index|data-\d+-of-\d+)"
    r"|(?:pytorch_model|model)(?:-\d+-of-\d+)?\.bin",
    re.I,
)
_CONFIG = re.compile(
    r"(?:config|configuration|hparams|hyperparameters|params|args|training_args|"
    r"train_config|model_config|settings)\.(?:json|ya?ml|toml)",
    re.I,
)
_PRIVATE = re.compile(
    r"key|secret|password|passwd|token|credential|auth|private|cookie|bearer|"
    r"proxy|endpoint|(?:^|\W)(?:url|uri|ssh|env)(?:\W|$)|密钥|密码|口令",
    re.I,
)


def _parts(name):
    parts = name.split("/")
    if (
        len(parts) > 32
        or len(name) > 2048
        or any(not p or p.startswith(".") or not p.isprintable() for p in parts)
    ):
        raise ValueError("文件路径无效")
    return parts


@contextlib.contextmanager
def _open_under(root, parts, directory=False):
    # Resolve each component relative to an open parent, including on a
    # second scan or after a rename. Never open pipes, devices or links.
    fd = os.dup(root)
    try:
        for i, part in enumerate(parts):
            folder = directory or i + 1 < len(parts)
            mode = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
            if folder:
                mode |= os.O_DIRECTORY
            elif not stat.S_ISREG(
                os.stat(part, dir_fd=fd, follow_symlinks=False).st_mode
            ):
                raise ValueError("只支持普通文件")
            child = os.open(part, mode, dir_fd=fd)
            os.close(fd)
            fd = child
        if not directory and not stat.S_ISREG(os.fstat(fd).st_mode):
            raise ValueError("只支持普通文件")
        yield fd
    finally:
        os.close(fd)


@contextlib.contextmanager
def _open_root(path):
    # O_NOFOLLOW on a multi-component path only protects its final name.
    # Open every directory through its verified parent, including the root
    # supplied on subsequent chunk requests.
    parts = [p for p in os.path.abspath(path).split("/") if p]
    base = os.open("/", os.O_RDONLY | os.O_DIRECTORY)
    try:
        with _open_under(base, parts, True) as root:
            yield root
    finally:
        os.close(base)


def _stamp(st):
    return "-".join(
        str(v)
        for v in (st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns)
    )


def _fields(raw, suffix):
    """Keep a small scalar projection. Never return the original file or eval YAML."""
    values = {}
    skipped = False

    def add(key, value):
        nonlocal skipped
        if (
            len(values) >= 96
            or len(key) > 128
            or not key.isprintable()
            or _PRIVATE.search(key)
            or key in ("__proto__", "constructor", "prototype")
        ):
            skipped = True
            return
        if isinstance(value, dict):
            for k, v in value.items():
                add(key + "." + k, v)
            return
        if value is None or isinstance(value, bool):
            values[key] = value
        elif (
            isinstance(value, (int, float))
            and math.isfinite(value)
            and abs(value) <= 2**53
        ):
            values[key] = value
        elif (
            isinstance(value, str)
            and re.fullmatch(r"[\w.,+\- ]{1,80}", value)
            and not re.search(r"[\w-]{32,}|^sk-|bearer |password", value, re.I)
        ):
            values[key] = value
        else:
            skipped = True

    text = raw.decode("utf-8-sig")
    if suffix == "json":
        obj = json.loads(text)
        if not isinstance(obj, dict):
            raise ValueError()
        for key, value in obj.items():
            add(key, value)
    else:
        # Restrict YAML/TOML to scalar assignments. Skip entire private subtrees.
        prefix = []
        excluded_indent = None
        for line in text.splitlines():
            if not line.strip() or line.lstrip().startswith("#"):
                continue
            depth = len(line) - len(line.lstrip())
            if excluded_indent is not None:
                if depth > excluded_indent:
                    continue
                excluded_indent = None
            found = re.fullmatch(
                r"( *)([\w.-]+)\s*[:=]\s*([^#]*)", line.split("#", 1)[0]
            )
            if not found or (suffix == "toml" and line.lstrip().startswith("[")):
                skipped = True
                if suffix == "toml" and line.lstrip().startswith("["):
                    break
                excluded_indent = depth
                continue
            indent, key, value = found.groups()
            while prefix and prefix[-1][0] >= len(indent):
                prefix.pop()
            if not value.strip():
                prefix.append((len(indent), key))
                continue
            # An inline or multiline value must never act as a parent of
            # additional fields outside its key's privacy check.
            excluded_indent = depth
            try:
                val = json.loads(value)
            except ValueError:
                val = value.strip().strip("'\"")
            add(".".join([item[1] for item in prefix] + [key]), val)
    return values, skipped


def _inventory(root, runs):
    weights, configs = [], []
    queue = deque([[]])
    limited = False
    budget = 4000
    remaining = 98304
    deadline = time.monotonic() + 4
    seen = 1
    while queue and budget > 0 and time.monotonic() < deadline:
        parts = queue.popleft()
        try:
            with (
                _open_under(root, parts, True) as folder,
                os.scandir(folder) as entries,
            ):
                for item in entries:
                    budget -= 1
                    if budget <= 0 or time.monotonic() >= deadline:
                        limited = True
                        break
                    name = item.name
                    if name.startswith(".") or not name.isprintable():
                        continue
                    sub = parts + [name]
                    path = "/".join(sub)
                    if len(path) > 1024:
                        limited = True
                        continue
                    try:
                        if item.is_dir(follow_symlinks=False):
                            if (
                                runs
                                and not any(
                                    r == "."
                                    or r == path
                                    or r.startswith(path + "/")
                                    or path.startswith(r + "/")
                                    for r in runs
                                )
                                and name.lower()
                                not in ("weights", "checkpoints", "ckpt", "configs")
                            ):
                                continue
                            if seen < 160 and len(sub) < 12:
                                seen += 1
                                queue.append(sub)
                            else:
                                limited = True
                            continue
                        if not item.is_file(follow_symlinks=False):
                            continue
                        st = item.stat(follow_symlinks=False)
                        if not st.st_size:
                            continue
                        if _WEIGHT.fullmatch(name):
                            if len(weights) >= 96:
                                limited = True
                                continue
                            weights.append(
                                dict(
                                    name=path,
                                    size=st.st_size,
                                    modified=st.st_mtime,
                                    stamp=_stamp(st),
                                )
                            )
                        elif _CONFIG.fullmatch(name):
                            if len(configs) >= 24 or st.st_size > min(65536, remaining):
                                limited = True
                                continue
                            remaining -= st.st_size
                            with _open_under(root, sub) as fd:
                                if _stamp(os.fstat(fd)) != _stamp(st):
                                    raise ValueError()
                                raw = os.read(fd, st.st_size + 1)
                                if len(raw) != st.st_size or _stamp(
                                    os.fstat(fd)
                                ) != _stamp(st):
                                    raise ValueError()
                            fields, partial = _fields(
                                raw, name.rsplit(".", 1)[1].lower()
                            )
                            if fields:
                                configs.append(
                                    dict(name=path, fields=fields, partial=partial)
                                )
                            limited |= partial
                    except (OSError, ValueError, OverflowError, RecursionError):
                        limited = True
        except OSError:
            limited = True
    weights.sort(key=lambda row: (-row["modified"], row["name"]))
    return dict(weights=weights, configs=configs, limited=limited or bool(queue))


def read_artifacts(req):
    path = os.path.expanduser(req["path"])
    if not path.strip() or len(path) > 4096:
        raise ValueError("请选择实验目录")
    with _open_root(path) as root:
        if req["action"] == "scan":
            runs = req.get("runs", [])
            if (
                not isinstance(runs, list)
                or len(runs) > 32
                or not all(isinstance(r, str) and 0 < len(r) <= 4096 for r in runs)
            ):
                raise ValueError("请选择最多 32 次运行")
            return _inventory(root, runs)
        if req["action"] != "part":
            raise ValueError("操作无效")
        parts = _parts(req["name"])
        if not _WEIGHT.fullmatch(parts[-1]):
            raise ValueError("请选择权重文件")
        with _open_under(root, parts) as fd:
            st = os.fstat(fd)
            offset = req["offset"]
            if (
                _stamp(st) != req["stamp"]
                or st.st_size > 512 * _BLOCK
                or type(offset) is not int
                or not 0 <= offset < st.st_size
                or offset % _BLOCK
            ):
                raise ValueError("权重已变化或超出读取范围，请重新检查")
            n = min(_BLOCK, st.st_size - offset)
            data = os.pread(fd, n, offset)
            if len(data) != n or _stamp(os.fstat(fd)) != req["stamp"]:
                raise ValueError("读取时文件已变化")
            return {"chunk": base64.b64encode(data).decode("ascii")}
