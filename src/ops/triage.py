"""Serial, bounded model reviews. Only the local evaluator can ask a job to exit."""

import copy
import threading
import time
import weakref
from dataclasses import dataclass, field

from i18n import language, tr
from . import ai, domain, store


@dataclass(eq=False)
class Review:
    n: object
    state: object
    event: dict
    mode: str
    path: object
    permit: dict | None
    started: bool = False
    cancel: threading.Event = field(default_factory=threading.Event)
    queued: float = field(default_factory=time.monotonic)


def target(n, state, event):
    if not event.get("can_exit") or event["scope"] != "job":
        return None
    rules = event["rules"]
    job = next((j for j in state.groups["job"] if j["key"] == event["subject"]), None)
    authorized = domain.safe_target(job, n.launches) if job else None
    if (
        not authorized
        or not authorized.get("running")
        or not all(
            r["action"] == "stop"
            and (r["id"], r["version"]) in authorized.get("allowed_rules", ())
            for r in rules
        )
    ):
        return None
    if any(job.get(k) != event.get(k) for k in ("pid", "start", "uid", "boot")):
        return None
    for r in rules:
        proof = event.get("proof", {}).get(r["id"], {})
        if (
            len(proof.get("trend", ())) < 2
            or proof.get("stamp", 0) - proof.get("since", 0) < r["hold"]
            or any(proof.get("data", {}).get(k) is None for k, _, _ in r["conditions"])
        ):
            return None
    return {
        k: copy.deepcopy(authorized[k])
        for k in (
            "token",
            "auto_allowed",
            "running",
            "pid",
            "start",
            "boot",
            "uid",
            "allowed_rules",
        )
    }


class ReviewQueue:
    MAX = 32

    def __init__(self, engine):
        self.engine = weakref.proxy(engine)
        self.items = {}

    def current(self, job):
        e, n, st = self.engine, job.n, job.state
        rid = job.event["id"]
        return (
            not job.cancel.is_set()
            and self.items.get(rid) is job
            and not e.closed
            and not e.migrating
            and e.config["ai"]
            and e.verified
            and e.config["review_mode"] == job.mode
            and st is e.states.get(n)
            and not st.cancel.is_set()
            and e.permits_analysis(job.event)
            and n in e.w.nodes
            and n.active
            and n.generation == st.generation
            and rid not in st.policy.cancelled
            and st.frame.get("complete")
            and 0 <= time.time() - st.touched <= max(e.config["interval"] * 2, 10)
            and any(v.get("event") == rid for v in st.policy.state.values())
            and time.monotonic() - job.queued <= max(180, 3 * e.config["timeout"])
        )

    def revoke(self, rid):
        old = self.items.pop(rid, None)
        if old:
            old.cancel.set()

    def revoke_state(self, st):
        for rid, job in list(self.items.items()):
            if job.state is st:
                self.revoke(rid)

    def cancel(self, reason):
        cancelled = {}
        for rid, job in list(self.items.items()):
            self.revoke(rid)
            cancelled.setdefault(job.n, []).append((rid, "取消分析", reason, {}))
        for n, events in cancelled.items():
            self.engine.persist(n, events)
        for n, st in list(self.engine.states.items()):
            for rid in list(st.pending):
                st.policy.cancelled.add(rid)
                st.pending.pop(rid, None)
                self.withdraw(n, self.engine.db(n), rid, reason)

    def withdraw(self, n, path, rid, reason):
        e = self.engine
        if not e.submit(
            ("withdraw", rid),
            lambda: store.withdraw(path, rid, reason),
            lambda _: e.refresh(n),
            lambda msg: e.review_failed(n, msg),
            pool=e.writer,
        ):
            e.review_failed(n, "任务繁忙，请稍后重试")

    def add(self, n, state, events):
        e = self.engine
        mode = e.config["review_mode"]
        if (
            mode not in ("assisted", "autonomous")
            or not e.config["ai"]
            or not e.verified
        ):
            return
        overflow = []
        remaining = e.available_calls() - sum(
            not job.started for job in self.items.values()
        )
        for event in events:
            if not e.permits_analysis(event):
                continue
            rid = event["id"]
            if len(self.items) >= self.MAX or remaining <= 0:
                reason = "分析队列繁忙" if remaining > 0 else "已达到每小时分析上限"
                overflow.append((rid, "转人工复核", reason, {}))
                continue
            self.revoke(rid)
            remaining -= 1
            consent = target(n, state, event) if mode == "autonomous" else None
            self.items[rid] = Review(n, state, event, mode, e.db(n), consent)
        if overflow:
            e.persist(n, overflow)
            e.review_failed(
                n,
                tr(overflow[0][2])
                + " · "
                + tr("{0} 条已转人工复核").format(len(overflow)),
            )
        self.pump()

    def pump(self):
        e = self.engine
        if e.closed or "analysis" in e.busy or not self.items:
            return
        for rid, job in list(self.items.items()):
            if job.started:
                continue
            if not self.current(job):
                self.revoke(rid)
                if not e.closed and e.states.get(job.n) is job.state:
                    e.record(job.n, rid, "取消分析", "目标不可验证")
                continue
            job.started = True
            try:
                query = ai.prompt(
                    job.event, e.config["hint"], job.mode, bool(job.permit), language()
                )
            except (KeyError, ValueError, OverflowError, TypeError):
                self.fail(job, "规则证据不完整")
                continue
            e.run_ai(
                query,
                lambda raw, review=job: self.complete(review, raw),
                lambda msg, review=job: self.fail(review, msg),
                token=job.cancel,
            )
            if "analysis" in e.busy:
                return

    def fail(self, job, msg):
        rid = job.event["id"]
        if self.current(job):
            self.engine.record(job.n, rid, "AI 分析未完成", msg)
            self.engine.review_failed(job.n, msg)
        if self.items.get(rid) is job:
            self.revoke(rid)

    def complete(self, job, raw):
        e = self.engine
        n, st, event = job.n, job.state, job.event
        rid = event["id"]
        if not self.current(job):
            return self.fail(job, "事件状态已变化，请刷新")
        try:
            result = ai.decision(raw)
        except (ValueError, TypeError):
            return self.fail(job, "模型返回的格式无效，请重试")
        eligible = (
            domain.same_launch(job.permit, target(n, st, event))
            if job.permit
            else False
        )
        route = ai.route(job.mode, result, event, eligible)
        status = {
            "observe": "已复核",
            "notify": "已复核",
            "review": "待复核",
            "request_exit": "等待退出",
        }[route]
        report = result.report(job.mode, route)

        def saved(ok):
            if ok and route == "request_exit":
                if not self.current(job) or not domain.same_launch(
                    job.permit, target(n, st, event)
                ):
                    self.withdraw(n, job.path, rid, "目标不可验证")
                else:
                    grace = max(int(r["grace"]) for r in event["rules"])
                    st.pending[rid] = (time.time() + grace, job.permit)
            if ok and self.current(job):
                if route != "observe":
                    e.review_notice(
                        n,
                        rid,
                        tr(ai.ROUTES[route])
                        + " · "
                        + result.explanation.splitlines()[0].partition("  ")[2],
                        route == "request_exit",
                    )
                e.refresh(n)
            if self.items.get(rid) is job:
                self.revoke(rid)

        if not e.submit(
            ("verdict", rid),
            lambda: store.accept_analysis(
                job.path,
                event,
                report,
                ai.MODES[job.mode],
                ai.ROUTES[route],
                status,
                job.cancel,
            ),
            saved,
            lambda msg: self.fail(job, msg),
            pool=e.writer,
        ):
            self.fail(job, "分析队列繁忙")
