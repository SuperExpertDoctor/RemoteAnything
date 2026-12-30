"""Process attribution & deterministic policy, shared by live and replay paths.
No Qt, database handles, model or network calls in this module.
"""

import copy
import uuid
from collections import defaultdict
from math import isfinite
from operator import eq, ge, gt, le, lt
from pathlib import PurePosixPath

UNASSIGNED = "未归属"
AMBIGUOUS = "待确认"
METRICS = {
    "rss": ("运行内存", "GiB"),
    "cards": ("GPU 数量", "张"),
    "vram": ("显存", "GiB"),
    "util": ("关联 GPU 最高利用率", "%"),
    "cpu_rate": ("CPU 使用率", "%"),
    "elapsed": ("运行时长", "分钟"),
    "disk": ("目录空间", "GiB"),
}
OPS = {">": gt, ">=": ge, "<": lt, "<=": le, "=": eq}
SCOPES = {"job": "训练任务", "pid": "单个进程", "member": "成员汇总"}
ACTIONS = {
    "notify": "仅通知",
    "triage": "按审核模式处理",
    "review": "人工复核",
    "stop": "请求正常退出",
}
DEFAULTS = {
    "enabled": False,
    "interval": 5,
    "days": 30,
    "quota": 512,
    "scope": False,
    "disk_minutes": 30,
    "popup": True,
    "system_popup": True,
    "system_private": False,
    "ai_popup": False,
    "ai": False,
    "review_mode": "manual",
    "api_url": "",
    "api_slot": "",
    "model": "",
    "hint": "",
    "budget": 12,
    "timeout": 45,
    "retention": 180,
    "raw_hours": 24,
    "max_total": 2048,
}


def rule(
    name="训练任务内存上限", metric="rss", limit=32, hold=120, action="review", **more
):
    return dict(
        id=uuid.uuid4().hex,
        version=1,
        name=name,
        conditions=[[metric, ">", limit]],
        hold=hold,
        action=action,
        enabled=False,
        scope="job",
        join="all",
        cooldown=600,
        grace=60,
        include="",
        exclude="",
        ai=True,
        server="",
        **more,
    )


def examples():
    a = rule()
    b = rule("单任务 GPU 配额", "cards", 2, 90)
    c = rule("占卡空闲提醒", "util", 5, 600, "notify")
    c["conditions"] = [["util", "<", 5], ["vram", ">", 1]]
    return [a, b, c]


def checked(r):
    r = copy.deepcopy(r)
    if (
        not r.get("name", "").strip()
        or r["scope"] not in SCOPES
        or r["action"] not in ACTIONS
    ):
        raise ValueError("检查规则名称、对象与动作")
    if not 1 <= len(r["conditions"]) <= 8 or r["join"] not in ("all", "any"):
        raise ValueError("每条规则需要 1–8 个条件")
    for metric, sign, limit in r["conditions"]:
        if (
            metric not in METRICS
            or sign not in OPS
            or not isfinite(limit)
            or not 0 <= limit <= 1e12
        ):
            raise ValueError("请检查指标、运算符或阈值")
        if metric == "disk" and r["scope"] != "member":
            raise ValueError("目录空间仅用于成员汇总")
    if r["action"] == "stop" and (
        r["scope"] != "job" or any(x[0] in ("disk", "util") for x in r["conditions"])
    ):
        raise ValueError("自动退出仅适用于受管训练任务，不能依据整卡利用率或磁盘占用")
    for k, lo in (("hold", 1), ("cooldown", 1), ("grace", 15)):
        if not lo <= int(r[k]) <= 86400 * 30:
            raise ValueError("检查持续、冷却及宽限时间")
    return r


def member(cwd, registry):
    if not cwd or not cwd.startswith("/") or ".." in PurePosixPath(cwd).parts:
        return UNASSIGNED
    hits = {
        m["name"]
        for m in registry
        if cwd == m["path"] or cwd.startswith(m["path"].rstrip("/") + "/")
    }
    return next(iter(hits)) if len(hits) == 1 else AMBIGUOUS if hits else UNASSIGNED


