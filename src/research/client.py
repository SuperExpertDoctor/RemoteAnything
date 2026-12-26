"""Research queries over the existing login. No automatic retries on write operations."""

import hashlib
import json
import os
import shlex
import stat
import time
from pathlib import Path

from i18n import language
from session import read_available

SOURCE = Path(__file__).with_name("reader.py").read_text(encoding="utf-8-sig")
ERRORS = {
    "format": ("格式无法读取或文件不完整。", "Invalid or incomplete file."),
    "path": ("请检查远端路径和所选文件。", "Check the remote path and selection."),
    "io": ("无法读取文件，请检查路径和权限。", "Check the file path and permissions."),
    "tool": (
        "远端命令失败，请检查 Conda 环境。",
        "Remote command failed. Check your Conda installation.",
    ),
    "conda": (
        "找不到 Conda，请填写可执行文件路径。",
        "Conda was not found. Enter its executable path.",
    ),
    "large": ("结果超出安全读取上限。", "Result exceeds the safe reading limit."),
    "module": ("远端 Python 缺少模块", "Missing module in remote Python"),
    "unsupported": (
        "不支持此格式。模型权重不会反序列化。",
        "Unsupported format. Model weights are never deserialized.",
    ),
    "lease": (
        "无法验证文件占用状态，已保留。",
        "Cannot verify file usage. Files retained.",
    ),
    "ssh": (
        "远端未返回结果，请检查 SSH 和 Python 3。",
        "No response. Check SSH and remote Python 3.",
    ),
    "timeout": ("远端请求超时。", "Remote request timed out."),
}


def t(zh, en):
    return en if language() == "en" else zh


def query(transport, request, cancel, interpreter="python3"):
    args = json.dumps(request, separators=(",", ":"))
    if len(args) > 90000:
        raise ValueError(t(*ERRORS["large"]))
    command = shlex.join([interpreter, "-I", "-c", SOURCE, args])
    if cancel.is_set():
        raise InterruptedError()
    with transport.open_session(timeout=8) as channel:
        channel.set_combine_stderr(True)
        channel.settimeout(25)
        channel.exec_command(command)
        deadline = time.monotonic() + 28
        buf = bytearray()
        while not cancel.is_set():
            block = read_available(channel)
            buf.extend(block)
            if len(buf) > 2 * 1024**2 + 65536:
                raise ValueError(t(*ERRORS["large"]))
            if channel.exit_status_ready() and not channel.recv_ready():
                break
            if time.monotonic() > deadline:
                raise TimeoutError(t(*ERRORS["timeout"]))
            if not block:
                cancel.wait(0.04)
        if cancel.is_set():
            raise InterruptedError()
    for line in reversed(buf.splitlines()):
        if line.startswith(b"RA_RESEARCH "):
            result = json.loads(line[12:])
            if "data" in result:
                return result["data"]
            explanation = t(*ERRORS.get(result["error"], ERRORS["ssh"]))
            raise ValueError((explanation + " " + result.get("module", "")).strip())
    raise ValueError(t(*ERRORS["ssh"]))


def key(*parts):
    return hashlib.sha256(json.dumps(parts).encode("ascii")).hexdigest()[:24]


def shell_path(value):
    if not value or any(c in value for c in "\0\r\n"):
        raise ValueError(t(*ERRORS["path"]))
    if value == "~":
        return '"$HOME"'
    if value.startswith("~/"):
        return '"$HOME"/' + shlex.quote(value[2:])
    if value.startswith("-"):
        value = "./" + value
    return shlex.quote(value)


def resume(fields, checkpoint):
    """Review-only template. Expand tilde safely and quote every user-controlled value."""
    script = fields["script"].strip()
    if not script:
        raise ValueError(t("请先填写训练脚本。", "Enter the training script first."))
    args = ["bash" if script.endswith(".sh") else "python", shell_path(script)]
    if fields["config"]:
        args.extend(["--config", shell_path(fields["config"])])
    args.extend(["--resume", shell_path(checkpoint)])
    lines = []
    if fields["env"]:
        lines.append("conda activate " + shell_path(fields["env"]))
    if fields["workdir"]:
        lines.append("cd -- " + shell_path(fields["workdir"]))
    lines.append(" ".join(args))
    return " &&\n".join(lines)


