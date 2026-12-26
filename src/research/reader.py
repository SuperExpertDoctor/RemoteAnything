"""Isolated, one-shot Linux helper. Sent via SSH and never installed."""

import ast
import json
import math
import os
import re
import shutil
import stat
import struct
import subprocess
import sys
import time
from itertools import islice
from pathlib import Path

MAX_HEADER = 256 * 1024
WEIGHTS = (
    ".pt",
    ".pth",
    ".pth.tar",
    ".ckpt",
    ".safetensors",
    ".h5",
    ".hdf5",
    ".bin",
    ".onnx",
)


class Problem(Exception):
    pass


def path_for(raw):
    if not raw or len(raw) > 4096 or any(char in raw for char in "\x00\r\n"):
        raise Problem("path")
    return Path(raw).expanduser().absolute()


def run(argv, timeout=15, limit=6 * 1024**2):
    """Run a fixed tool without a shell and bound its output and lifetime."""
    import threading

    with subprocess.Popen(
        argv,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
    ) as child:
        timer = threading.Timer(timeout, child.kill)
        timer.start()
        try:
            data = child.stdout.read(limit + 1)
            if len(data) > limit:
                child.kill()
                raise Problem("large")
            if child.wait():
                raise Problem("tool")
            return data.decode("utf-8", "replace").strip()
        finally:
            timer.cancel()


def snapshot(req):
    result = {}
    if req.get("git"):
        git = [
            "git",
            "--no-pager",
            "--no-optional-locks",
            "-c",
            "core.fsmonitor=false",
            "-c",
            "core.hooksPath=/dev/null",
            "-C",
            str(path_for(req["git"])),
        ]
        os.environ.update(
            GIT_NO_LAZY_FETCH="1", GIT_ALLOW_PROTOCOL="", GIT_TERMINAL_PROMPT="0"
        )
        try:
            commit = run(git + ["rev-parse", "--verify", "HEAD"], 5, 256)
            if re.fullmatch(r"[a-f0-9]{40,64}", commit):
                result["commit"] = commit
                result["branch"] = run(
                    git + ["rev-parse", "--abbrev-ref", "HEAD"], 5, 4096
                )
        except (OSError, Problem):
            result["git_unavailable"] = True
    if req.get("pid"):
        try:
            pid = int(req["pid"])
            proc = Path("/proc") / str(pid)
            if pid <= 1 or proc.stat().st_uid != os.geteuid():
                raise Problem("pid")
            fields = (proc / "stat").read_text().rsplit(")", 1)[1].split()
            result["process"] = {
                "start_ticks": int(fields[19]),
                "cwd": os.readlink(proc / "cwd"),
            }
        except (OSError, ValueError, IndexError, Problem):
            result["pid_unavailable"] = True
    return result


def conda_tool(configured):
    if configured:
        tool = path_for(configured)
        if tool.is_dir():
            tool = tool / "bin/conda"
        if tool.is_file() and os.access(tool, os.X_OK):
            return str(tool)
        raise Problem("conda")
    found = shutil.which("conda")
    if found:
        return found
    for root in [Path.home(), Path("/opt"), Path("/usr/local")]:
        for name in ["miniconda3", "anaconda3", "miniforge3", "mambaforge", "conda"]:
            exe = root / name / "bin/conda"
            if exe.is_file() and os.access(exe, os.X_OK):
                return str(exe)
    raise Problem("conda")


def conda(req):
    tool = conda_tool(req.get("conda"))
    if req["op"] == "envs":
        result = json.loads(run([tool, "env", "list", "--json"]))
        return [x for x in result["envs"] if os.path.isabs(x)][:1024]
    prefix = str(path_for(req["prefix"]))
    if req["op"] == "requirements":
        # Inspect installed Python distributions without importing their code.
        from email.parser import BytesHeaderParser

        packages = set()
        for i, path in enumerate(
            Path(prefix).glob("lib/python*/site-packages/*.dist-info/METADATA")
        ):
            if i >= 10000:
                raise Problem("large")
            if path.is_symlink() or not path.is_file():
                continue
            with path.open("rb") as file:
                headers = BytesHeaderParser().parsebytes(file.read(8192))
            name, version = headers.get("Name", ""), headers.get("Version", "")
            if re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,179}", name) and re.fullmatch(
                r"[A-Za-z0-9_.!+-]{1,180}", version
            ):
                packages.add(name + "==" + version)
        if not packages:
            raise Problem("format")
        return "\n".join(sorted(packages)) + "\n"
    data = json.loads(run([tool, "list", "-p", prefix, "--json"]))
    if len(data) > 10000:
        raise Problem("large")
    # Drop paths, channel URLs and environment variables. They can contain credentials.
    rows = []
    for pkg in data:
        name, version = pkg["name"], pkg["version"]
        if not re.fullmatch(r"[A-Za-z0-9_.-]{1,180}", name) or not re.fullmatch(
            r"[A-Za-z0-9_.!+-]{1,180}", version
        ):
            raise Problem("format")
        rows.append(
            [
                name,
                version,
                pkg.get("channel") == "pypi"
                or str(pkg.get("build_string", "")).startswith("pypi"),
            ]
        )
    return rows


