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
    if req["action"] in ("observe", "browse", "processes"):
        return run_probe(req)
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


# These operations are shared with the desktop client. Each invocation is a
# short-lived, unprivileged SSH request. No resident service or files to install.
def _run_path(value):
    path = os.path.expanduser(str(value).strip())
    if not path or len(path) > 4096 or "\0" in path:
        raise ValueError("请选择远程路径")
    return os.path.abspath(path)


def browse_run(path):
    path = _run_path(path)
    rows = []
    limited = False
    with _open_root(path) as root, os.scandir(root) as entries:
        for i, item in enumerate(entries):
            if i >= 4096 or len(rows) >= 768:
                limited = True
                break
            try:
                if not item.name.isprintable() or len(item.name) > 255:
                    continue
                st = item.stat(follow_symlinks=False)
                directory = stat.S_ISDIR(st.st_mode)
                if directory or stat.S_ISREG(st.st_mode):
                    rows.append([item.name, directory, st.st_size])
            except OSError:
                continue
    rows.sort(key=lambda r: (not r[1], r[0].casefold()))
    return dict(path=path, rows=rows, limited=limited)


def _anchor(fd, pos):
    import hashlib

    return hashlib.sha256(os.pread(fd, min(128, pos), max(0, pos - 128))).hexdigest()[
        :24
    ]


def run_text(path, cursor=None, config=False):
    import codecs

    path = _run_path(path)
    directory, name = os.path.split(path)
    if not name or "tfevents." in name:
        raise ValueError("请选择文本日志，事件文件由 TensorBoard 读取")
    with _open_root(directory) as parent, _open_under(parent, [name]) as fd:
        st = os.fstat(fd)
        identity = "%s-%s" % (st.st_dev, st.st_ino)
        size = st.st_size
        if config:
            if size > 262144 or not size:
                raise ValueError("配置文件为空或超过 256 KiB")
            fields, partial = _fields(
                os.read(fd, size), name.rsplit(".", 1)[-1].lower()
            )
            if not fields:
                raise ValueError("未识别出可用的超参数")
            return dict(fields=fields, partial=partial)
        cursor = cursor or {}
        start = cursor.get("pos", 0)
        fresh = (
            cursor.get("id") != identity
            or type(start) is not int
            or not 0 <= start <= size
            or cursor.get("check") != _anchor(fd, start)
        )
        if fresh:
            start = max(0, size - 262144)
        raw = os.pread(fd, 262144 if fresh else 65536, start)
        if b"\0" in raw:
            raise ValueError("请选择纯文本文件")
        original = len(raw)
        if fresh:
            count = 201 if raw.endswith(b"\n") else 200
            raw = b"\n".join(raw.rsplit(b"\n", count)[-count:])
            if start and len(raw) == original and b"\n" in raw:
                raw = raw.split(b"\n", 1)[1]
        clipped = fresh and (original != len(raw) or start > 0)
        # Keep the incomplete UTF-8 suffix on the server until the next poll.
        decoder = codecs.getincrementaldecoder("utf-8")("replace")
        text = decoder.decode(raw, final=False)
        pos = start + original - len(decoder.getstate()[0])
        return dict(
            text=text,
            rotated=bool(fresh and cursor),
            clipped=clipped,
            size=size,
            cursor=dict(pos=pos, id=identity, check=_anchor(fd, pos)),
            more=start + original < size,
        )


def _run_boot():
    with open("/proc/sys/kernel/random/boot_id") as fp:
        return fp.read(64).strip()


def _run_pid(pid, boot):
    base = "/proc/%d" % pid
    st = os.stat(base)
    if st.st_uid != os.geteuid() or pid <= 1 or pid == os.getpid():
        raise PermissionError()
    with open(base + "/stat", "rb") as fp:
        text = fp.read(4096).decode("utf-8", "replace")
    raw, fields = text.rsplit(")", 1)
    parts = fields.split()
    if parts[0] in ("Z", "X", "x"):
        raise ProcessLookupError()
    try:
        cwd = os.readlink(base + "/cwd")[:512]
    except OSError:
        cwd = "-"
    return dict(
        pid=pid,
        boot=boot,
        uid=st.st_uid,
        start=int(parts[19]),
        name=raw.partition("(")[2][:96],
        cwd=cwd,
        ticks=int(parts[11]) + int(parts[12]),
        rss=max(0, int(parts[21])) * os.sysconf("SC_PAGE_SIZE") / 1048576,
    )