def add_member(registry, path, name):
    if (
        not path.startswith("/")
        or path.startswith("//")
        or ".." in PurePosixPath(path).parts
        or len(path) > 2048
    ):
        raise ValueError("请选择完整的远程目录")
    path = str(PurePosixPath(path))
    name = name.strip() or PurePosixPath(path).name
    if (
        len(registry) >= 128
        or not 1 <= len(name) <= 80
        or name in (AMBIGUOUS, UNASSIGNED)
        or path == "/"
    ):
        raise ValueError("请选择子目录、有效名称，每个连接最多 128 个目录")
    for m in registry:
        old = m["path"]
        if path == old or path.startswith(old + "/") or old.startswith(path + "/"):
            raise ValueError("目录已登记或与现有成员目录重叠")
    return {"name": name, "path": path}


def identity(boot, r):
    return f"{boot}/{r['uid']}/{r['pid']}/{r['start']}"


def normalize(frame, registry, previous, interval):
    """Rate deltas from contiguous samples. Never smear the host GPU load onto a PID."""
    t = frame["stamp"]
    gpu = defaultdict(dict)
    for pid, card, amount, util in frame.get("gpu") or ():
        gpu[pid][card] = (amount, util)
    result = []
    for r in frame["rows"]:
        k = identity(frame["boot"], r)
        j = f"{frame['boot']}/{r['uid']}/{r['group']}/{r['group_start']}"
        prev = previous.get(k)
        r.update(
            key=k,
            job=j,
            member=member(r["cwd"], registry),
            stamp=t,
            boot=frame["boot"],
            cpu_rate=None,
            elapsed=max(0, (t - r["since"]) / 60),
            dt=0,
        )
        if prev:
            dt = t - prev["stamp"]
            if 0 < dt <= max(2.5 * interval, interval + 6):
                r["dt"] = dt
                r["cpu_rate"] = round(
                    max(0, r["ticks"] - prev["ticks"]) * 100 / r["hz"] / dt, 2
                )
        g = (
            gpu.get(r["pid"], {})
            if frame.get("gpu") is not None and not r.get("gpu_unknown")
            else None
        )
        r["gpu"] = (
            None if g is None else dict(sorted((str(c), v[0]) for c, v in g.items()))
        )
        r["vram"] = (
            sum(v[0] for v in g.values())
            if g is not None and all(v[0] is not None for v in g.values())
            else None
        )
        r["util"] = (
            max((v[1] for v in g.values()), default=None)
            if g and all(v[1] is not None for v in g.values())
            else None
        )
        result.append(r)
    return result


def total(rows, k):
    return sum(r[k] for r in rows) if all(r.get(k) is not None for r in rows) else None


def aggregate(rows, scope, registry=()):
    if scope == "pid":
        return [dict(x, children=[x]) for x in rows]
    groups = defaultdict(list)
    for r in rows:
        groups[r[scope]].append(r)
    result = []
    if scope == "member":
        for m in registry:
            groups[m["name"]]
    for group, seq in groups.items():
        if scope == "member":
            base = {
                "member": group,
                "key": group,
                "stamp": seq[0]["stamp"] if seq else 0,
                "name": group,
                "cwd": "",
                "pid": 0,
            }
            paths = [m for m in registry if m["name"] == group]
            if paths:
                base["disk"] = total(paths, "size")
        else:
            root = next((x for x in seq if x["pid"] == x["group"]), seq[0])
            base = dict(root, key=group)
            if len({x["member"] for x in seq}) != 1:
                base["member"] = AMBIGUOUS
        cards = defaultdict(list)
        for x in seq:
            for card, mem in (x["gpu"] or {}).items():
                cards[card].append(mem)
        g = (
            {k: sum(v) if None not in v else None for k, v in cards.items()}
            if all(x["gpu"] is not None for x in seq)
            else None
        )
        base.update(
            children=seq,
            rss=total(seq, "rss"),
            cpu_rate=total(seq, "cpu_rate"),
            gpu=g,
            vram=total(seq, "vram"),
            elapsed=max((x["elapsed"] for x in seq), default=0),
            util=max(
                (x["util"] for x in seq if x.get("util") is not None), default=None
            )
            if not any(x.get("gpu") and x.get("util") is None for x in seq)
            else None,
        )
        result.append(base)
    return result


def values(item):
    return {
        **{k: item.get(k) for k in ("cpu_rate", "elapsed", "util")},
        "cards": len(item["gpu"]) if item.get("gpu") is not None else None,
        **{
            k: item[k] / scale if item.get(k) is not None else None
            for k, scale in (("rss", 1024), ("vram", 1024), ("disk", 2**30))
        },
    }