def stamp(info):
    return [info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns]


def weights(folder, best=()):
    """List one directory. Preserve aliases, recently written files and newest."""
    rows = []
    aliases = set()
    with os.scandir(folder) as items:
        for index, item in enumerate(items):
            if index >= 20000 or len(rows) > 2000:
                raise Problem("large")
            if item.is_symlink():
                try:
                    target = item.stat()
                    aliases.add((target.st_dev, target.st_ino))
                except FileNotFoundError:
                    pass
                continue
            if not item.name.lower().endswith(WEIGHTS) or not item.is_file(
                follow_symlinks=False
            ):
                continue
            # Windows DirEntry omits link count and inode until a full stat.
            info = (
                os.lstat(item.path)
                if os.name == "nt"
                else item.stat(follow_symlinks=False)
            )
            reason = ""
            if item.name in best or re.search(
                r"best|last|latest|最佳|最优|最新", item.name, re.IGNORECASE
            ):
                reason = "best"
            elif info.st_nlink != 1:
                reason = "link"
            elif time.time() - info.st_mtime < 120:
                reason = "recent"
            elif any(ord(c) < 32 or 0xD800 <= ord(c) <= 0xDFFF for c in item.name):
                reason = "name"
            rows.append(
                {
                    "name": item.name,
                    "stamp": stamp(info),
                    "reason": reason,
                    "size": info.st_size,
                    "mtime": info.st_mtime,
                }
            )
    rows.sort(key=lambda row: (-row["stamp"][3], row["name"]))
    for i, row in enumerate(rows):
        if not row["reason"]:
            if i == 0:
                row["reason"] = "newest"
            elif tuple(row["stamp"][:2]) in aliases:
                row["reason"] = "link"
    return rows