def run_candidates(path, run):
    boot = _run_boot()
    folder = _run_path(path) if path else ""
    if folder and run and run != ".":
        child = os.path.normpath(os.path.join(folder, run))
        folder = child if os.path.commonpath([folder, child]) == folder else ""
    rows = []
    checked = 0
    limited = False
    with os.scandir("/proc") as entries:
        for item in entries:
            if not item.name.isdigit():
                continue
            if len(rows) >= 1536:
                limited = True
                break
            try:
                row = _run_pid(int(item.name), boot)
            except (ValueError, IndexError, OSError):
                continue
            row["writer"] = False
            if folder and checked < 16000:
                try:
                    with os.scandir(item.path + "/fd") as fds:
                        for f in fds:
                            checked += 1
                            if checked > 16000:
                                limited = True
                                break
                            try:
                                target = os.readlink(f.path)
                                if (
                                    os.path.dirname(target) == folder
                                    and "tfevents." in os.path.basename(target)
                                    and not target.endswith(" (deleted)")
                                ):
                                    with open(item.path + "/fdinfo/" + f.name) as inf:
                                        flags = next(
                                            l for l in inf if l.startswith("flags:")
                                        )
                                    if int(flags.split()[1], 8) & os.O_ACCMODE in (
                                        os.O_WRONLY,
                                        os.O_RDWR,
                                    ):
                                        row["writer"] = True
                                        break
                            except (OSError, ValueError, StopIteration, IndexError):
                                continue
                except OSError:
                    pass
            rows.append(row)
    rows.sort(key=lambda r: (not r["writer"], -r["rss"], r["pid"]))
    return dict(rows=rows, limited=limited)


def _cuda_rows():
    import shutil
    import subprocess

    cli = shutil.which("nvidia-smi")
    if not cli:
        return None

    def query(fields):
        out = subprocess.check_output(
            [cli, "--query-" + fields, "--format=csv,noheader,nounits"],
            timeout=3,
            stdin=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        if len(out) > 1048576:
            raise ValueError()
        return [
            [s.strip() for s in line.split(",")]
            for line in out.decode().splitlines()
            if line.strip()
        ]

    try:
        devices = {
            uuid: (idx, float(total))
            for idx, uuid, total in query("gpu=index,uuid,memory.total")
        }
        gpu = {}
        for pid, uuid, used in query("compute-apps=pid,gpu_uuid,used_gpu_memory"):
            if uuid not in devices or not used.isdecimal():
                gpu[int(pid)] = None
                continue
            idx, total = devices[uuid]
            if gpu.setdefault(int(pid), {}) is not None:
                values = gpu[int(pid)].setdefault(idx, [0, total])
                values[0] += int(used)
        return gpu
    except (ValueError, OSError, subprocess.SubprocessError):
        return None


def _samples(items):
    if not isinstance(items, list) or len(items) > 32:
        raise ValueError("最多关联 32 个训练进程")
    boot = _run_boot()
    gpu = _cuda_rows()
    rows = []
    for item in items:
        pid = int(item["pid"])
        try:
            row = _run_pid(pid, boot)
            if not all(row[k] == item[k] for k in ("uid", "start", "boot")):
                rows.append(dict(pid=pid, state="replaced"))
                continue
            row["gpu"] = gpu.get(pid, {}) if gpu is not None else None
            row["state"] = "alive"
        except (FileNotFoundError, ProcessLookupError):
            row = dict(pid=pid, state="gone")
        except (ValueError, OSError, IndexError):
            row = dict(pid=pid, state="unknown")
        rows.append(row)
    return dict(rows=rows, hz=os.sysconf("SC_CLK_TCK"), monotonic=time.monotonic())


def run_probe(req):
    if req["action"] == "browse":
        return browse_run(req.get("path", "~"))
    if req["action"] == "processes":
        return run_candidates(req.get("path", ""), req.get("run", ""))
    result = {}
    items = req.get("items")
    if items:
        try:
            result["sample"] = _samples(items)
        except (OSError, ValueError):
            result["sampleError"] = "进程信息暂不可用"
    for key in ("log", "config"):
        if not req.get(key):
            continue
        try:
            result[key] = run_text(req[key], req.get("cursor"), key == "config")
        except FileNotFoundError:
            result[key + "Error"] = "远端文件不存在"
        except PermissionError:
            result[key + "Error"] = "无权限读取此文件"
        except (OSError, ValueError, RecursionError, OverflowError):
            result[key + "Error"] = "请检查文件格式、大小与访问权限"
    result["time"] = time.time()
    return result
