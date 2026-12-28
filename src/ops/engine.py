"""One independent collector per connected endpoint, no UI or SSH calls on the DB thread."""

import json
import queue
import threading
import time
import uuid
import weakref
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

from PySide6.QtCore import QTimer
from shiboken6 import isValid

from i18n import tr
from notifications import Event, notify, operation_failed
from tasks.operations import remote

from . import ai, store
from . import domain as d


@dataclass
class State:
    key: str
    deadline: float = 0
    disk_next: float = 0
    pane_next: float = 0
    sample_started: float = 0
    missing: set = field(default_factory=set)
    job_traces: dict = field(default_factory=dict)
    frame: dict = field(default_factory=dict)
    last: dict = field(default_factory=dict)
    groups: dict = field(default_factory=dict)
    policy: d.Evaluator = field(default_factory=d.Evaluator)
    pending: dict = field(default_factory=dict)
    deferred: dict = field(default_factory=dict)
    latest: dict = field(default_factory=dict)
    error: str = ""
    touched: float = 0
    disk_index: int = 0
    revision: int = 0
    generation: int = -1
    cancel: threading.Event = field(default_factory=threading.Event)

    def forget(self):
        self.cancel.set()
        self.cancel = threading.Event()
        self.policy.reset()
        self.frame = {}
        self.groups = {}
        self.missing.clear()
        self.job_traces.clear()
        self.last = {}
        self.pending = {}
        self.deferred.clear()
        self.revision += 1
        self.touched = 0
        self.deadline = self.pane_next = 0


def sample(transport, managed, options, panes, registry, previous, cancel):
    from ssh_request import run_request
    from tasks.operations import PROGRAM

    payload = {
        "action": "survey",
        "items": [
            {
                k: r[k]
                for k in (
                    "uid",
                    "pid",
                    "start",
                    "name",
                    "mode",
                    "token",
                    "boot",
                    "receipt",
                )
                if k in r
            }
            for r in managed
        ][:64],
        "others": options["scope"],
        "panes": panes,
        "gpu": options.get("reuse_gpu") is None,
    }
    data = run_request(transport, PROGRAM, payload, cancelled=cancel, timeout=19)
    if cancel.is_set():
        raise ValueError("已断开")
    cache = options.get("reuse_gpu")
    if cache is not None:
        # A PID can be reused between independent collectors. Join only on start ticks.
        data["gpu"] = []
        for r in data["rows"]:
            pid = r["pid"]
            if pid in cache:
                tick, gpu = cache[pid]
                if tick is None or tick != r["start"]:
                    r["gpu_unknown"] = True
                else:
                    data["gpu"].extend(gpu)
    rows = d.normalize(data, registry, previous, options["interval"])
    groups = {scope: d.aggregate(rows, scope, registry) for scope in d.SCOPES}
    return data, groups


