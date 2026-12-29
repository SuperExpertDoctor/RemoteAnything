"""Coordinate experiment watches without owning a second SSH connection."""

from __future__ import annotations

import hashlib
import threading
import time
from collections import OrderedDict
from functools import lru_cache
from pathlib import Path

from i18n import tr

from . import archive
from .runstate import TITLES, Run, options, signature

MAX_WATCH = 8
MAX_CACHED = 16
_lock = threading.Lock()


@lru_cache(maxsize=1)
def helper():
    return (
        Path(__file__).resolve().parents[1] / "mobile/shared/artifacts.py"
    ).read_text(encoding="utf-8") + "\ndispatch = read_artifacts\n"


def request(transport, data, cancel=None):
    from ssh_request import run_request

    return run_request(transport, helper(), data, timeout=14, cancelled=cancel)


def record_path(root, key, name):
    stem = hashlib.sha256((key + "\0" + name).encode()).hexdigest()
    return archive.safe_path(root, "observations/" + stem + ".json")


def restore(root, key, name):
    file = record_path(root, key, name)
    if file.exists():
        data = archive.read_json(file)
        if isinstance(data, dict) and data.get("name") == name:
            return Run.load(key, data)
    return None


def store(root, key, name, data, seq):
    with _lock:
        path = record_path(root, key, name)
        if path.exists() and archive.read_json(path).get("sequence", 0) > seq:
            return
        archive.write_json(path, dict(data, sequence=seq))


def archived(g, run):
    info = g.metadata.get("observations", {}).get(run)
    if info:
        return Run.load(g.key, info, True)
    result = Run(g.key, run, offline=True)
    result.parameters(
        g.params.get(run, {}), g.metadata.get("created", 0), "TensorBoard"
    )
    # Old archives only contain unassociated server series. Do not charge those
    # samples to a run, even if a timestamp or PID happens to coincide.
    return result


def hparams(src, run):
    result = {}
    for (name, _), series in src.rich.items():
        if name == run and series and series[-1][2]["kind"] == "hparams":
            result.update(archive.params(series[-1][2]["payload"]))
    return result


