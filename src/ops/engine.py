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

from i18n import language, tr
from notifications import Event, notify, operation_failed
from tasks.operations import remote

from . import ai, store
from .triage import ReviewQueue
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
        saved = self.load("config", {})
        self.config = {k: saved.get(k, v) for k, v in d.DEFAULTS.items()}
        if self.config["review_mode"] not in tuple(ai.MODES):
            self.config["review_mode"] = "manual"
        try:
            self.config["hint"] = ai.text_input(self.config["hint"], 360)
        except ValueError:
            self.config["hint"] = ""
        # Older installations used one switch for both display channels.
        if "system_popup" not in saved:
            self.config["system_popup"] = self.config["popup"]
        self.config["folder"] = saved.get("folder")
        if not self.config["api_slot"]:
            self.config["ai"] = False
        if "api_url" not in saved:
            self.config["ai_popup"] = False
        self.session_key = ""
        self.verified = bool(self.config["api_slot"] and self.config["model"])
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
        self.triage = ReviewQueue(self)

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
                self.triage.revoke_state(st)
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
        if "review_mode" in changes and changes["review_mode"] not in tuple(ai.MODES):
            raise ValueError("请检查审核模式")
        if "hint" in changes:
            changes["hint"] = ai.text_input(changes["hint"], 360)
        if changes.get("ai") and not self.verified:
            raise ValueError("请先测试 API 连接")
        if "api_key" in changes:
            raise ValueError("密钥只能保存在系统凭据库")
        changes = {k: v for k, v in changes.items() if self.config.get(k) != v}
        if not changes:
            return
        for n in list(self.states):
            if set(changes) & {"enabled", "scope", "interval", "folder"}:
                self.reset(n, "采样设置已变更")
        if set(changes) & {
            "ai",
            "model",
            "api_url",
            "api_slot",
            "timeout",
            "hint",
            "review_mode",
            "budget",
        }:
            self.triage.cancel("审核配置已变化")
            self.model_cancel.set()
            self.model_cancel = threading.Event()
            if (
                set(changes) & {"api_url", "api_slot", "model"}
                or changes.get("ai") is False
            ):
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
        self.triage.pump()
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
                self.evaluate(n, s, groups, time.time(), opts["interval"])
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
        self.triage.revoke_state(state)
        events = state.policy.reset()
        state.pending = {}
        state.deferred.clear()
        if events:
            self.persist(n, [(rid, reason, "", {"status": "待核实"}) for rid in events])

    def evaluate(self, n, s, groups, now, period):
        s.groups = groups
        self.apply_rules(
            n,
            s,
            s.policy.evaluate(
                groups, self.rules_for(n), n.launches, now, period, s.pending
            ),
        )

    def apply_rules(self, n, s, events):
        opened, changes, actions, changed = [], [], [], []
        previous = s.pending
        token = self.model_cancel
        stamp = time.time()
        for kind, payload in events:
            if kind in ("open", "update"):
                e = payload
                self.triage.revoke(e["id"])
                changed.append(e)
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
                self.triage.revoke(rid)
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
        for rid in (
            previous.keys()
            - s.pending.keys()
            - {r for r, _ in actions}
            - {change[0] for change in changes}
        ):
            self.triage.withdraw(n, self.db(n), rid, "目标不可验证")
        revision = s.revision

        def published():
            if (
                n not in self.w.nodes
                or s.revision != revision
                or s is not self.states.get(n)
            ):
                return
            active = {v.get("event") for v in s.policy.state.values()}
            if not token.is_set():
                self.triage.add(n, s, [x for x in changed if x["id"] in active])
            recent = [x for x in opened if x["id"] in active]
            if not recent:
                return
            # Open only an event that can already be located in the journal.
            e = next((x for x in recent if x.get("can_exit")), recent[0])
            rule = e["rules"][0]
            proof = e.get("proof", {}).get(rule["id"], e)
            metric = proof.get("metric", rule["conditions"][0][0])
            value = proof["data"].get(metric)
            fields = [e["task"], tr(e["member"])]
            if value is not None:
                key, unit = d.METRICS[metric]
                fields.append(f"{tr(key)} {value:,.2f} {tr(unit)}")
                fields.append(d.describe(rule, tr))
                seconds = max(0, int(proof["stamp"] - proof["since"]))
                fields.append(tr("已持续") + f" {seconds} s")
            msg = "  ·  ".join(fields)
            if len(recent) > 1:
                msg += tr("  ·  本轮共 {0} 条异常").format(len(recent))
            notify(self.w, n, Event.POLICY, tr(e["title"]), msg, e["id"])

        self.persist(n, changes, published)
        for rid, target in actions:
            if (
                rid in previous
                and d.same_launch(previous[rid][1], target)
                and self.config["review_mode"] == "autonomous"
                and self.config["ai"]
                and self.verified
            ):
                self.finish(n, rid, target.copy(), True)
            else:
                self.triage.withdraw(n, self.db(n), rid, "目标不可验证")

    def finish(self, n, rid, row, automated=False):
        s = self.states.get(n) or self.state(n)
        gate = self.model_cancel if automated else None

        def authorized():
            return not automated or (
                not gate.is_set()
                and self.config["review_mode"] == "autonomous"
                and self.config["ai"]
                and self.verified
                and rid not in s.policy.cancelled
                and any(d.same_launch(row, launch) for launch in n.launches)
            )

        if (
            not authorized()
            or not n.active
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
            if (
                stop.is_set()
                or (gate and gate.is_set())
                or time.monotonic() - submitted > 3
            ):
                raise ValueError("连接已变化")
            return remote(trp, "end", items=[row], boot=boot)

        def ok(lines):
            success = bool(lines) and all(
                "已退出" in line or "已发送退出请求" in line and "仍在运行" not in line
                for line in lines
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
                or not authorized()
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

    def cancel_ai(self):
        self.triage.cancel("审核配置已变化")
        self.model_cancel.set()
        self.model_cancel = threading.Event()
        self.ai_result = self.ai_state = ""
        self.expires = 0

    def forget_api(self):
        self.cancel_ai()
        self.session_key = ""
        self.verified = False
        slot, url = self.config["api_slot"], self.config["api_url"]
        self.configure(ai=False, api_slot="")
        if slot:
            self.submit(
                ("forget-api", slot),
                lambda: self.w.vault.api_key(slot, url, "remove"),
                failed=lambda _: self.w.log("AI", tr("请检查系统凭据库")),
            )

    def key_for(self, opt, supplied=""):
        if supplied:
            return supplied
        if self.config["api_url"] == opt["api_url"]:
            if self.session_key:
                return self.session_key
            if opt["api_slot"]:
                try:
                    return self.w.vault.api_key(opt["api_slot"], opt["api_url"], "read")
                except Exception:
                    raise ValueError("请检查系统凭据库") from None
        raise ValueError("请填写 API Key")

    def test_api(self, url, model, key, remember, on_ok, on_fail):
        if "analysis" in self.busy:
            return on_fail("AI 正在处理另一项请求，请稍后重试")
        try:
            url = ai.endpoint(url)
        except ValueError as err:
            return on_fail(str(err))
        opt = dict(self.config, api_url=url, model=model.strip())
        self.cancel_ai()
        token = self.model_cancel
        old_slot = self.config["api_slot"]
        old_url = self.config["api_url"]

        def progress(msg):
            if not token.is_set():
                self.ai_state = msg

        def perform():
            opt["api_key"] = self.key_for(opt, key.strip())
            model_name, models = ai.preflight(opt, token, progress)
            ai.guard(token)
            slot = ""
            if remember:
                slot = uuid.uuid4().hex
                try:
                    self.w.vault.api_key(slot, url, "save", opt["api_key"])
                except Exception:
                    slot = ""
            if token.is_set() and slot:
                self.w.vault.api_key(slot, url, "remove")
                ai.guard(token)
            return model_name, models, slot

        def finish(data):
            name, models, slot = data
            if token.is_set():
                if slot:
                    self.submit(
                        ("stale-api", slot),
                        lambda: self.w.vault.api_key(slot, url, "remove"),
                    )
                return
            self.session_key = "" if slot else opt["api_key"]
            self.verified = True
            self.configure(api_url=url, model=name, api_slot=slot)
            self.expires = time.monotonic() + 300
            self.ai_result = self.ai_state = (
                "连接测试通过" if slot else "测试通过，密钥仅本次会话有效"
            )
            if old_slot:
                self.submit(
                    ("forget-api", old_slot),
                    lambda: self.w.vault.api_key(old_slot, old_url, "remove"),
                    failed=lambda _: self.w.log("AI", tr("请检查系统凭据库")),
                )
            on_ok(name, models, self.ai_result)

        def failed(msg):
            if not token.is_set():
                self.verified = False
                self.configure(ai=False)
                self.ai_state = msg
                on_fail(msg)

        if not self.submit("analysis", perform, finish, failed, pool=self.models):
            on_fail("分析队列繁忙")

    def available_calls(self):
        now = time.monotonic()
        while self.calls and now - self.calls[0] >= 3600:
            self.calls.popleft()
        return max(0, self.config["budget"] - len(self.calls))

    def run_ai(self, prompt, on_ok, on_fail, owner=None, *, token=None):
        opt = self.config.copy()
        if not opt["ai"] or not self.verified:
            on_fail("请先在设置中开启 AI 管理")
            return
        now = time.monotonic()
        if not self.available_calls():
            return on_fail("已达到每小时分析上限")
        if "analysis" in self.busy:
            return on_fail("AI 正在处理另一项请求，请稍后重试")
        cancel = token if token is not None else self.model_cancel

        def progress(txt):
            if not cancel.is_set():
                self.ai_state = txt

        def perform():
            ai.guard(cancel)
            opt["api_key"] = self.key_for(opt)
            ai.guard(cancel)
            if time.monotonic() > self.expires:
                ai.preflight(opt, cancel, progress)
                ai.guard(cancel)
                self.expires = time.monotonic() + 300
            progress("正在分析")
            return ai.invoke(opt, prompt, cancel)

        def finish(result):
            if cancel.is_set():
                return
            self.ai_state = self.ai_result = "AI 可用"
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
            self.calls.append(now)
        else:
            on_fail("分析队列繁忙")

    def review_notice(self, n, rid, message, critical=False):
        notify(
            self.w,
            n,
            Event.POLICY if critical else Event.ANALYSIS,
            "AI 分析",
            message,
            rid,
        )

    def review_failed(self, n, msg):
        operation_failed(self.w, n, "AI 分析", msg)

    def permits_analysis(self, event):
        permissions = {
            (r["id"], r["version"]) for r in self.rules if r.get("ai") is True
        }
        return bool(event.get("rules")) and all(
            r.get("ai") is True and (r["id"], r["version"]) in permissions
            for r in event["rules"]
        )

    def analyse(self, n, event, callback=None):
        rid = event["id"]

        def finish(raw):
            try:
                decision = ai.decision(raw)
                result = decision.report("manual", "review")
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

        if not self.permits_analysis(event):
            return fail("规则未授权")
        if rid in self.triage.items or (
            n in self.states and rid in self.states[n].pending
        ):
            if callback:
                callback(tr("此事件正在审核或等待退出"))
            return
        try:
            question = ai.prompt(event, self.config["hint"], language=language())
        except (ValueError, TypeError, KeyError, OverflowError):
            return fail("规则证据不完整")
        self.run_ai(question, finish, fail)

    def shutdown(self):
        for node, s in list(self.states.items()):
            self.invalidate(node, s, "采样已停止")
        self.closed = True
        self.session_key = ""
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