class Engine:
    def __init__(self, w, base):
        self.w = w
        self.base = Path(base)
        self.config = {**d.DEFAULTS, **self.load("config", {})}
        self.config["folder"] = self.config.get("folder") or str(self.base / "samples")
        self.rules = self.load("rules", None)
        if self.rules is None:
            self.rules = d.examples()
        self.states = weakref.WeakKeyDictionary()
        self.pool = ThreadPoolExecutor(max_workers=5, thread_name_prefix="ra-sample")
        self.writer = ThreadPoolExecutor(max_workers=1, thread_name_prefix="ra-store")
        self.models = ThreadPoolExecutor(max_workers=1, thread_name_prefix="ra-ai")
        self.timer = QTimer(w)
        self.timer.setInterval(90)
        self.timer.timeout.connect(self.drain)
        self.done = queue.SimpleQueue()
        self.busy = set()
        self.model_cancel = threading.Event()
        self.expires = 0
        self.calls = deque()
        self.ai_result = ""
        self.ai_state = ""
        self.closed = False
        self.migrating = False
        self.buffered = deque(maxlen=512)
        self.messages = deque(maxlen=1024)
        self.view = None
        self.cli_state = {}
        self.scan_cancel = threading.Event()
        QTimer.singleShot(1200, w, lambda: self.discover() if not self.closed else None)

    def load(self, key, otherwise):
        try:
            return json.loads(self.w.preferences.value("ops/" + key, ""))
        except (TypeError, ValueError):
            return otherwise

    def save(self, key, data):
        self.w.preferences.setValue("ops/" + key, store.encode(data))

    def state(self, n):
        from tasks.history import restore

        restore(self, n)
        key = self.w.log_key(n)
        st = self.states.get(n)
        if not st or st.key != key or st.generation != n.generation:
            if st:
                st.forget()
            st = self.states[n] = State(key, generation=n.generation)
            path = self.db(n)
            # Reconcile before subsequent writes, without blocking first paint.
            self.submit(
                ("reconcile", key),
                lambda: store.reconcile(path),
                lambda count: (
                    self.refresh(n) if count and self.states.get(n) is st else None
                ),
                pool=self.writer,
            )
        return st

    def members(self, n):
        return self.load("members/" + self.w.log_key(n), [])

    def set_members(self, n, members):
        self.save("members/" + self.w.log_key(n), members)
        self.reset(n, "成员登记已变更")
        s = self.state(n)
        s.disk_next = 0
        self.refresh(n)

    def db(self, n):
        return Path(self.config["folder"]) / (self.w.log_key(n) + ".sqlite3")

    def roots(self, n):
        return [
            Path(p) / self.db(n).name
            for p in [self.config["folder"], *self.load("archives", [])]
        ]

    def enabled(self, n):
        return self.load("enabled/" + self.w.log_key(n), self.config["enabled"])

    def rules_for(self, n):
        return [
            r
            for r in self.rules
            if r["enabled"] and (not r["server"] or r["server"] == self.w.log_key(n))
        ]

    def set_rules(self, rules):
        self.rules = [d.checked(r) for r in rules]
        self.model_cancel.set()
        self.model_cancel = threading.Event()
        self.save("rules", self.rules)
        for n, s in list(self.states.items()):
            self.reset(n, "规则已变更")
            s.latest = {
                k: v
                for k, v in s.latest.items()
                if any(r["id"] == k for r in self.rules)
            }
            s.deadline = 0

    def reset(self, n, reason):
        s = self.states.get(n)
        if s:
            self.invalidate(n, s, reason)
            s.forget()

    def configure(self, **changes):
        for n in list(self.states):
            if set(changes) & {"enabled", "scope", "interval", "folder"}:
                self.reset(n, "采样设置已变更")
        if set(changes) & {
            "ai",
            "provider",
            "binary",
            "probe",
            "timeout",
            "hint",
            "auto",
        }:
            self.model_cancel.set()
            self.model_cancel = threading.Event()
            self.expires = 0
            self.ai_state = self.ai_result = ""
        self.config.update(changes)
        self.save("config", self.config)

    def submit(
        self, key, fn, callback=lambda _: None, failed=None, owner=None, pool=None
    ):
        if self.closed or key in self.busy or len(self.busy) >= 96:
            return False
        self.busy.add(key)
        future = (pool or self.pool).submit(fn)

        def done(f):
            if not self.closed:
                self.done.put((key, f, callback, failed, owner))

        future.add_done_callback(done)
        if not self.timer.isActive():
            self.timer.start()
        return True

    def drain(self):
        for _ in range(18):
            if self.done.empty() or self.closed:
                break
            key, f, cb, err, owner = self.done.get()
            self.busy.discard(key)
            if f.cancelled() or owner is not None and not isValid(owner):
                continue
            try:
                result = f.result()
            except Exception as exc:  # noqa: BLE001 - worker failures must reach the page
                if err:
                    err(str(exc)[:300])
                else:
                    self.w.log("管理", str(exc)[:240])
            else:
                cb(result)
        if not self.busy:
            self.timer.stop()

    def refresh(self, n, sample=False):
        v = self.view
        if self.w.page == 2 and n.task_page == 4 and hasattr(n, "task_view"):
            v = n.task_view()
        if v and isValid(v) and v.isVisible() and getattr(v, "n", None) is n:
            if sample and self.w.page in (12, 13, 14):
                if hasattr(v, "update_target"):
                    v.update_target()
                return
            v.update_rows()

    def tick(self):
        if self.closed or self.migrating:
            return
        for n in self.w.nodes:
            if not n.active or not n.conn:
                if n in self.states and self.states[n].touched:
                    self.reset(n, "SSH 中断")
                continue
            view = (
                (
                    self.w.filter is n
                    or (self.w.page == 2 and not self.w.filter and n.task_page == 4)
                )
                and self.w.page in (2, 11, 12, 13, 14)
                and self.w.isVisible()
                and self.w.screens.currentWidget() is self.w.root
            )
            if self.enabled(n) or self.rules_for(n) or view:
                self.collect(n)
            elif (
                n in self.states
                and self.states[n].frame
                and time.time() - self.states[n].touched > 90
            ):
                self.states[n].forget()

    def collect(self, n, force=False):
        s = self.state(n)
        now = time.time()
        transport = getattr(n.conn, "transport", None)
        if (
            not n.active
            or self.migrating
            or not hasattr(transport, "open_session")
            or not force
            and now < s.deadline
        ):
            return
        opts = self.config.copy()
        if (
            not force
            and not self.rules_for(n)
            and getattr(n, "process_time", None)
            and not n.proc_error
            and not n.issue
            and n.devices
            and n.last
            and max(abs(now - n.process_time), abs(now - n.last)) <= 3.5
        ):
            util = {
                int(i): dev.samples[-1][1]
                for i, dev in n.devices.items()
                if str(i).isdigit() and getattr(dev, "samples", [])
            }
            opts["reuse_gpu"] = {
                pid: (
                    r.start,
                    [(pid, i, mem, util.get(i)) for i, mem in r.devices.items()],
                )
                for pid, r in n.processes.items()
            }
        registry = self.members(n)
        generation = n.generation
        rev = s.revision
        parent = s.cancel
        token = ("sample", s.key)
        panes = s.frame.get("panes") if not force and now < s.pane_next else None
        previous = s.last
        managed = [r.copy() for r in n.launches if r.get("running")]

        def valid():
            return (
                not parent.is_set()
                and n in self.w.nodes
                and n.generation == generation
                and n.active
                and s.revision == rev
                and self.state(n) is s
            )

        def failed(msg):
            if not valid():
                return
            self.invalidate(n, s, "采样失败")
            s.last = {}
            s.groups = {}
            s.frame = {}
            s.error = msg
            s.missing.clear()
            s.touched = time.time()
            self.refresh(n, sample=True)

        def ready(result):
            if not valid():
                return
            frame, groups = result
            if panes is None:
                s.pane_next = time.time() + 20
            s.error = "" if frame["complete"] else "进程较多，采样不完整"
            s.frame, s.groups = frame, groups
            s.sample_started = now
            from tasks.history import reconcile

            reconcile(self, n, s)
            s.last = {x["key"]: x for x in frame["rows"]} if frame["complete"] else {}
            s.touched = time.time()
            if self.enabled(n):
                path = self.db(n)

                def storage_error(msg):
                    if valid():
                        if s.error != msg:
                            operation_failed(self.w, n, "历史保存", msg)
                        s.error = msg

                def recorded(_):
                    v = self.view
                    if (
                        valid()
                        and self.w.page == 12
                        and v
                        and isValid(v)
                        and v.isVisible()
                        and v.n is n
                    ):
                        v.history_updated(path)

                if not self.submit(
                    ("ingest", s.key),
                    lambda: store.ingest(
                        path, frame["rows"], frame["stamp"], frame["complete"], opts
                    ),
                    callback=recorded,
                    failed=storage_error,
                    pool=self.writer,
                ):
                    s.error = "上次保存尚未完成，已跳过本轮写入"
            if not frame["complete"] or not frame["boot"]:
                self.invalidate(n, s, "采样不完整")
            else:
                self.apply_rules(
                    n,
                    s,
                    s.policy.evaluate(
                        groups,
                        self.rules_for(n),
                        n.launches,
                        time.time(),
                        opts["interval"],
                    ),
                )
            self.refresh(n, sample=True)

        if self.submit(
            token,
            lambda: sample(transport, managed, opts, panes, registry, previous, parent),
            ready,
            failed,
        ):
            s.deadline = now + opts["interval"]
        if registry and now >= s.disk_next and ("disk", s.key) not in self.busy:
            i = s.disk_index % len(registry)
            m = registry[i]

            def measured(result):
                if not valid():
                    return
                current = self.members(n)
                for line in current:
                    if line["path"] == result["path"]:
                        line.update(size=result["size"], measured=time.time())
                self.save("members/" + s.key, current)
                self.refresh(n, sample=True)

            def no_size(_):
                measured({"path": m["path"], "size": None})

            if self.submit(
                ("disk", s.key),
                lambda: remote(transport, "directory", path=m["path"], measure=True),
                measured,
                no_size,
            ):
                s.disk_index += 1
                s.disk_next = now + (
                    opts["disk_minutes"] * 60 if i == len(registry) - 1 else 2
                )

    def record(self, n, rid, note, result="", **kw):
        if self.migrating:
            self.buffered.append(((n, rid, note, result), kw))
            return
        self.persist(n, [(rid, note, result, kw)])

    def persist(self, n, changes, committed=None):
        """One transaction and at most one page refresh per sample."""
        if not changes:
            return
        path = self.db(n)
        options = self.config.copy()

        def finished(_):
            if committed:
                committed()
            if self.w.page in (13, 14):
                self.refresh(n)

        def failed(msg):
            st = self.states.get(n)
            if st:
                for rid, *_ in changes:
                    if rid in st.pending:
                        st.policy.cancelled.add(rid)
                        st.pending.pop(rid, None)
            operation_failed(self.w, n, "处置记录", msg)

        if not self.submit(
            ("audit", uuid.uuid4().hex),
            lambda: store.record_many(path, changes, options),
            finished,
            failed,
            pool=self.writer,
        ):
            failed("处置记录繁忙，已取消本轮自动退出")

    def invalidate(self, n, state, reason):
        events = state.policy.reset()
        state.pending = {}
        state.deferred.clear()
        if events:
            self.persist(n, [(rid, reason, "", {"status": "待核实"}) for rid in events])

    def apply_rules(self, n, s, events):
        opened, changes, actions = [], [], []
        stamp = time.time()
        for kind, payload in events:
            if kind in ("open", "update"):
                e = payload
                if kind == "open":
                    opened.append(e)
                changes.append(
                    (
                        e["id"],
                        "异常触发" if kind == "open" else "规则命中变化",
                        e["title"],
                        {"event": e},
                    )
                )
                for rule in e["rules"]:
                    s.latest[rule["id"]] = stamp
            elif kind == "close":
                rid, why = payload
                s.deferred.pop(rid, None)
                changes.append(
                    (
                        rid,
                        why,
                        "",
                        {"status": "已恢复" if why.startswith("条件") else "待核实"},
                    )
                )
            elif kind == "pending":
                s.pending = payload
                for rid, (until, title) in list(s.deferred.items()):
                    if until <= stamp:
                        s.deferred.pop(rid, None)
                        if any(x.get("event") == rid for x in s.policy.state.values()):
                            changes.append(
                                (rid, "暂缓到期", title, {"status": "待复核"})
                            )
                            notify(self.w, n, Event.POLICY, "资源规范", title, rid)
            elif kind == "request":
                actions.append(payload)
        revision = s.revision

        def published():
            if (
                not opened
                or n not in self.w.nodes
                or s.revision != revision
                or s is not self.states.get(n)
            ):
                return
            # Open only an event that can already be located in the journal.
            e = next((x for x in opened if x["status"] == "等待退出"), opened[0])
            msg = e["task"] + "  ·  " + e["member"] + "  ·  " + e["title"]
            if len(opened) > 1:
                msg += tr("  ·  本轮共 {0} 条异常").format(len(opened))
            notify(self.w, n, Event.POLICY, "资源规范", msg, e["id"])
            if self.config["ai"] and self.config["auto"]:
                authorised = next(
                    (x for x in opened if all(r["ai"] for r in x["rules"])), None
                )
                if authorised:
                    self.analyse(n, authorised)

        self.persist(n, changes, published)
        for rid, target in actions:
            self.finish(n, rid, target, True)

    def finish(self, n, rid, row, automated=False):
        s = self.state(n)
        if (
            not n.active
            or not s.frame.get("complete")
            or s.frame.get("boot") != row.get("boot")
            or time.time() - s.touched > max(self.config["interval"] * 2, 10)
            or not any(
                x["pid"] == row["pid"]
                and x["start"] == row["start"]
                and x["uid"] == row["uid"]
                for x in s.last.values()
            )
            or (
                automated and (rid in s.policy.cancelled or not row.get("auto_allowed"))
            )
        ):
            self.record(n, rid, "已取消", "目标不可验证", status="待核实")
            return
        trp = n.conn.transport
        stop = s.cancel
        boot = row["boot"]
        submitted = time.monotonic()

        def ask():
            if stop.is_set() or time.monotonic() - submitted > 3:
                raise ValueError("连接已变化")
            return remote(trp, "end", items=[row], boot=boot)

        def ok(lines):
            success = bool(lines) and all(
                "已退出" in l or "已发送退出请求" in l and "仍在运行" not in l
                for l in lines
            )
            self.record(
                n,
                rid,
                "已核验" if success else "未完成",
                " · ".join(lines),
                status="已结束" if success else "未完成",
            )
            if not success:
                operation_failed(self.w, n, "结束进程", " · ".join(lines))
            if not stop.is_set():
                self.collect(n, True)

        def failed(msg):
            self.record(n, rid, "未能验证结果", msg, status="待核实")
            operation_failed(self.w, n, "结束进程", msg)

        path = self.db(n)

        def committed(accepted):
            if not accepted:
                operation_failed(self.w, n, "结束进程", "事件状态已变化，请刷新")
                return
            if (
                stop.is_set()
                or not n.active
                or n not in self.w.nodes
                or getattr(n.conn, "transport", None) is not trp
                or not s.frame.get("complete")
                or s.frame.get("boot") != boot
                or (
                    automated
                    and (
                        rid in s.policy.cancelled
                        or not any(
                            st.get("event") == rid for st in s.policy.state.values()
                        )
                    )
                )
            ):
                self.record(n, rid, "已取消", "目标不可验证", status="待核实")
                return
            self.refresh(n)
            if not self.submit(("stop", s.key, row["pid"]), ask, ok, failed):
                failed("任务繁忙，未重复执行")

        def unavailable(msg):
            s.policy.cancelled.add(rid)
            operation_failed(self.w, n, "处置记录", msg)

        if self.migrating or not self.submit(
            ("intent", s.key, rid),
            lambda: store.claim(path, rid, automated, row["pid"]),
            committed,
            unavailable,
            pool=self.writer,
        ):
            unavailable("处置记录繁忙，已取消本轮自动退出")

    def provider(self, key):
        cfg = self.config
        profiles = cfg.get("cli", {})
        return dict(
            cfg,
            provider=key,
            binary=profiles.get(key, {}).get(
                "binary", cfg["binary"] if cfg["provider"] == key else ""
            ),
            probe=profiles.get(key, {}).get(
                "probe", cfg.get("probe", "") if cfg["provider"] == key else ""
            ),
        )

    def discover(self, only=None):
        # Resolve PATH and --version after first paint. No model call at launch.
        for key in ai.PROVIDERS:
            if only and only != key:
                continue
            if ("scan", key) in self.busy or ("check", key) in self.busy:
                continue
            status = self.cli_state[key] = {"stage": "检测中", "usable": False}
            cfg = self.provider(key)

            def local(cfg=cfg):
                try:
                    exe = ai.executable(cfg)
                except ValueError:
                    return None, None
                try:
                    result = ai.invoke(
                        dict(cfg, ai=True), "", self.scan_cancel, version=True
                    )
                except ValueError:
                    return exe, None
                return exe, " ".join(result.strip().split())[:64]

            def ready(data, k=key, c=cfg, state=status):
                if self.provider(k)["binary"] != c["binary"]:
                    self.discover(k)
                    return
                path, ver = data
                if k == self.config["provider"]:
                    self.expires = 0
                state.update(
                    path=path or "",
                    version=ver or "",
                    usable=bool(ver),
                    stage="待测试" if ver else "启动失败" if path else "未安装",
                )

            if not self.submit(
                ("scan", key), local, ready, lambda msg, s=status: s.update(stage=msg)
            ):
                status.update(stage="队列繁忙")

    def test_provider(self, key):
        if ("scan", key) in self.busy or ("check", key) in self.busy:
            return
        cfg = self.provider(key)
        cfg["ai"] = True
        state = self.cli_state.setdefault(key, {})
        state.update(stage="检测中", ok=False, error=False)
        started = time.monotonic()
        token = self.model_cancel

        def run():
            return ai.preflight(cfg, token, lambda s: state.update(stage=s))

        def valid():
            current = self.provider(key)
            if (
                token.is_set()
                or current["binary"] != cfg["binary"]
                or current["probe"] != cfg["probe"]
            ):
                self.discover(key)
                return False
            return True

        def success(data):
            if not valid():
                return
            path, version, host = data
            state.update(
                stage="AI 可用",
                ok=True,
                usable=True,
                path=path,
                version=version,
                seconds=time.monotonic() - started,
                host=host,
            )
            if self.config["provider"] == key:
                self.expires = time.monotonic() + 300
                self.ai_state = self.ai_result = f"{version} · {host} · AI 可用"

        def fail(msg):
            if valid():
                state.update(stage=msg, ok=False, error=True)
                if self.config["provider"] == key:
                    self.expires = 0
                    self.ai_state = msg

        if not self.submit(("check", key), run, success, fail, pool=self.models):
            state.update(stage="队列繁忙")

    def run_ai(self, prompt, on_ok, on_fail, owner=None, check=False):
        opt = self.provider(self.config["provider"])
        if not opt["ai"]:
            on_fail("请先在设置中开启 AI 管理")
            return
        now = time.monotonic()
        while self.calls and now - self.calls[0] > 3600:
            self.calls.popleft()
        if len(self.calls) >= opt["budget"] and not check:
            on_fail("已达到每小时分析上限")
            return
        if ("check", opt["provider"]) in self.busy:
            on_fail("正在验证 AI 连接，请稍后重试")
            return
        if "analysis" in self.busy:
            on_fail("AI 正在处理另一项请求，请稍后重试")
            return
        cancel = self.model_cancel

        def progress(txt):
            if not cancel.is_set():
                self.ai_state = txt

        def perform():
            if check or time.monotonic() > self.expires:
                _path, version, domain = ai.preflight(opt, cancel, progress)
                if cancel.is_set():
                    return
                self.expires = time.monotonic() + 300
                self.ai_result = f"{version} · {domain} · AI 可用"
            if check:
                return self.ai_result
            progress("正在分析")
            return ai.invoke(opt, prompt, cancel)

        def finish(result):
            if cancel.is_set():
                return
            self.ai_state = self.ai_result
            if owner is None or isValid(owner):
                on_ok(result)

        def fail(msg):
            if cancel.is_set():
                return
            self.expires = 0
            self.ai_result = self.ai_state = msg
            if owner is None or isValid(owner):
                on_fail(msg)

        if self.submit("analysis", perform, finish, fail, pool=self.models):
            if not check:
                self.calls.append(now)
        else:
            on_fail("分析队列繁忙")

    def analyse(self, n, event, callback=None):
        rid = event["id"]

        def finish(raw):
            try:
                result = ai.parse(raw)
            except (ValueError, TypeError) as exc:
                return fail(str(exc))
            self.record(n, rid, "AI 分析完成", analysis=result)
            notify(self.w, n, Event.ANALYSIS, "AI 分析", result, rid)
            if callback:
                callback(result)

        def fail(msg):
            self.record(n, rid, "AI 分析未完成", msg)
            operation_failed(self.w, n, "AI 分析", msg)
            if callback:
                callback(msg)

        self.run_ai(ai.prompt(event, self.config["hint"]), finish, fail)

    def shutdown(self):
        for node, s in list(self.states.items()):
            self.invalidate(node, s, "采样已停止")
        self.closed = True
        self.scan_cancel.set()
        self.timer.stop()
        self.model_cancel.set()
        for st in self.states.values():
            st.cancel.set()
        self.pool.shutdown(wait=False, cancel_futures=True)
        self.models.shutdown(wait=False, cancel_futures=True)
        # Flush the single-writer queue before releasing the database directory.
        # Long exports and model requests use separate pools and never run here.
        self.writer.shutdown(wait=True)
        self.view = None
        self.states.clear()
        self.busy.clear()
        while not self.done.empty():
            self.done.get_nowait()
