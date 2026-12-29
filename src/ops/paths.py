"""Copy, verify and switch application-owned files. User files are never moved."""

import hashlib
import os
import re
import shutil
import tempfile
from pathlib import Path

from PySide6.QtCore import QLockFile

from session_log import History, Journals, load_limit

OWNED = re.compile(r"server-[A-Za-z0-9._-]+-[a-f0-9]{16}\.(sqlite3|log)$")


def owned(folder, suffix):
    if not folder.is_dir():
        return []
    return [
        p
        for p in folder.iterdir()
        if (OWNED.fullmatch(p.name) or (p.name == "session.log" and suffix == ".log"))
        and p.suffix == suffix
        and p.is_file()
        and not p.is_symlink()
        and p.stat().st_nlink == 1
    ]


def digest(path):
    h = hashlib.sha256()
    with path.open("rb") as src:
        while part := src.read(256 * 1024):
            h.update(part)
    return h.digest()


def local_volumes():
    """Enumerate local writable targets in a worker, skipping network mounts."""
    home = Path.home()
    roots = [home]
    if os.name == "nt":
        import ctypes

        api = ctypes.windll.kernel32
        mask = api.GetLogicalDrives()
        for i in range(26):
            if mask & (1 << i):
                root = Path(chr(65 + i) + ":\\")
                if api.GetDriveTypeW(str(root)) in (2, 3):
                    roots.append(root)
    else:
        try:
            with open("/proc/self/mountinfo", errors="replace") as table:
                for row in table:
                    before, _, after = row.partition(" - ")
                    fields, info = before.split(), after.split()
                    if (
                        len(fields) > 5
                        and len(info) > 1
                        and info[1].startswith("/dev/")
                        and "ro" not in fields[5].split(",")
                    ):
                        path = Path(
                            re.sub(
                                r"\\([0-7]{3})", lambda m: chr(int(m[1], 8)), fields[4]
                            )
                        )
                        if not str(path).startswith(
                            ("/proc/", "/sys/", "/dev/", "/var/lib/")
                        ):
                            roots.append(path)
                    if len(roots) >= 128:
                        break
        except OSError:
            pass
    result = {}
    for p in roots:
        try:
            if not p.is_dir() or not os.access(p, os.W_OK):
                continue
            dev = p.stat().st_dev
            if dev in result:
                continue
            usage = shutil.disk_usage(p)
            if usage.total and not (
                os.name != "nt" and os.statvfs(p).f_flag & os.ST_RDONLY
            ):
                result[dev] = (p, usage.free, usage.total)
        except OSError:
            pass
    return list(result.values())


def validate(a, b):
    if (
        not a.is_absolute()
        or not b.is_absolute()
        or str(a) == a.anchor
        or str(b) == b.anchor
    ):
        raise ValueError("请选择本机绝对路径，不能使用磁盘根目录")
    if a == b or a in b.parents or b in a.parents:
        raise ValueError("采样和日志需要两个独立目录")
    for p in (a, b):
        p.mkdir(exist_ok=True, parents=True, mode=0o700)
        with tempfile.TemporaryFile(dir=p) as f:
            f.write(b"ra")


def transfer(old, new, copy):
    a, b = new
    validate(a, b)
    staged = []
    try:
        for prev, target, suffix in zip(old, new, (".sqlite3", ".log")):
            if prev == target:
                continue
            if owned(target, suffix):
                raise ValueError("目标路径已有数据，请选择新的空目录")
            if not copy:
                continue
            files = owned(prev, suffix)
            if (
                sum(p.stat().st_size for p in files) + 1024**2
                > shutil.disk_usage(target).free
            ):
                raise ValueError("目标磁盘可用空间不足")
            for path in files:
                dst = target / path.name
                with path.open("rb") as f, dst.open("xb") as out:
                    staged.append(dst)
                    if os.name != "nt":
                        os.chmod(dst, 0o600)
                    shutil.copyfileobj(f, out, 256 * 1024)
                if digest(path) != digest(dst):
                    raise ValueError("校验失败，继续使用原目录")
        return len(staged)
    except Exception:
        for p in staged:
            p.unlink(missing_ok=True)
        raise


def relocate(w, samples, logs, copy, done):
    engine = w.ops
    if engine.migrating:
        raise ValueError("正在处理…")
    old = (Path(engine.config["folder"]).resolve(), w.journals.folder.resolve())
    if not samples.is_absolute() or not logs.is_absolute():
        raise ValueError("请输入完整的本机绝对路径")
    new = samples.resolve(), logs.resolve()
    if old == new:
        return done("保存位置未改变")
    if new[0] == old[1] or new[1] == old[0]:
        raise ValueError("不能交换采样库与日志的位置")
    if w.log_views:
        raise ValueError("请先关闭会话日志窗口")
    lock = None
    if new[1] != old[1]:
        validate(*new)
        lock = QLockFile(str(new[1] / "session.lock"))
        if not lock.tryLock(0):
            raise ValueError("新日志位置正被其他客户端占用")
    w.flush_logs()
    for n in list(engine.states):
        engine.reset(n, "更改存储位置")
    engine.migrating = True

    def resume(msg):
        engine.migrating = False
        for a, k in engine.buffered:
            engine.record(*a, **k)
        engine.buffered.clear()
        for title, text, node in engine.messages:
            w.log(title, text, node)
        engine.messages.clear()
        done(msg)

    def fail(msg):
        if lock:
            lock.unlock()
        resume(msg)

    def switch(count):
        if lock:
            try:
                newlog = History(load_limit(w.log_settings), new[1] / "session.log")
                journals = Journals(new[1], w.log_settings, newlog)
            except (OSError, RuntimeError, ValueError) as exc:
                return fail(str(exc))
            if w.log_lock.isLocked():
                w.log_lock.unlock()
            w.log_lock = lock
            w.logs = newlog
            w.journals = journals
            w.log_error = ""
            w.preferences.setValue("ops/logdir", str(new[1]))
        if new[0] != old[0]:
            if not copy:
                engine.save(
                    "archives",
                    list(dict.fromkeys([str(old[0])] + engine.load("archives", [])))[
                        :32
                    ],
                )
            engine.configure(folder=str(new[0]))
        w.preferences.sync()
        resume("保存位置已切换，原文件保留")

    if not engine.submit(
        "migrate", lambda: transfer(old, new, copy), switch, fail, pool=engine.writer
    ):
        fail("任务繁忙，请稍后重试")