def applies(rule, obj):
    """Check scope filters separately from threshold and missing-data tests."""
    if rule["scope"] == "member" and obj["member"] in (AMBIGUOUS, UNASSIGNED):
        return False
    if not rule.get("include") and not rule.get("exclude"):
        return True
    words = " ".join(
        str(obj.get(k) or "")
        for k in ("name", "script", "member", "origin", "launcher", "cwd")
    ).casefold()

    def contains(field):
        return any(
            x.strip().casefold() in words
            for x in rule.get(field, "").split(",")
            if x.strip()
        )

    return (not rule.get("include") or contains("include")) and not contains("exclude")


def matches(rule, obj):
    return applies(rule, obj) and thresholds(rule, obj)


def thresholds(rule, obj):
    data = values(obj)
    tests = []
    for k, op, n in rule["conditions"]:
        if data[k] is None:
            tests.append(None)
        else:
            tests.append(OPS[op](data[k], n))
    if rule["join"] == "all":
        return False if False in tests else None if None in tests else True
    return True if True in tests else None if None in tests else False


def safe_target(item, managed):
    # Only this client's current, opt-in launch. An inferred mode is never authority.
    return next(
        (
            r
            for r in managed
            if r.get("token")
            and r.get("auto_allowed")
            and item.get("managed")
            and r.get("boot")
            and item.get("member") != AMBIGUOUS
            and not item.get("foreign")
            and (item["pid"], item["start"], item["boot"], item["uid"])
            == (r["pid"], r["start"], r.get("boot"), r["uid"])
        ),
        None,
    )


def describe(rule, translate=str):
    return translate(" 且 " if rule["join"] == "all" else " 或 ").join(
        f"{translate(METRICS[k][0])} {op} {n:g} {translate(METRICS[k][1])}"
        for k, op, n in rule["conditions"]
    )


def same_launch(left, right):
    """Bind an automated request to a specific opt-in job, never just a numeric PID."""
    return bool(
        left
        and right
        and left.get("token")
        and left.get("running")
        and right.get("running")
        and left.get("auto_allowed")
        and right.get("auto_allowed")
        and all(
            left.get(k) == right.get(k)
            for k in ("pid", "start", "uid", "boot", "token", "allowed_rules")
        )
    )


