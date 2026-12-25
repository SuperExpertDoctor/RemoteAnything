"""One bounded UTF-8 session file and a separate, short viewer cache."""

import hashlib
import json
import re
import threading
from collections import deque
from dataclasses import dataclass
from pathlib import Path
from tempfile import NamedTemporaryFile

KIB = 1024
DEFAULT_KIB = 1024
MIN_KIB = 64
MAX_KIB = 4096
MAX_RECORDS = 1500


def valid_limit(value):
    return type(value) is int and MIN_KIB <= value <= MAX_KIB


def load_limit(path):
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        limit = data["session_kib"]
        if valid_limit(limit):
            return limit
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return DEFAULT_KIB


def save_limit(path, kib):
    if not valid_limit(kib):
        raise ValueError("会话日志容量超出可选范围。")
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(
        dir=path.parent, delete=False, mode="w", encoding="utf-8"
    ) as out:
        temp = Path(out.name)
        json.dump({"session_kib": kib}, out)
    try:
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)


@dataclass(frozen=True)
class Snapshot:
    cursor: tuple
    count: int
    used: int
    limit: int
    dropped: int
    replace: bool
    lines: tuple


class History:
    """One byte budget for one connection. Batch writes between GUI refreshes."""

    def __init__(self, kib=DEFAULT_KIB, path=None):
        if not valid_limit(kib):
            raise ValueError("会话日志容量超出可选范围。")
        self._lock = threading.Lock()
        self._limit = kib * KIB
        self._view = deque(maxlen=MAX_RECORDS)
        self._data = bytearray()
        self._view_size = 0
        self._generation = self._added = self._dropped = 0
        self._written = 0
        self.path = path
        if path and path.is_file():
            with path.open("rb") as file:
                size = file.seek(0, 2)
                file.seek(max(0, size - self._limit - 1))
                tail = file.read(self._limit + 1)
            if len(tail) > self._limit:
                split = tail.find(b"\n")
                tail = tail[split + 1 :] if split >= 0 else b""
            # Discard a possible partial final line from an interrupted write.
            tail = tail[: tail.rfind(b"\n") + 1]
            self._data.extend(tail)
            self._view.extend(tail.rsplit(b"\n", MAX_RECORDS + 1)[:-1])
            self._view_size = sum(len(line) + 1 for line in self._view)
            self._written = size
            if size != len(self._data):
                self._write(replace=True)

    def _write(self, replace=False):
        if self.path is None:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        actual = self.path.stat().st_size if self.path.exists() else 0
        if replace or actual != self._written:
            # A rollover first removes the expired prefix. Never grow past the cap.
            with self.path.open("wb") as f:
                f.write(self._data)
        else:
            with self.path.open("ab") as f:
                f.write(memoryview(self._data)[self._written :])
        self._written = len(self._data)

    def flush(self):
        with self._lock:
            if self._written != len(self._data):
                self._write()

    def resize(self, kib):
        if not valid_limit(kib):
            raise ValueError("会话日志容量超出可选范围。")
        with self._lock:
            self._limit = kib * KIB
            self._trim()
            self._generation += 1
            self._write(replace=True)

    def _trim(self):
        excess = len(self._data) - self._limit
        if excess <= 0:
            return
        cut = self._data.index(b"\n", excess - 1) + 1
        self._dropped += self._data.count(b"\n", 0, cut)
        del self._data[:cut]
        self._written = 0
        # Most evictions affect older records outside the viewer.
        if self._view_size > len(self._data):
            while self._view and self._view_size > len(self._data):
                self._view_size -= len(self._view.popleft()) + 1

    def clear(self):
        with self._lock:
            self._data.clear()
            self._view.clear()
            self._view_size = 0
            self._added = self._dropped = 0
            self._generation += 1
            self._write(replace=True)

    def append(self, text):
        # Normalize line breaks so truncation can never split a record or UTF-8 character.
        bound = MIN_KIB * KIB
        line = " ".join(text[:bound].splitlines()).replace("\x00", " ")
        encoded = line.encode("utf-8", "replace")
        if len(encoded) >= bound or len(text) > bound:
            prefix = encoded[: bound - 4].decode("utf-8", "ignore")
            encoded = (prefix + "…").encode("utf-8")
        with self._lock:
            self._data.extend(encoded)
            self._data.append(10)
            if len(self._view) == MAX_RECORDS:
                self._view_size -= len(self._view[0]) + 1
            self._view.append(encoded)
            self._view_size += len(encoded) + 1
            self._added += 1
            self._trim()

    def snapshot(self, after=None):
        with self._lock:
            cursor = (self._generation, self._added)
            if after == cursor:
                return None
            count = len(self._view)
            delta = self._added - after[1] if after else count
            replace = not after or after[0] != self._generation or delta >= count
            raw = tuple(self._view)
            if not replace:
                raw = raw[-delta:]
            used, limit, dropped = len(self._data), self._limit, self._dropped
        lines = tuple(r.decode("utf-8", "replace") for r in raw)
        return Snapshot(cursor, count, used, limit, dropped, replace, lines)