def delete_idle(fd, name, expected):
    """A Linux write lease fails if another process already has this inode open."""
    import fcntl
    import signal

    if not hasattr(fcntl, "F_SETLEASE"):
        raise OSError("lease")
    signal.signal(signal.SIGIO, signal.SIG_IGN)
    handle = os.open(name, os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
    try:
        if stamp(os.fstat(handle)) != expected or not stat.S_ISREG(
            os.fstat(handle).st_mode
        ):
            raise OSError("changed")
        fcntl.fcntl(handle, fcntl.F_SETLEASE, fcntl.F_WRLCK)
        if (
            stamp(os.stat(name, dir_fd=fd, follow_symlinks=False)) != expected
            or fcntl.fcntl(handle, fcntl.F_GETLEASE) != fcntl.F_WRLCK
        ):
            raise OSError("changed")
        os.unlink(name, dir_fd=fd)
    finally:
        os.close(handle)


def checkpoints(req):
    folder = path_for(req["folder"]).resolve(strict=True)
    best = req.get("best", [])
    if req["op"] == "weights":
        return {"folder": str(folder), "rows": weights(folder, best)}
    if (
        req["op"] != "cleanup"
        or len(req["selected"]) > 100
        or str(folder) != req["folder"]
    ):
        raise Problem("path")
    if not sys.platform.startswith("linux"):
        raise Problem("lease")
    fd = os.open(folder, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    deleted, skipped = [], []
    try:
        available = {r["name"]: r for r in weights(fd, best) if not r["reason"]}
        for item in req["selected"]:
            name = item["name"]
            row = available.pop(name, None)
            if item.get("reason") or row is None or row["stamp"] != item["stamp"]:
                skipped.append(name)
                continue
            try:
                delete_idle(fd, name, row["stamp"])
            except (OSError, AttributeError):
                skipped.append(name)
            else:
                deleted.append(name)
    finally:
        os.close(fd)
    return {"deleted": deleted, "skipped": skipped}


def array_info(stream):
    """Parse small .npy headers and primitive samples only, never object payloads."""
    if stream.read(6) != b"\x93NUMPY":
        raise Problem("format")
    version, _ = stream.read(2)
    if version not in (1, 2, 3):
        raise Problem("format")
    length = int.from_bytes(stream.read(2 if version == 1 else 4), "little")
    if not 0 < length <= 16384:
        raise Problem("large")
    header = ast.literal_eval(
        stream.read(length).decode("utf-8" if version == 3 else "latin-1")
    )
    dtype, shape = header["descr"], header["shape"]
    if (
        not isinstance(shape, tuple)
        or len(shape) > 64
        or any(type(v) is not int or not 0 <= v <= 2**63 for v in shape)
    ):
        raise Problem("format")
    result = {
        "dtype": str(dtype)[:256],
        "shape": shape,
        "order": "F" if header["fortran_order"] else "C",
    }
    formats = {
        "f2": "e",
        "f4": "f",
        "f8": "d",
        "i1": "b",
        "i2": "h",
        "i4": "i",
        "i8": "q",
        "u1": "B",
        "u2": "H",
        "u4": "I",
        "u8": "Q",
        "b1": "?",
    }
    if isinstance(dtype, str) and dtype[1:] in formats:
        fmt = (">" if dtype[0] == ">" else "<") + formats[dtype[1:]]
        count = 1
        for n in shape:
            count = min(1024, count * n)
        raw = stream.read(struct.calcsize(fmt) * count)
        if len(raw) != struct.calcsize(fmt) * count:
            raise Problem("format")
        values = [v[0] for v in struct.iter_unpack(fmt, raw)]
        finite = [x for x in values if math.isfinite(x)]
        result["first"] = [x if math.isfinite(x) else str(x) for x in values[:12]]
        if finite:
            result["sample_count"] = len(finite)
            result["sample_min"], result["sample_max"] = min(finite), max(finite)
    return result


def cloud(stream, ext):
    """Read bounded geometry samples. Never load OBJ materials or linked files."""
    header, fields, types = [], [], []
    metadata = {}
    vertices = False
    limit = 4096
    if ext in (".ply", ".pcd"):
        for _ in range(128):
            line = stream.readline(2049)
            if not line or len(line) > 2048:
                raise Problem("format")
            text = line.decode("ascii", "replace").strip()
            header.append(text[:200])
            parts = text.lower().split()
            if not parts:
                continue
            field, data = parts[0], parts[1:]
            metadata[field] = data
            if field == "element":
                vertices = data[0] == "vertex"
                if vertices:
                    limit = min(limit, int(data[1]))
            elif field == "property" and vertices:
                fields.append(data[-1])
                types.append(data[0])
            if field in ("end_header", "data"):
                break
        else:
            raise Problem("format")
    if ext == ".pcd":
        fields = metadata.get("fields", [])
        if any(n != "1" for n in metadata.get("count", [])):
            return {"header": header, "points": []}
        if "points" in metadata:
            limit = min(limit, int(metadata["points"][0]))
        types = [
            a + b for a, b in zip(metadata.get("type", []), metadata.get("size", []))
        ]
    columns = [fields.index(n) for n in ("x", "y", "z")] if fields else [0, 1, 2]
    mode = metadata.get("data", metadata.get("format", ["ascii"]))[0]
    if mode == "ascii":
        lines = stream.read(1024**2).decode("utf-8", "replace").splitlines()
        if ext == ".obj":
            lines = (line[1:] for line in lines if line.startswith(("v ", "v\t")))
        rows = (line.split() for line in lines)
    else:
        formats = {
            "float": "f",
            "float32": "f",
            "double": "d",
            "float64": "d",
            "char": "b",
            "uchar": "B",
            "short": "h",
            "ushort": "H",
            "int": "i",
            "uint": "I",
            "f4": "f",
            "f8": "d",
            "i1": "b",
            "u1": "B",
            "i2": "h",
            "u2": "H",
            "i4": "i",
            "u4": "I",
        }
        if (
            mode not in ("binary", "binary_little_endian", "binary_big_endian")
            or not types
            or len(types) != len(fields)
            or any(key not in formats for key in types)
        ):
            return {"header": header, "points": []}
        order = ">" if mode == "binary_big_endian" else "<"
        record = struct.Struct(order + "".join(formats[key] for key in types))
        raw = stream.read(min(1024**2, record.size * max(0, limit)))
        rows = record.iter_unpack(raw[: len(raw) // record.size * record.size])
    points = []
    for parts in islice(rows, max(0, limit)):
        try:
            point = [float(parts[i]) for i in columns]
            if all(math.isfinite(v) and abs(v) < 1e30 for v in point):
                points.append(point)
        except (ValueError, IndexError):
            continue
    return {"header": header, "points": points}


def hdf(stream):
    import h5py

    rows = []

    def walk(node, prefix="", depth=0):
        if depth >= 8:
            return
        for key in node:
            if len(rows) >= 128:
                break
            name = prefix + "/" + key[:180]
            if not isinstance(node.get(key, getlink=True), h5py.HardLink):
                rows.append({"name": name, "type": "link"})
                continue
            item = node[key]
            if isinstance(item, h5py.Dataset):
                rows.append(
                    {"name": name, "dtype": str(item.dtype)[:180], "shape": item.shape}
                )
            elif isinstance(item, h5py.Group):
                rows.append({"name": name, "type": "group"})
                walk(item, name, depth + 1)

    with h5py.File(stream, "r") as file:
        walk(file)
    return rows


def inspect_stream(stream, ext):
    if ext in (".yaml", ".yml", ".csv", ".tsv", ".json", ".jsonl"):
        raw = stream.read(65537)
        text = raw[:65536].decode("utf-8-sig", "replace")
        if ext == ".json" and len(raw) <= 65536:
            try:
                text = json.dumps(json.loads(text), indent=2, ensure_ascii=False)
            except ValueError:
                pass
        return {
            "text": text[:65536],
            "truncated": len(raw) > 65536 or len(text) > 65536,
        }
    if ext == ".npy":
        return array_info(stream)
    if ext == ".npz":
        import zipfile

        with zipfile.ZipFile(stream) as archive:
            rows = []
            for member in islice(archive.infolist(), 64):
                if member.filename.lower().endswith(".npy"):
                    with archive.open(member) as array:
                        rows.append(
                            dict(name=member.filename[:180], **array_info(array))
                        )
            return {"entries": len(archive.filelist), "arrays": rows}
    if ext == ".safetensors":
        length = int.from_bytes(stream.read(8), "little")
        if not 0 < length <= MAX_HEADER:
            raise Problem("large")
        header = json.loads(stream.read(length))
        return [
            {"name": k[:180], "dtype": str(v["dtype"])[:80], "shape": v["shape"][:64]}
            for k, v in islice(header.items(), 256)
            if k != "__metadata__"
        ]
    if ext in (".ply", ".pcd", ".obj", ".xyz"):
        return cloud(stream, ext)
    if ext in (".h5", ".hdf5"):
        return hdf(stream)
    if ext == ".mat":
        first = stream.read(128)
        stream.seek(0)
        if first.startswith((b"MATLAB 7.3", b"\x89HDF")):
            return hdf(stream)
        from scipy.io import whosmat

        return [
            {"name": k[:180], "shape": s, "dtype": d}
            for k, s, d in whosmat(stream)[:128]
        ]
    if ext == ".parquet":
        from pyarrow.parquet import ParquetFile

        data = ParquetFile(stream)
        return {
            "rows": data.metadata.num_rows,
            "row_groups": data.metadata.num_row_groups,
            "schema": [
                {"name": field.name[:180], "type": str(field.type)[:180]}
                for field in islice(data.schema_arrow, 128)
            ],
        }
    raise Problem("unsupported")


def preview(request):
    path = path_for(request["path"])
    flags = os.O_RDONLY | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(path, flags)
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode):
            raise Problem("format")
        return {
            "name": path.name,
            "size": info.st_size,
            "data": inspect_stream(stream, path.suffix.lower()),
        }


def distributed():
    """Only expose known training variables belonging to this SSH user."""
    rows = []
    with os.scandir("/proc") as entries:
        for proc in islice(entries, 16384):
            if not proc.name.isdigit():
                continue
            try:
                if proc.stat().st_uid != os.geteuid():
                    continue
                base = Path(proc.path)
                with (base / "environ").open("rb") as stream:
                    data = stream.read(131072)
                info = {}
                for item in data.split(b"\0"):
                    key, _, value = item.decode("utf8", "replace").partition("=")
                    if key in (
                        "RANK",
                        "LOCAL_RANK",
                        "WORLD_SIZE",
                        "MASTER_ADDR",
                        "MASTER_PORT",
                        "CUDA_VISIBLE_DEVICES",
                        "SLURM_PROCID",
                        "SLURM_JOB_ID",
                    ):
                        info[key] = value[:128]
                if any(k in info for k in ("RANK", "WORLD_SIZE", "SLURM_PROCID")):
                    rows.append(dict(pid=int(proc.name), **info))
            except (OSError, ValueError):
                continue
            if len(rows) >= 512:
                break
    return rows


def launch(req):
    """One explicitly approved command. The SSH client confirms just before spawn."""
    import signal
    import tempfile

    root = path_for(req["workdir"]).resolve(strict=True)
    script = Path(req["script"]).expanduser()
    if not script.is_absolute():
        script = root / script
    if (
        not root.is_dir()
        or script.suffix not in (".py", ".sh")
        or not script.is_file()
        or not str(req["gpu"]).isdecimal()
        or not isinstance(req["args"], list)
    ):
        raise Problem("path")
    cmd = []
    if req["env"]:
        prefix = req["env"]
        if prefix.startswith(("/", "~/")):
            selector = ["-p", str(path_for(prefix))]
        else:
            selector = ["-n", prefix]
        cmd.extend(
            [conda_tool(req.get("conda")), "run", "--no-capture-output", *selector]
        )
    cmd.extend(["bash" if script.suffix == ".sh" else "python3", str(script)])
    if req["config"]:
        cmd.extend(["--config", os.path.expanduser(req["config"])])
    cmd.extend(req["args"])
    env = dict(
        os.environ, CUDA_DEVICE_ORDER="PCI_BUS_ID", CUDA_VISIBLE_DEVICES=str(req["gpu"])
    )
    # No process is started on disconnect or pause before this handshake.
    print("RA_READY", flush=True)
    if sys.stdin.readline(8) != "GO\n":
        raise Problem("cancelled")
    with tempfile.NamedTemporaryFile(
        prefix="training-", suffix=".log", dir=root, delete=False
    ) as output:
        process = subprocess.Popen(
            cmd,
            cwd=root,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=output,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
        if hasattr(signal, "alarm"):
            signal.alarm(0)
        print(
            "RA_STARTED " + json.dumps({"pid": process.pid, "log": output.name}),
            flush=True,
        )
    return process.wait()


def dispatch(req):
    if req["op"] == "launch":
        return launch(req)
    action = req["op"]
    if action == "snapshot":
        return snapshot(req)
    if action in ("envs", "packages", "requirements"):
        return conda(req)
    if action in ("weights", "cleanup"):
        return checkpoints(req)
    if action == "preview":
        return preview(req)
    if action == "ranks":
        return distributed()
    raise Problem("unsupported")


def main():
    # Bound parsing even for archives with extreme compression ratios. No pickle,
    # torch.load, YAML constructors, linked models or interpreter from the data path.
    try:
        if sys.platform.startswith("linux"):
            import resource
            import signal

            signal.alarm(25)
            if json.loads(sys.argv[1])["op"] == "preview":
                resource.setrlimit(resource.RLIMIT_AS, (1536 * 1024**2, 1536 * 1024**2))
                resource.setrlimit(resource.RLIMIT_CPU, (12, 14))
                os.environ.update(
                    OPENBLAS_NUM_THREADS="1",
                    OMP_NUM_THREADS="1",
                    MKL_NUM_THREADS="1",
                    HDF5_PLUGIN_PRELOAD="::",
                )
        data = dispatch(json.loads(sys.argv[1]))
        output = json.dumps({"data": data}, allow_nan=False)
        if len(output) > 2 * 1024**2:
            raise Problem("large")
    except Problem as exc:
        output = json.dumps({"error": str(exc)})
    except ImportError as exc:
        output = json.dumps({"error": "module", "module": str(exc.name)[:80]})
    except OSError:
        output = '{"error":"io"}'
    except Exception:  # noqa: BLE001 - do not disclose tracebacks from optional readers
        output = '{"error":"format"}'
    print("RA_RESEARCH " + output)


if __name__ == "__main__":
    main()
