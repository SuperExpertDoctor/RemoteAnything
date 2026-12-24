"""Bounded, resumable-in-session copies. Commit only a verified sibling temp file."""

import os
import posixpath
import re
import stat
import time
import uuid
from contextlib import suppress


def safe_name(name):
    if (
        not name
        or name in (".", "..")
        or any(c in name for c in "/\\\0:\r\n")
        or (
            os.name == "nt"
            and (
                os.path.isreserved(name)
                if hasattr(os.path, "isreserved")
                else name.endswith((" ", "."))
            )
        )
    ):
        raise ValueError("文件名在本机不可用。")
    if os.name == "nt" and (
        re.match(r"^(con|prn|aux|nul|com[0-9]|lpt[0-9])(\.|$)", name, re.I)
        or any(c in name for c in '<>"|?*')
    ):
        raise ValueError("不支持此 Windows 文件名。")
    return name


def limited(items):
    for index, item in enumerate(items):
        if index >= 20000:
            raise ValueError("目录超过两万项，请在地址栏输入子目录或用终端操作。")
        yield item


def metadata(client, path):
    try:
        info = client.lstat(path) if client else os.lstat(path)
    except FileNotFoundError:
        return None
    if stat.S_ISLNK(info.st_mode) or (
        not client and getattr(os.path, "isjunction", lambda _: False)(path)
    ):
        raise ValueError("不能传输链接或目录联接")
    if not (stat.S_ISDIR(info.st_mode) or stat.S_ISREG(info.st_mode)):
        raise ValueError("只支持普通文件或目录")
    return info


def identity(info):
    return info and (
        info.st_mode,
        info.st_size,
        getattr(info, "st_mtime_ns", info.st_mtime),
        getattr(info, "st_ino", None),
    )


def commit(dst, temp, target, old):
    if identity(metadata(dst, target)) != identity(old):
        raise OSError("传输期间目标已变化，请重新确认")
    if dst:
        if old:
            try:
                dst.posix_rename(temp, target)
            except OSError as exc:
                raise OSError("服务器无法原子替换，请改用保留两者") from exc
        else:
            dst.rename(temp, target)
    elif old:
        os.replace(temp, target)
    elif os.name == "nt":
        os.rename(temp, target)
    else:
        os.link(temp, target)
        os.remove(temp)


def copy_batch(
    client,
    upload,
    source,
    destination,
    names,
    stop,
    report,
    *,
    pause=None,
    resolve=None,
):
    src, dst = (None, client) if upload else (client, None)
    sj, dj = (
        (os.path.join, posixpath.join) if upload else (posixpath.join, os.path.join)
    )
    plan = []
    total = 0
    last = elapsed = processed = written = skipped = 0
    started = time.monotonic()
    policy = None

    def check():
        nonlocal elapsed
        if pause is not None and pause.is_set():
            t = time.monotonic()
            while pause.is_set() and not stop.wait(0.15):
                pass
            elapsed += time.monotonic() - t
        if stop.is_set():
            raise InterruptedError("已取消，已完成的文件会保留")

    def visit(parent, directory, name):
        nonlocal total
        check()
        if len(plan) >= 50000:
            raise ValueError("单次最多传输五万项，请分批选择")
        safe_name(name)
        a, b = sj(parent, name), dj(directory, name)
        info = metadata(src, a)
        if info is None:
            raise FileNotFoundError(a)
        folder = stat.S_ISDIR(info.st_mode)
        plan.append((a, b, info, folder))
        if not folder:
            total += info.st_size
        elif src:
            for child in [
                item.filename for item in limited(src.listdir_iter(a, read_aheads=12))
            ]:
                visit(a, b, child)
        else:
            with os.scandir(a) as entries:
                for child in limited(entries):
                    visit(a, b, child.name)

    for name in names:
        visit(source, destination, name)
    count = sum(not item[-1] for item in plan)
    done = 0
    for a, b, info, folder in plan:
        check()
        old = metadata(dst, b)
        if folder:
            if old is None:
                (dst.mkdir if dst else os.mkdir)(b)
            elif not stat.S_ISDIR(old.st_mode):
                raise ValueError(f"目标存在同名文件，无法创建目录 {b}")
            continue
        size = info.st_size
        if old:
            if not stat.S_ISREG(old.st_mode) or resolve is None:
                raise FileExistsError(b)
            if policy:
                choice = policy
            else:
                t = time.monotonic()
                choice, all_files = resolve(a, b, info, old)
                elapsed += time.monotonic() - t
                if all_files:
                    policy = choice
            if choice == "skip":
                skipped += 1
                processed += size
                continue
            if choice == "both":
                base, ext = posixpath.splitext(b) if dst else os.path.splitext(b)
                for i in range(1, 10001):
                    check()
                    candidate = f"{base} ({i}){ext}"
                    if not metadata(dst, candidate):
                        b, old = candidate, None
                        break
                else:
                    raise ValueError("同名文件过多")
            elif choice != "overwrite":
                raise InterruptedError("传输已取消")
        temp = dj(
            (posixpath if dst else os.path).dirname(b),
            ".ra-" + uuid.uuid4().hex + ".part",
        )
        created = False
        try:
            with src.open(a, "rb") if src else open(a, "rb") as inp:
                with dst.open(temp, "wx") if dst else open(temp, "xb") as out:
                    created = True
                    remaining = size
                    while remaining:
                        check()
                        chunk = inp.read(min(256 * 1024, remaining))
                        if not chunk:
                            raise IOError("源文件在传输时变短")
                        out.write(chunk)
                        remaining -= len(chunk)
                        processed += len(chunk)
                        written += len(chunk)
                        now = time.monotonic()
                        if now - last >= 0.15:
                            speed = written / max(0.01, now - started - elapsed)
                            report(
                                processed,
                                total,
                                (
                                    os.path.basename(a),
                                    done,
                                    count,
                                    skipped,
                                    speed,
                                    written,
                                ),
                            )
                            last = now
            check()
            if metadata(dst, temp).st_size != size or identity(
                metadata(src, a)
            ) != identity(info):
                raise IOError("源文件发生变化或目标长度不符")
            commit(dst, temp, b, old)
            created = False
            done += 1
        finally:
            if created:
                with suppress(OSError):
                    (dst.remove if dst else os.remove)(temp)
    report(total, total, ("完成", done, count, skipped, 0, written))
    return done