def package_diff(left, right):
    a = {name.casefold(): (version, pip) for name, version, pip in left}
    b = {name.casefold(): (version, pip) for name, version, pip in right}

    def fmt(item):
        return (item[0] + (" (pip)" if item[1] else "")) if item else "—"

    return [
        (name, fmt(a.get(name)), fmt(b.get(name)))
        for name in sorted(a.keys() | b.keys())
        if a.get(name) != b.get(name)
    ]


def versions(rows):
    data = {name.casefold(): version for name, version, _ in rows}
    choices = {
        "Python": ["python"],
        "PyTorch": ["pytorch", "torch"],
        "CUDA": [
            "pytorch-cuda",
            "cuda-version",
            "cudatoolkit",
            "cuda",
            "cuda-runtime",
            "nvidia-cuda-runtime-cu12",
            "nvidia-cuda-runtime-cu11",
        ],
        "TensorFlow": [
            "tensorflow",
            "tensorflow-gpu",
            "tensorflow-cpu",
            "tensorflow-base",
        ],
    }
    return "    ·    ".join(
        f"{label}  " + next((data[k] for k in keys if k in data), "—")
        for label, keys in choices.items()
    )


def environment_yaml(prefix, rows):
    env = json.dumps(prefix.rstrip("/").split("/")[-1], ensure_ascii=False)
    lines = ["name: " + env, "dependencies:"]
    native = [f"{name}={version}" for name, version, pip in rows if not pip]
    pips = [f"{name}=={version}" for name, version, pip in rows if pip]
    if pips and not any(p.startswith("pip=") for p in native):
        native.append("pip")
    lines.extend("  - " + json.dumps(entry) for entry in sorted(native))
    if pips:
        lines.append("  - pip:")
        lines.extend("      - " + json.dumps(entry) for entry in sorted(pips))
    return "\n".join(lines) + "\n"


def save_record(root, record):
    import uuid

    root.mkdir(parents=True, exist_ok=True)
    target = root / (
        time.strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:12] + ".json"
    )
    with target.open("x", encoding="utf-8") as file:
        json.dump(record, file, ensure_ascii=False, indent=2)
    return target


def history(root):
    if not root.is_dir():
        return []
    import heapq

    paths = heapq.nlargest(
        300,
        (
            path
            for path in root.glob("*.json")
            if not path.is_symlink() and path.is_file()
        ),
    )
    result = []
    for path in paths:
        try:
            with path.open("rb") as stream:
                record = json.loads(stream.read(128 * 1024))
            if (
                isinstance(record, dict)
                and isinstance(record.get("fields"), dict)
                and isinstance(record.get("metadata", {}), dict)
                and isinstance(record.get("time"), (float, int))
                and record["time"] >= 0
                and isinstance(record.get("metric", ""), str)
            ):
                time.localtime(record["time"])
                result.append((path, record))
        except (ValueError, RecursionError, OSError, OverflowError):
            continue
    return result


def download(transport, folder, rows, destination, stop, report):
    from files import sftp
    from transfer.transfer_worker import copy_batch, safe_name

    with sftp(transport) as client:
        names = []
        for item in rows:
            if stop.is_set():
                raise InterruptedError()
            name = safe_name(item["name"])
            target = os.path.join(destination, name)
            if os.path.lexists(target):
                raise FileExistsError(target)
            info = client.lstat(folder.rstrip("/") + "/" + name)
            if (
                not stat.S_ISREG(info.st_mode)
                or info.st_size != item["size"]
                or info.st_mtime != int(item["mtime"])
            ):
                raise OSError(
                    t("权重已变化，请刷新。", "Checkpoint changed. Refresh the list.")
                )
            names.append(name)
        return copy_batch(client, False, folder, destination, names, stop, report)
