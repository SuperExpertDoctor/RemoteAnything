"""Asynchronous reader pool scoped to a workspace. Only the GUI commits results."""

import json
import queue
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from PySide6.QtWidgets import QMessageBox

from i18n import tr
from notifications import Event, notify
from session import background

from . import cache
from .model import Detector, append_points
from .rich_data import flatten
from .rich_data import merge as merge_rich

if TYPE_CHECKING:
    from .reader import Reader


@dataclass
class Snapshot:
    reader: "Reader"
    points: dict
    timestamp: float
    delta: dict | None = None  # None denotes a local restore, never an alert sample.
    extra: object = None
    tail_state: tuple | None = None
    output: tuple | None = None
    changed: bool = False
    rich: dict | None = None


class Source:
    def __init__(self, node, job, config, root):
        self.node, self.job = node, job
        self.key = cache.key(node, job)
        self.path = root / (self.key + ".scalars.gz")
        self.config = config
        self.reader = self.pending = None
        self.cancel = threading.Event()
        self.saving = None
        self.busy = self.loaded = self.blocked = self.bootstrapped = False
        self.next = self.timestamp = self.files = self.last_save = 0
        self.rich = {}
        self.kind = "all"
        self.preview_mode = {}
        self.points = {}
        self.detectors = {}
        self.status = ""
        self.backend = ""
        self.failure = ""
        self.backlog = False
        self.cursor = None
        self.zoom = None
        self.focus = None
        self.grid_offset = 0
        self.metric_pages = None
        self.metric_mode = "manual"
        self.previous_metrics = None
        self.filters = {}
        self.fallback = False
        self.generation = node.generation
        self.tail_state = None

    def close(self):
        self.cancel.set()
        if self.saving:
            self.saving.set()
        if pending := self.pending:
            background(pending.close)

    @property
    def points(self):
        return self._points

    @points.setter
    def points(self, value):
        self._points = value
        self._index_size = -1

    @property
    def rich(self):
        return self._rich

    @rich.setter
    def rich(self, value):
        self._rich = value
        self._index_size = -1

    def _index(self):
        # Poll results replace the dictionary atomically. Avoid re-sorting
        # every metric for each tile or series during the same revision.
        size = (len(self._points), len(self.rich))
        if self._index_size != size:
            by_run = {}
            for collection in (self._points, self.rich):
                for (run, tag), values in collection.items():
                    if values:
                        by_run.setdefault(run, set()).add(tag)
            self._tags_by_run = by_run
            self._tags = sorted(set().union(*by_run.values()))
            self._runs = sorted(by_run)
            self._index_size = size

    @property
    def tags_by_run(self):
        self._index()
        return self._tags_by_run

    @property
    def tags(self):
        self._index()
        return self._tags

    @property
    def runs(self):
        self._index()
        return self._runs

    def view_state(self):
        """Changes that require rebuilding controls instead of refreshing chart lines."""
        return (
            self.failure,
            self.blocked,
            self.backend,
            self.status,
            self.files,
            self.backlog,
            # Tags can move between runs without changing either flat list.
            self.tags_by_run,
            bool(self.timestamp),
        )

    @property
    def output(self):
        if not self.config.get("tail") or not self.config.get("output"):
            return None
        return self.config["output"], self.config.get("finish", "Training completed")

    @property
    def monitored(self):
        return bool(self.config.get("rules") or self.output)

    def poll(self, transport, token, reply):
        from .reader import Reader, RemoteUnavailable

        """One completion per worker. Neither the cursor nor cached rows are advanced here."""
        result = err = None
        blocked = False
        try:
            mode = "sftp" if self.fallback else self.config.get("mode", "auto")
            recursive = self.config.get("recursive", True)
            reader = Reader(self.job.board.logdir, recursive=recursive, mode=mode)
            self.pending = reader
            if self.cancel.is_set() or token != self.node.generation:
                return
            if transport is None:
                data, state, ts = cache.load(self.path)
                if not recursive:
                    data = {key: v for key, v in data.items() if key[0] == "."}
                extras = state.pop("summaries", [])
                rich = merge_rich({}, extras) if isinstance(extras, list) else {}
                if not recursive:
                    rich = {k: v for k, v in rich.items() if k[0] == "."}
                # Pre-plugin TFRecord cursors need one pass to discover historical media.
                reader.state = (
                    {} if state.get("files") and "plugins" not in state else state
                )
                reader.files = sum(
                    recursive or "/" not in key for key in state.get("files", {})
                )
                reader.backend = "cache"
                result = Snapshot(reader, data, ts, rich=rich)
                return
            # Reader only replaces state after a successful query. A private
            # instance isolates all metadata if the connection changes mid-poll.
            previous = self.reader.state if self.reader else {}
            reader.state = previous
            delta = reader.read(transport)
            if self.cancel.is_set() or token != self.node.generation:
                return
            points = append_points(
                self.points, delta, reader.resets, reader.purges, budget=50000
            )
            rich = merge_rich(
                self.rich, getattr(reader, "rich", []), reader.resets, reader.purges
            )
            reader.rich = []
            result = Snapshot(reader, points, time.time(), delta, rich=rich)
            result.changed = bool(
                delta or reader.purges or reader.resets or previous != reader.state
            )
            result.output = self.output
            result.tail_state = self.tail_state
            if not reader.backlog and result.output:
                result.extra, result.tail_state = self.tail(
                    transport, result.output, self.tail_state
                )
        except Exception as exc:  # noqa: BLE001 - propagate worker failures through the GUI queue
            err = str(exc)[:240] or type(exc).__name__
            blocked = isinstance(exc, RemoteUnavailable)
        finally:
            self.pending = None
            reply.put((self, token, result, err, blocked))

    @staticmethod
    def tail(transport, output, previous):
        from paramiko import SSHException

        """Inspect bounded new output, including markers split across appends."""
        from monitor import run_json

        path, finish = output
        code = f"""import os,json,stat
p=os.path.expanduser({path!r})
key,offset={previous!r} or ('',0)
marker={finish!r}.encode()
if not stat.S_ISREG(os.stat(p).st_mode): raise ValueError()
with open(p,'rb') as f:
 st=os.fstat(f.fileno())
 if not stat.S_ISREG(st.st_mode): raise ValueError()
 new=str(st.st_ino)
 start=st.st_size if not key else offset if key==new and offset<=st.st_size else 0
 pos=max(0,start-max(18,len(marker)))
 f.seek(pos)
 text=f.read(65536+start-pos)
 end=f.tell()
def hit(data,pattern):
 return bool(pattern) and pattern in data[max(0,start-pos-len(pattern)+1):]
print('RA_RESULT '+json.dumps([new,end,hit(text.lower(),b'cuda out of memory'),hit(text,marker)]))
"""
        try:
            key, offset, oom, done = run_json(transport, code)
            return (oom, done), (key, offset)
        except (OSError, EOFError, ValueError, TypeError, SSHException):
            return "error", previous

    def check(self, delta, extra):
        r = self.reader
        for rule in self.config.get("rules", []):
            run, tag = rule["run"], rule["tag"]
            k = run, tag
            d = self.detectors.setdefault(k, Detector())
            cuts = r.purges.get(run, {})
            if run in r.resets or tag in cuts or "*" in cuts:
                d.reset()
            if (
                r.backlog
                or r.stats.get("inaccessible")
                or r.stats.get("limited")
                or k not in self.points
            ):
                d.pause()
                continue
            init = not self.bootstrapped or d.last_update is None
            if init:
                d.reset()
            samples = self.points[k] if init else delta.get(run, {}).get(tag, [])
            for kind, msg in d.assess(
                samples, time.monotonic(), rule, initial=init
            ).items():
                status = {
                    "target": Event.THRESHOLD,
                    "invalid": Event.INVALID,
                    "best": Event.BEST,
                    "rise": Event.RISE,
                    "stall": Event.STALL,
                }[kind]
                yield status, f"{run} · {tag} · {msg}"
        if extra and extra != "error":
            for yes, event in zip(extra, (Event.OOM, Event.FINISH)):
                if yes:
                    yield event, self.config.get("output", "")
        if not r.backlog:
            self.bootstrapped = True