class Sampling:
    def __init__(self, lab):
        self.lab = lab
        self.w = lab.w
        self.runs = OrderedDict()
        self.shutdown = False
        self.cancel = threading.Event()
        self.pending = set()
        self.save_errors = set()
        self.serial = 0

    def close(self):
        self.shutdown = True
        self.cancel.set()
        self.w.training.watch_keys.clear()
        for state in self.runs.values():
            if state.dirty and (state.key, state.name) not in self.save_errors:
                try:
                    store(
                        self.lab.root,
                        state.key,
                        state.name,
                        state.export(),
                        time.time_ns(),
                    )
                except (OSError, ValueError):
                    self.w.log("实验中心", "保存运行记录失败")
        self.runs.clear()

    def find(self, key, name):
        return self.runs.get((key, name))

    def ensure(self, key, name):
        pair = key, name
        if pair in self.runs:
            self.runs.move_to_end(pair)
            return self.runs[pair]
        while len(self.runs) >= MAX_CACHED:
            candidate = next(
                (
                    p
                    for p, s in self.runs.items()
                    if not s.active and p not in self.pending
                ),
                None,
            )
            if not candidate:
                return None
            old = self.runs.pop(candidate)
            self.save(old, True)
        state = Run(key, name)
        self.runs[pair] = state
        self.pending.add(pair)
        root = self.lab.root

        def done(saved):
            self.pending.discard(pair)
            if self.find(*pair) is not state or self.shutdown:
                return
            if saved:
                self.runs[pair] = saved
                saved.scan_done = True
            self.lab.update_content()

        def failed(msg):
            state.errors["save"] = tr("运行记录不可读，已保留原文件")
            self.save_errors.add(pair)
            done(None)

        if not self.w.ops.submit(
            ("observation-read", pair),
            lambda: restore(root, key, name),
            done,
            failed,
            owner=self.lab,
        ):
            self.pending.discard(pair)
            self.runs.pop(pair, None)
            return None
        return state

    def save(self, s, force=False):
        pair = (s.key, s.name)
        now = time.monotonic()
        if (
            not s.dirty
            or pair in self.save_errors
            or (not force and now - s.last_snapshot < 30)
        ):
            return
        self.serial += 1
        root = self.lab.root
        snapshot = s.export()
        seq = time.time_ns()

        def fail(reason):
            s.dirty = True
            s.errors["save"] = tr("保存运行记录失败")

        def done(_):
            s.errors.pop("save", None)

        if self.w.ops.submit(
            ("observation-save", pair, self.serial),
            lambda: store(root, *pair, snapshot, seq),
            done,
            fail,
            owner=self.lab,
        ):
            s.last_snapshot = now
            s.dirty = False

    def activate(self, s):
        if (s.key, s.name) in self.pending or not s.cfg["enabled"]:
            return
        if not s.active and sum(v.active for v in self.runs.values()) >= MAX_WATCH:
            s.errors["limit"] = tr("最多同时监控 8 次运行，请先暂停其他运行。")
            return
        s.errors.pop("limit", None)
        s.active = True
        self.w.training.watch_keys.add(s.key[5:])

    def configure(self, s, cfg, fresh=False):
        new = options(cfg)
        before = signature(s.cfg["items"])
        after = signature(new["items"])
        if fresh or (before and after != before and (s.history or s.events)):
            previous = s
            previous.active = False
            previous.batch += 1
            s = previous.successor()
            self.runs[(s.key, s.name)] = s
        s.pinned = True
        s.configure(new)
        s.scan_done = True
        s.suggestions = []
        s.active = False
        self.activate(s)
        self.save(s, True)
        return s

    def bundle(self, key, names, log=False, resources=True, config=True):
        return {
            name: s.export(log and s.cfg["archive_log"], resources, config)
            for (k, name), s in self.runs.items()
            if k == "live:" + key
            and name in names
            and (s.history or s.versions or s.events or (log and s.log.lines))
        }

    def tick(self):
        if self.shutdown:
            return
        training = self.w.training
        focused = (
            (self.lab.focus, self.lab.monitor_run)
            if self.lab.section in ("monitor", "incidents")
            else None
        )
        for pair, state in list(self.runs.items()):
            if (
                state.active
                and pair != focused
                and not state.pinned
                and not state.cfg["items"]
            ):
                state.active = False
                state.batch += 1
                state.pause()
                self.save(state, True)
        active = [s for s in self.runs.values() if s.active]
        training.watch_keys = {s.key[5:] for s in active}
        now = time.monotonic()
        if not active:
            return
        if not self.lab.isVisible():
            self.lab.scan_live()
        for s in active:
            pair = self.lab.live.get(s.key)
            if not pair:
                s.active = False
                s.pause()
                self.save(s, True)
                continue
            node, job = pair
            if not node.active or not node.conn:
                if s.generation != -1:
                    s.pause()
                    s.generation = -1
                    s.batch += 1
                    s.next_sample = 0
                self.save(s)
                continue
            if s.generation != node.generation:
                s.generation = node.generation
                s.pause()
                s.batch += 1
                s.next_sample = 0
            src = training.get(node, job)
            if src and src.failure:
                s.last_metric = 0
            self.publish(s, node, job)
            self.save(s)
            if (
                s.outstanding
                or s.next_sample > now
                or not callable(
                    getattr(getattr(node.conn, "transport", None), "open_session", None)
                )
            ):
                continue
            # Avoid more than two extra helper calls at once, including across reconnects.
            if sum(r.outstanding for r in self.runs.values()) < 2:
                self.poll(s, node, job, now)

    def poll(self, s, node, job, now):
        cfg = s.cfg
        data = dict(
            action="observe", items=cfg["items"], log=cfg["log"], cursor=s.log.cursor
        )
        scan = not s.scan_done and not data["items"]
        if scan:
            data = dict(action="processes", path=job.board.logdir, run=s.name)
        elif cfg["config"] and now >= s.next_config:
            data["config"] = cfg["config"]
        if not scan and not any(data.get(k) for k in ("log", "config", "items")):
            s.next_sample = now + cfg["interval"]
            return
        transport = node.conn.transport
        token = s.batch

        def current():
            s.outstanding = False
            return (
                not self.shutdown
                and s.active
                and s.batch == token
                and node.active
                and node.conn
                and node.conn.transport is transport
                and node.generation == s.generation
            )

        def fail(_):
            if not current():
                return
            s.pause()
            s.errors["connection"] = tr("采样暂不可用，请检查 SSH 或远程 Python 3")
            s.next_sample = time.monotonic() + max(5, cfg["interval"])
            if scan:
                s.scan_done = True

        def done(reply):
            if not current():
                return
            s.next_sample = now + cfg["interval"]
            try:
                if scan:
                    s.scan_done = True
                    matches = [r for r in reply["rows"] if r["writer"]]
                    if len(matches) == 1 and not reply["limited"]:
                        s.configure(dict(cfg, items=matches))
                    else:
                        s.suggestions = matches[:32]
                    s.next_sample = 0
                else:
                    s.receive(reply)
                    if data.get("config"):
                        s.next_config = now + max(15, cfg["interval"])
                    if reply.get("log", {}).get("more"):
                        s.next_sample = min(s.next_sample, time.monotonic() + 1)
                self.publish(s, node, job)
            except (ValueError, KeyError, TypeError, IndexError, OverflowError):
                fail("")
            if (
                self.lab.section in ("monitor", "incidents")
                and not self.w.isMinimized()
            ):
                self.lab.update_content()

        cancel = self.cancel
        s.outstanding = self.w.ops.submit(
            ("observer", s.id),
            lambda: request(transport, data, cancel),
            done,
            fail,
            owner=self.lab,
        )

    def observe(self, src, delta):
        # Called only for fresh successful SSH reads, never disk cache imports.
        for (key, name), s in list(self.runs.items()):
            if not s.active or key != "live:" + src.key:
                continue
            if src.backlog or src.reader.stats.get("inaccessible"):
                s.last_metric = 0
                continue
            lines = {tag: v for (r, tag), v in src.points.items() if r == name}
            if name in src.reader.resets and s.last_metric:
                s = self.configure(s, dict(s.cfg, items=[]), fresh=True)
                s.scan_done = False
            if not s.cfg["config"]:
                s.parameters(hparams(src, name), src.timestamp, "TensorBoard")
            s.metrics(
                lines, src.timestamp, delta.get(name), src.config.get("interval", 10)
            )
            self.publish(s, src.node, src.job)

    def publish(self, s, node, job):
        from notifications import Event, notify

        if not s.alerts:
            return
        for event in s.alerts[:4]:
            detail = tr(TITLES[event["kind"]])
            if event["kind"] == "vram":
                detail = "GPU " + event["scope"] + " · " + detail
            if event["step"] is not None:
                detail += f" · Step {event['step']:,}"
            notify(
                self.w,
                node,
                Event.TRAINING,
                job.board.name + " · " + s.name,
                detail,
                "run:" + s.id + ":" + event["id"],
            )
        s.alerts.clear()
        self.save(s, True)

    def open_event(self, uid):
        _, identity, event = uid.split(":", 2)
        state = next((s for s in self.runs.values() if s.id == identity), None)
        if not state or state.key not in self.lab.live:
            return False
        self.lab.run_focus = state.key
        self.lab.monitor_run = state.name
        self.lab.run_choices[state.key] = state.name
        self.lab.selected_incident = event
        self.w.experiments("incidents", [state.key])
        return True
