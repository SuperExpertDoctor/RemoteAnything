"""One application data root. Apply a verified migration before opening live stores.

The tiny location pointer stays at the installation's original writable home.
No content is deleted from a user's source directory. A failed copy never
publishes a new pointer, even if the process is interrupted.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import tempfile
from pathlib import Path

from .archive import MiB, check, link, read_json, write_json

POINTER = ".remoteanything-root.json"
PENDING = ".remoteanything-move.json"


def current(home):
    pointer = home / POINTER
    if not pointer.exists():
        return home
    try:
        target = Path(read_json(pointer, 16384)["path"])
        if (
            target.is_absolute()
            and target.is_dir()
            and (target / "archive/profiles/preferences.ini").is_file()
        ):
            return target
    except (OSError, ValueError, KeyError, TypeError):
        pass
    raise OSError("数据根目录不可用，请检查磁盘连接")


def validate(old, target):
    if not target.is_absolute() or link(target):
        raise ValueError("请输入完整的本机绝对路径")
    target = target.resolve()
    old = old.resolve()
    if target == old or target in old.parents or old in target.parents:
        raise ValueError("新旧目录不能相同或互相包含")
    if target.exists() and (not target.is_dir() or any(target.iterdir())):
        raise ValueError("请选择一个空目录")
    if not target.parent.is_dir() or not os.access(target.parent, os.W_OK):
        raise ValueError("目标目录不可写")
    return target


def plan(home, old, destination):
    target = validate(old, Path(destination))
    write_json(home / PENDING, {"old": str(old), "target": str(target)})


def items(old):
    from PySide6.QtCore import QSettings
    from ops.paths import owned

    prefs = QSettings(
        str(old / "archive/profiles/preferences.ini"), QSettings.IniFormat
    )
    logs = Path(prefs.value("ops/logdir", str(old / "logs")))
    cfg = json.loads(prefs.value("ops/config", "{}"))
    samples = Path(cfg.get("folder") or old / "samples")
    # Only the application's own subdirectories are copied, never the entire
    # portable directory (which could be the user's desktop or a source tree).
    for sub in (
        "archive/profiles",
        "archive/records",
        "tensorboard",
        "exports",
        "cache/preview-v1",
    ):
        directory = old / sub
        if not directory.exists():
            continue
        if link(directory):
            raise ValueError("迁移不支持链接目录")
        for base, dirs, files in os.walk(
            directory, followlinks=False, onerror=lambda e: (_ for _ in ()).throw(e)
        ):
            base = Path(base)
            for d in dirs:
                if link(base / d):
                    raise ValueError("迁移不支持链接目录")
            for name in files:
                p = base / name
                if link(p) or not p.is_file():
                    raise ValueError("迁移不支持链接目录")
                if name.endswith(".lock") or name == ".gitkeep":
                    continue
                yield p, p.relative_to(old)
    for root, folder, suffix in [
        (logs, "logs", ".log"),
        (samples, "samples", ".sqlite3"),
    ]:
        for path in owned(root, suffix):
            yield path, Path(folder) / path.name
            if suffix == ".sqlite3":
                for tail in ("-wal", "-journal"):
                    side = path.with_name(path.name + tail)
                    if side.is_file() and not link(side):
                        yield side, Path(folder) / side.name


def migrate(home, cancel=None, progress=None):
    from PySide6.QtCore import QSettings

    request = read_json(home / PENDING, 16384)
    old = current(home)
    if str(old) == request["target"]:
        (home / PENDING).unlink()
        return old
    if request["old"] != str(old):
        raise ValueError("原目录已经变更")
    target = validate(old, Path(request["target"]))
    files = list(items(old))
    check(cancel)
    total = sum(p.stat().st_size for p, _ in files)
    if total + 16 * MiB > shutil.disk_usage(target.parent).free:
        raise OSError("目标磁盘可用空间不足")
    with tempfile.TemporaryDirectory(prefix=".ra-migrate-", dir=target.parent) as tmp:
        stage = Path(tmp)
        done = 0
        for source, rel in files:
            check(cancel)
            dest = stage / rel
            dest.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            first = hashlib.sha256()
            size = source.stat().st_size
            with source.open("rb") as reader, dest.open("xb") as writer:
                if os.name != "nt":
                    os.fchmod(writer.fileno(), 0o600)
                while buf := reader.read(512 * 1024):
                    check(cancel)
                    first.update(buf)
                    writer.write(buf)
                    done += len(buf)
                    if progress:
                        progress(done, total)
            second = hashlib.sha256()
            with dest.open("rb") as f:
                while data := f.read(512 * 1024):
                    check(cancel)
                    second.update(data)
            if first.digest() != second.digest() or source.stat().st_size != size:
                raise OSError("校验失败，继续使用原目录")
        prefs = QSettings(
            str(stage / "archive/profiles/preferences.ini"), QSettings.IniFormat
        )
        prefs.setValue("ops/logdir", str(target / "logs"))
        cfg = json.loads(prefs.value("ops/config", "{}"))
        cfg["folder"] = str(target / "samples")
        prefs.setValue("ops/config", json.dumps(cfg, ensure_ascii=False))
        prefs.sync()
        if prefs.status() != QSettings.NoError:
            raise OSError("新配置写入失败")
        del prefs
        check(cancel)
        validate(old, target)
        if target.exists():
            target.rmdir()  # Only the empty folder selected by the user.
        stage.rename(target)
    write_json(home / POINTER, {"path": str(target)})
    (home / PENDING).unlink(missing_ok=True)
    return target


def startup(home):
    """Invoked once the single-instance lock is acquired, before Window()."""
    from PySide6.QtCore import QTimer, Qt
    from PySide6.QtWidgets import QMessageBox, QProgressDialog
    from threading import Event, Thread
    from .archive import Cancelled
    from i18n import tr

    old = current(home)
    if not (home / PENDING).is_file():
        return old
    cancelled = Event()
    state = [0, 0, None]

    def report(n, total):
        state[:2] = [n, total]

    def run():
        try:
            migrate(home, cancelled, report)
        except Exception as e:
            state[2] = e

    worker = Thread(target=run)
    progress = QProgressDialog(tr("正在校验并复制数据…"), tr("取消"), 0, 1000)
    progress.setWindowTitle("RemoteAnything")
    progress.setMinimumWidth(420)
    progress.setWindowModality(Qt.ApplicationModal)
    progress.setAutoClose(False)
    progress.setMinimumDuration(0)
    progress.canceled.connect(cancelled.set)
    poll = QTimer(progress)

    def update():
        if not worker.is_alive():
            poll.stop()
            progress.accept()
            return
        progress.setValue(min(999, 1000 * state[0] // max(1, state[1])))

    poll.timeout.connect(update)
    worker.start()
    poll.start(80)
    progress.exec()
    if worker.is_alive():
        cancelled.set()
    worker.join()
    if state[2] is not None:
        (home / PENDING).unlink(missing_ok=True)
        if not isinstance(state[2], Cancelled):
            QMessageBox.warning(
                None,
                "RemoteAnything",
                tr("迁移失败，保留原目录") + "\n" + tr(str(state[2])),
            )
    return current(home)
