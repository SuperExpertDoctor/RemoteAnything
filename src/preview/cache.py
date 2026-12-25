"""Bounded file preview cache. Only clean, managed copies may be evicted."""

import hashlib
import json
import os
import posixpath
import stat
import time
import uuid
from contextlib import suppress

from transfer.transfer_worker import identity, metadata, safe_name
from i18n import tr

MIB = 1024**2


class LargeFile(Exception):
    pass


def digest(stream, size, output=None):
    checksum = hashlib.sha256()
    left = size
    while left:
        chunk = stream.read(min(128 * 1024, left))
        if not chunk:
            raise OSError(tr("文件已发生变化，请重新打开。"))
        left -= len(chunk)
        checksum.update(chunk)
        if output is not None:
            output.write(chunk)
    if stream.read(1):
        raise OSError(tr("文件已发生变化，请重新打开。"))
    return checksum.hexdigest()


def stamp(path):
    try:
        info = path.lstat()
        if stat.S_ISREG(info.st_mode):
            return info.st_mtime_ns, info.st_size, info.st_ino
    except OSError:
        pass
    return None


def remote_info(client, path):
    info = metadata(client, path)
    if not info or not stat.S_ISREG(info.st_mode):
        raise ValueError(tr("只允许预览普通文件。"))
    return info


def entry_path(root, server, remote):
    name = safe_name(posixpath.basename(remote))
    identity = [server.host.lower(), server.ssh, server.user, remote]
    key = hashlib.sha256(json.dumps(identity).encode()).hexdigest()
    return root / key / ("preview-" + name)


def save_state(path, info, checksum):
    record = path.parent / "state.json"
    temp = record.with_suffix(".tmp")
    temp.write_text(
        json.dumps([info.st_size, info.st_mtime, checksum]), encoding="utf8"
    )
    os.replace(temp, record)


def read_state(path):
    try:
        size, modified, checksum = json.loads(
            (path.parent / "state.json").read_text("utf8")
        )
        return size, modified, checksum
    except (ValueError, TypeError, OSError):
        return None


def clean_copy(path, state):
    if not state or not stamp(path) or path.stat().st_size != state[0]:
        return False
    try:
        with path.open("rb") as source:
            return digest(source, state[0]) == state[2]
    except OSError:
        return False


class Cache:
    def __init__(self, root):
        self.root = root
        self.pinned = set()

    def files(self):
        if self.root.is_dir():
            for folder in self.root.iterdir():
                if len(folder.name) != 64 or folder.is_symlink() or not folder.is_dir():
                    continue
                for path in folder.iterdir():
                    if path.is_symlink() or not path.is_file():
                        continue
                    if path.name == ".partial":
                        path.unlink(missing_ok=True)
                    elif path.name.startswith("preview-"):
                        yield path

    def trim(self, limit, hours, reserve=0, all_unused=False):
        files = list(self.files())
        total = sum(path.stat().st_size for path in files)
        count = len(files)

        def age(path):
            return (
                (path.parent / "state.json").stat().st_mtime
                if (path.parent / "state.json").exists()
                else path.stat().st_mtime
            )

        cutoff = time.time() - 3600 * hours
        for path in sorted(files, key=age):
            if path in self.pinned or (
                not all_unused
                and age(path) > cutoff
                and total + reserve <= limit
                and count < 512
            ):
                continue
            state = read_state(path)
            if not clean_copy(path, state):
                continue
            try:
                path.unlink()
                total -= state[0]
                count -= 1
                (path.parent / "state.json").unlink(missing_ok=True)
                with suppress(OSError):
                    path.parent.rmdir()
            except OSError:
                continue
        if reserve and (total + reserve > limit or count >= 512):
            raise OSError(tr("缓存空间不足，请清理缓存或使用文件传输助手。"))
        return total

    def fetch(self, client, server, remote, limit, hours, threshold, confirmed=False):
        path = entry_path(self.root, server, remote)
        info = remote_info(client, remote)
        size = info.st_size
        if size > limit:
            raise OSError(tr("缓存空间不足，请清理缓存或使用文件传输助手。"))
        if size > threshold and not confirmed:
            raise LargeFile(size)
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        path.parent.mkdir(mode=0o700, exist_ok=True)
        if path.parent.is_symlink() or path.is_symlink():
            raise OSError(tr("缓存路径无效"))
        if path.exists():
            state = read_state(path)
            if not clean_copy(path, state):
                if not state:
                    raise OSError(tr("缓存副本未验证，请检查缓存目录。"))
                return path, True
            if state[:2] == (size, info.st_mtime):
                os.utime(path.parent / "state.json", None)
                return path, False
            if path in self.pinned:
                raise OSError(
                    tr("远端已变化。请先关闭本地副本并在缓存设置中释放，再重新打开。")
                )
        if len(self.pinned) >= 64:
            raise OSError(tr("请先在缓存设置中释放已关闭的预览。"))
        self.trim(limit, hours, size)
        path.parent.mkdir(mode=0o700, exist_ok=True)
        temp = path.parent / ".partial"
        try:
            with client.open(remote, "rb") as incoming, temp.open("xb") as out:
                checksum = digest(incoming, size, out)
            if identity(remote_info(client, remote)) != identity(info):
                raise OSError(tr("文件已发生变化，请重新打开。"))
            os.replace(temp, path)
            save_state(path, info, checksum)
            return path, False
        finally:
            temp.unlink(missing_ok=True)

    def sync(self, client, path, remote, limit):
        """Compare content too, since SFTP modification times may be coarse."""
        state = read_state(path)
        local = stamp(path)
        if (
            not state
            or not local
            or local[1] > limit
            or sum(f.stat().st_size for f in self.files()) > limit
        ):
            raise OSError(tr("无法同步本地副本，请使用文件传输助手。"))
        info = remote_info(client, remote)
        conflict = tr("远端文件已改变，已取消同步。本地修改已保留。")
        if state[:2] != (info.st_size, info.st_mtime):
            raise OSError(conflict)
        temp = posixpath.join(
            posixpath.dirname(remote), ".remoteanything-" + uuid.uuid4().hex
        )
        created = False
        try:
            with client.open(temp, "wx") as out:
                created = True
                client.chmod(temp, 0o600)
                with path.open("rb") as source:
                    checksum = digest(source, local[1], out)
            client.chmod(temp, info.st_mode & 0o777)
            with client.open(remote, "rb") as source:
                if digest(source, info.st_size) != state[2]:
                    raise OSError(conflict)
            if stamp(path) != local or identity(
                remote_info(client, remote)
            ) != identity(info):
                raise OSError(conflict)
            client.posix_rename(temp, remote)
            created = False
            save_state(path, remote_info(client, remote), checksum)
        finally:
            if created:
                with suppress(OSError):
                    client.remove(temp)