def server_log_key(identity):
    (host, port), user = identity
    value = f"{host}_{user}_{port}"
    readable = re.sub(r"[^A-Za-z0-9._-]", "_", value)[:70]
    digest = hashlib.sha256(json.dumps(identity).encode()).hexdigest()[:16]
    return f"server-{readable}-{digest}"


class Journals:
    """Separate capped files per SSH connection, independent of display names."""

    def __init__(self, folder, settings, system):
        self.folder = folder
        self.settings = settings
        self.items = {"session": system}
        self.enabled = system.path is not None
        self.lock = threading.RLock()
        self.errors = {}

    def limit_path(self, key):
        return (
            self.settings
            if key == "session"
            else self.settings.parent / "log_limits" / (key + ".json")
        )

    def history(self, key):
        with self.lock:
            if key not in self.items:
                path = self.limit_path(key)
                limit = load_limit(path if path.is_file() else self.settings)
                try:
                    self.items[key] = History(
                        limit, self.folder / (key + ".log") if self.enabled else None
                    )
                except OSError as exc:
                    self.errors[key] = str(exc)
                    self.items[key] = History(limit)
            return self.items[key]

    def append(self, key, text):
        with self.lock:
            self.history(key).append(text)

    def flush(self, retain):
        with self.lock:
            for key, item in list(self.items.items()):
                if item.path is None:
                    continue
                try:
                    item.flush()
                    self.errors.pop(key, None)
                    if key != "session" and key not in retain:
                        del self.items[key]
                except OSError as exc:
                    self.errors[key] = str(exc)

    def clear_all(self):
        """Clear pending writes and owned logs together. Keep capacity settings."""
        with self.lock:
            if (
                self.enabled
                and self.folder.resolve()
                != self.folder.parent.resolve() / self.folder.name
            ):
                return 1
            failures = 0
            paths = set()
            for key, item in self.items.items():
                try:
                    if item.path:
                        paths.add(item.path)
                        if item.path.is_symlink() or (
                            item.path.exists() and item.path.stat().st_nlink > 1
                        ):
                            failures += 1
                            continue
                    item.clear()
                    self.errors.pop(key, None)
                except OSError as exc:
                    failures += 1
                    self.errors[key] = str(exc)
            if not self.enabled:
                # No session file lock: never modify another writer's files.
                return failures + 1
            for path in self.folder.iterdir():
                if path in paths or not re.fullmatch(
                    r"server-[A-Za-z0-9._-]+-[0-9a-f]{16}\.log", path.name
                ):
                    continue
                try:
                    if path.is_file() and not path.is_symlink():
                        path.unlink()
                except OSError:
                    failures += 1
            return failures

    def choices(self, nodes):
        choices = dict(nodes)
        for path in sorted(self.folder.glob("server-*.log")):
            if not path.is_symlink():
                choices.setdefault(path.stem, path.name)
        choices["session"] = "应用事件与旧版日志"
        return choices