class Evaluator:
    def __init__(self):
        self.state = {}
        self.coverage = {}
        self.muted = {}
        self.cancelled = set()

    def reset(self):
        closed = {x["event"] for x in self.state.values() if x.get("event")}
        self.state.clear()
        self.coverage.clear()
        self.cancelled.clear()
        return closed

    def evaluate(self, groups, rules, managed, now, period, permits=None):
        """Only fresh, continuous and complete samples can advance a grace period."""
        seen, uncertain = set(), set()
        hits = defaultdict(list)
        pending, closed = {}, {}
        actions = []
        self.coverage.clear()
        for rule in rules:
            if not rule.get("enabled"):
                continue
            eligible = measured = 0
            for item in groups[rule["scope"]]:
                if not applies(rule, item):
                    continue
                eligible += 1
                k = (rule["id"], rule["version"], item["key"])
                matches_now = thresholds(rule, item)
                measured += matches_now is not None
                if matches_now is not True:
                    if matches_now is None:
                        uncertain.add(k)
                    continue
                old = self.state.get(k)
                if not old or not 0 < now - old["last"] <= max(
                    2.5 * period, period + 6
                ):
                    if old and old.get("event"):
                        closed[old["event"]] = "采样间断"
                    old = {"since": now}
                old["last"] = now
                self.state[k] = old
                seen.add(k)
                # Bound evidence to 32 points for the first 256 over-limit subjects.
                if not old.get("event") and ("trend" in old or len(seen) <= 256):
                    data = values(item)
                    metric = next(
                        k
                        for k, op, n in rule["conditions"]
                        if data[k] is not None and OPS[op](data[k], n)
                    )
                    if old.get("metric") != metric:
                        old.update(metric=metric, trend=[])
                    trend = old["trend"]
                    point = [int(now), data[metric]]
                    if not trend or now - trend[-1][0] >= max(
                        period * 0.75, rule["hold"] / 30
                    ):
                        trend.append(point)
                        del trend[:-32]
                elapsed = now - old["since"]
                if (
                    elapsed < rule["hold"]
                    or self.muted.get(k, 0) > now
                    and not old.get("event")
                ):
                    continue
                key = (rule["scope"], item["key"])
                hits[key].append((rule, item, old, k))
            self.coverage[rule["id"]] = (measured, eligible)
        for k in set(self.state) - seen:
            v = self.state.pop(k)
            if v.get("event"):
                closed[v["event"]] = (
                    "证据不足" if k in uncertain else "条件已解除或目标已变化"
                )
        manual = {
            item["job"]
            for group in hits.values()
            for r, item, _, _ in group
            if r["scope"] == "pid" and "job" in item
        }
        for (_scope, key), hit in hits.items():
            prior = next((v[2].get("event") for v in hit if v[2].get("event")), None)
            rid = prior or uuid.uuid4().hex
            ids = tuple(sorted({x[0]["id"] for x in hit}))
            changed = any(x[2].get("ids") != ids for x in hit)
            for rule, item, st, k in hit:
                if not st.get("event"):
                    st.update(event=rid)
                    self.muted[k] = now + rule["cooldown"]
                if changed:
                    st.update(ids=ids, due=now + rule["grace"])
            rule, item, _first, k = hit[0]
            named = list({v[0]["id"]: v[0] for v in hit}.values())
            target = (
                safe_target(item, managed)
                if key not in manual
                and all(r["action"] == "stop" and r["scope"] == "job" for r in named)
                else None
            )
            if (
                target
                and "allowed_rules" in target
                and not all(
                    (r["id"], r["version"]) in target["allowed_rules"] for r in named
                )
            ):
                target = None
            if (
                key in manual
                and all(r["action"] == "stop" for r in named)
                and rid not in self.cancelled
            ):
                self.cancelled.add(rid)
                changed = True
            if target and (
                rid in self.cancelled or any(r.get("sent") for _, _, r, _ in hit)
            ):
                target = None
            candidate = bool(target)
            if target:
                deadline = max(v[2]["due"] for v in hit)
                # The live engine passes explicit, journaled permits. Simulation may
                # still project what the rule alone would have requested.
                if permits is not None:
                    permit = permits.get(rid)
                    if not permit or changed or not same_launch(target, permit[1]):
                        target = None
                    else:
                        deadline = permit[0]
            if target:
                if now >= deadline:
                    actions.append((rid, target))
                    for _, _, st, _ in hit:
                        st["sent"] = True
                else:
                    pending[rid] = (
                        deadline,
                        permit[1] if permits is not None else target,
                    )
            if changed:
                facts = values(item)
                for r, entry, state, _ in hit:
                    if not state.get("evidence"):
                        state["evidence"] = {
                            "data": values(entry),
                            "since": state["since"],
                            "stamp": now,
                            "trend": state.pop("trend", []),
                            "metric": state.get("metric", r["conditions"][0][0]),
                            "pid": entry["pid"],
                        }
                yield (
                    ("update" if prior else "open"),
                    {
                        "id": rid,
                        "stamp": now,
                        "subject": key,
                        "pid": item["pid"],
                        "member": item["member"],
                        "task": item.get("script") or item.get("name", ""),
                        "rules": named,
                        "title": " · ".join(v["name"] for v in named)[:180],
                        "data": facts,
                        "since": min(v[2]["since"] for v in hit),
                        "proof": {r["id"]: state["evidence"] for r, _, state, _ in hit},
                        "scope": rule["scope"],
                        "uid": item.get("uid"),
                        "start": item.get("start"),
                        "boot": item.get("boot"),
                        "name": item.get("name"),
                        "origin": item.get("origin"),
                        "status": "等待退出" if target else "待复核",
                        "can_exit": candidate,
                    },
                )
        active = {v["event"] for v in self.state.values() if v.get("event")}
        for rid in closed.keys() - active:
            yield "close", (rid, closed[rid])
        self.cancelled.intersection_update(active)
        self.muted = {k: v for k, v in self.muted.items() if v > now}
        if len(self.muted) > 32768:
            self.muted = dict(sorted(self.muted.items(), key=lambda x: x[1])[-32768:])
        yield "pending", pending
        yield from (("request", entry) for entry in actions)