class Service:
    def __init__(self, window):
        self.w = window
        self.prefs = window.preferences
        self.root = Path(self.prefs.fileName()).parent / "metrics"
        self.pool = OrderedDict()
        self.results = queue.SimpleQueue()
        self.selected = {}
        self.current = None
        self.comparing = set()
        self.resource = {}
        self.lab_keys = set()
        self.watch_keys = set()
        self.viewing = False

    def config(self, node, job):
        k = cache.key(node, job)
        try:
            cfg = json.loads(self.prefs.value("views/" + k, "{}"))
            if isinstance(cfg, dict):
                return cfg
        except (ValueError, TypeError):
            pass
        return {}

    def store(self, src):
        self.prefs.setValue(
            "views/" + src.key, json.dumps(src.config, ensure_ascii=False)
        )

    def _remove(self, key):
        src = self.pool.pop(key)
        src.close()
        self.comparing.discard(src)
        if self.current is src:
            self.current = None

    def release(self, node):
        """Drop a finished session's RAM buffers without erasing its saved views."""
        for key, src in list(self.pool.items()):
            if src.node is node:
                self._remove(key)
        for key in list(self.resource):
            if key[0] is node:
                del self.resource[key]

    def _balance(self, budget=150_000):
        # Never mutate a list that a worker may still be reading or saving.
        sizes = [(sum(map(len, s.points.values())), s) for s in self.pool.values()]
        if sum(n for n, _ in sizes) <= budget:
            return
        # Reserve the largest share for the visible chart and active comparisons.
        visible, rest = [], []
        for item in sizes:
            (visible if self._displayed(item[1]) else rest).append(item)
        # Let either group use spare capacity before shortening any curves.
        background = min(sum(n for n, _ in rest), budget // 3)
        reserved = min(sum(n for n, _ in visible), budget - background)
        for group, available in ((visible, reserved), (rest, budget - reserved)):
            for i, (size, src) in enumerate(sorted(group, key=lambda item: item[0])):
                limit = available // (len(group) - i)
                if size > limit:
                    src.points = append_points(src.points, {}, set(), {}, budget=limit)
                    if self._displayed(src):
                        self.w.dirty = True
                available -= sum(map(len, src.points.values()))

    def get(self, node, job):
        k = cache.key(node, job)
        src = self.pool.get(k)
        if src is not None and src.node is not node:
            self._remove(k)
            src = None
        if not src:
            if len(self.pool) >= max(10, min(20,len(self.lab_keys | self.watch_keys))):
                pinned = {self.current, *self.comparing}
                candidate = next(
                    (
                        i
                        for i, s in self.pool.items()
                        if s not in pinned and not s.monitored and i not in self.lab_keys and i not in self.watch_keys
                    ),
                    None,
                )
                if candidate is None:
                    return None
                self._remove(candidate)
            src = self.pool[k] = Source(node, job, self.config(node, job), self.root)
        self.pool.move_to_end(k)
        src.job = job
        return src

    def clear(self):
        for src in self.pool.values():
            src.close()
        self.pool.clear()
        self.resource.clear()
        self.selected.clear()
        self.current = None
        self.comparing.clear()
        self.results = queue.SimpleQueue()

    def clear_cache(self, owner):
        if (
            QMessageBox.question(
                owner,
                tr("清空指标缓存"),
                tr("将删除本机指标和读取位置，无法恢复。远端事件文件不受影响。"),
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No,
            )
            != QMessageBox.Yes
        ):
            return
        self.clear()
        try:
            with cache.LOCK:
                cache.trim(self.root, 0)
        except OSError as e:
            QMessageBox.warning(owner, tr("清理失败"), str(e))
        self.w.dirty = True

    def _displayed(self, src):
        return (
            self.viewing
            and (src is self.current or src in self.comparing)
            and self.w.screens.currentWidget() is self.w.root
            and self.w.page == 1
        )

    def _accept(self, src, result):
        reader = src.reader = result.reader
        src.loaded = True
        if result.rich is not None:
            src.rich = result.rich
        src.points = result.points
        src.timestamp = result.timestamp
        src.files = reader.files
        src.backend = reader.backend
        src.backlog = reader.backlog
        src.failure = ""
        src.blocked = False
        if result.delta is None:
            return
        extra = None
        if result.output == src.output:
            extra = result.extra
            src.tail_state = result.tail_state
        warning = [
            tr(k) + " " + str(reader.stats[k])
            for k in ("corrupt", "skipped", "limited", "inaccessible")
            if reader.stats.get(k)
        ]
        if extra == "error":
            warning.append(tr("无法读取训练输出"))
        src.status = " · ".join(warning)
        if (
            result.changed
            and self.prefs.value("train/disk", True, type=bool)
            and (not reader.backlog or src.timestamp - src.last_save > 15)
        ):
            budget = self.prefs.value("train/cache", 500, type=int) * 1024**2
            if src.saving:
                src.saving.set()
            src.saving = threading.Event()
            src.last_save = src.timestamp
            background(
                cache.save,
                src.path,
                src.points,
                (
                    dict(reader.state, summaries=flatten(src.rich))
                    if src.rich
                    else reader.state
                ),
                src.timestamp,
                budget,
                src.saving,
            )
        if src.key in self.watch_keys and getattr(self.w, "lab", None):
            self.w.lab.sampling.observe(src, result.delta)
        for status, message in src.check(result.delta, extra):
            notify(self.w, src.node, status, src.job.board.name, message)

    def status_update(self):
        while not self.results.empty():
            src, token, res, err, blocked = self.results.get()
            src.busy = False
            if src.cancel.is_set() or token != src.node.generation:
                continue
            restored = res is not None and res.delta is None
            if not restored and (not src.node.active or not src.node.conn):
                continue
            old = src.view_state()
            if err:
                src.failure = err
                src.blocked = blocked
                for d in src.detectors.values():
                    d.pause()
            elif res:
                self._accept(src, res)
            visible = self._displayed(src)
            delay = src.config.get(
                "interval", self.prefs.value("train/interval", 10, type=int)
            )
            slow = self.prefs.value("train/slow", False, type=bool)
            if slow:
                delay = max(60, delay)
            observed = visible or src.key in self.lab_keys
            if not observed or not self.w.isVisible() or self.w.isMinimized():
                delay = max(30, delay)
            if (
                src.backlog
                and not err
                and not slow
                and observed
                and self.w.isVisible()
                and not self.w.isMinimized()
            ):
                delay = 1
            src.next = 0 if restored else time.monotonic() + delay
            if visible:
                if old != src.view_state():
                    self.w.dirty = True
                else:
                    self.refresh_charts()

    def _sync_jobs(self):
        nodes = self.w.nodes
        for n, j in list(self.selected.items()):
            if (n is not None and n not in nodes) or not any(
                j in node.jobs for node in ([n] if n else nodes)
            ):
                self.selected.pop(n)
        for n, kind in list(self.resource):
            if n not in nodes or not n.active:
                self.resource.pop((n, kind))
        jobs = {}
        for node in nodes:
            for job in node.jobs:
                if job.board.mode != "launch":
                    continue
                key = cache.key(node, job)
                src = self.pool.get(key)
                if key not in jobs or (src and src.node is node and src.job is job):
                    jobs[key] = (node, job)
        for key, src in list(self.pool.items()):
            if key not in jobs or jobs[key][0] is not src.node:
                self._remove(key)
                continue
            src.job = jobs[key][1]
            n = src.node
            if (
                not n.active
                and not getattr(n, "recover", False)
                and not self._displayed(src)
            ):
                self._remove(key)
                continue
            if src.generation != n.generation or not n.active:
                if src.generation != n.generation and (pending := src.pending):
                    background(pending.close)
                src.generation = n.generation
                src.fallback = src.blocked = src.bootstrapped = False
                src.failure = ""
                src.next = 0
                src.tail_state = None
                for detector in src.detectors.values():
                    detector.pause()
        for key, (node, job) in jobs.items():
            if key not in self.pool and node.active:
                cfg = self.config(node, job)
                if cfg.get("rules") or (cfg.get("tail") and cfg.get("output")):
                    self.get(node, job)

    def tick(self):
        self._sync_jobs()
        self.status_update()
        self._balance()
        now = time.monotonic()
        in_flight = sum(s.busy for s in self.pool.values())
        for src in list(self.pool.values()):
            if in_flight >= 3:
                break
            if src.busy or src.blocked or now < src.next:
                continue
            if not self._displayed(src) and not src.monitored and src.key not in self.lab_keys and src.key not in self.watch_keys:
                continue
            n = src.node
            restore = not src.loaded and self.prefs.value("train/disk", True, type=bool)
            transport = None
            if not restore:
                if not n.active or not n.conn:
                    continue
                transport = getattr(n.conn, "transport", None)
                if not callable(getattr(transport, "open_session", None)):
                    continue
            src.busy = True
            in_flight += 1
            background(src.poll, transport, n.generation, self.results)

    def check_storage(self, node):
        from disk_settings import load
        rule = load(self.prefs, self.w.log_key(node))
        hit, low, total = rule.evaluate(node.host.disks, node.host.disk_complete)
        key = (node, Event.DISK)
        if hit is None:
            # An incomplete snapshot breaks a streak, but cannot clear an active alarm.
            if self.resource.get(key, 0) < rule.samples:
                self.resource.pop(key, None)
            return
        self.limits(
            node,
            Event.DISK,
            [
                tr("{0} / {1} 块磁盘空间不足").format(len(low), total),
                *(f"{mount}  {free / 2**30:.2f} GiB" for mount, free, *_ in low),
            ]
            if hit
            else [],
            required=rule.samples,
        )

    def limits(self, node, kind, values, required=None):
        key = node, kind
        if not values:
            self.resource.pop(key, None)
            return
        required = required or self.prefs.value(
            "alerts/vramSamples", self.prefs.value("alerts/samples", 3, type=int), type=int
        )
        if self.resource.get(key, 0) >= required:
            return
        count = self.resource[key] = self.resource.get(key, 0) + 1
        if count == required:
            notify(
                self.w, node, kind, tr("资源监视"), ", ".join(map(str, values))[:300]
            )
