"""Pure operations for scalar samples. Never substitute display values for observations."""

import math
import statistics
from bisect import bisect_left
from collections import deque


def smooth(points, kind, amount):
    if len(points) < 2 or kind in ("none", "pchip") or amount <= 0:
        return points
    out = []
    avg = points[0][1]
    window = deque(maxlen=max(1, round(1 / (1 - min(0.99, amount)))))
    for x, y in points:
        if kind == "ma":
            window.append(y)
            avg = statistics.fmean(window)
        else:
            avg = avg * amount + y * (1 - amount)
        out.append((x, avg))
    return out


def downsample(points, limit, method="minmax"):
    """Preserve endpoints and local extrema, or use largest triangle three buckets."""
    if len(points) <= limit or limit < 4:
        return points
    ends = [points[0]]
    width = (len(points) - 2) / (
        (limit - 2) if method == "lttb" else ((limit - 2) // 2)
    )

    def bucket(i):
        return points[1 + int(i * width) : 1 + int((i + 1) * width)]

    if method == "lttb":
        for i in range(limit - 2):
            following = bucket(i + 1) or points[-1:]
            mx, my = map(statistics.fmean, zip(*following))
            ax, ay = ends[-1]
            ends.append(
                max(
                    bucket(i),
                    key=lambda p: abs(
                        (p[0] - ax) * (my - ay) - (mx - ax) * (p[1] - ay)
                    ),
                )
            )
    else:
        for i in range((limit - 2) // 2):
            group = bucket(i)
            ends.extend(
                sorted({min(group, key=lambda p: p[1]), max(group, key=lambda p: p[1])})
            )
    return ends + [points[-1]]


def finite_segments(samples, elapsed=False, multiplier=1.0):
    if not samples:
        return
    origin = samples[0][1]
    chunk = []
    previous = None
    for step, t, value in samples:
        x = t - origin if elapsed else step
        y = value * multiplier
        if not math.isfinite(y) or (previous is not None and x <= previous):
            if chunk:
                yield chunk
            chunk = []
        if math.isfinite(y):
            chunk.append((x, y))
        previous = x
    if chunk:
        yield chunk


def nearest(samples, x, elapsed=False):
    if not samples:
        return None
    if elapsed:
        return min(samples, key=lambda p: abs(p[1] - samples[0][1] - x))
    i = bisect_left(samples, x, key=lambda p: p[0])
    return min(samples[max(0, i - 1) : i + 1], key=lambda p: abs(p[0] - x))


def stats(samples, maximize=False, threshold=None):
    valid = [p for p in samples if math.isfinite(p[2])]
    if not valid:
        return None
    best = (max if maximize else min)(valid, key=lambda p: p[2])
    last = [p[2] for p in valid[-100:]]
    hit = next(
        (
            p
            for p in valid
            if threshold is not None
            and (p[2] >= threshold if maximize else p[2] <= threshold)
        ),
        None,
    )
    return dict(
        latest=valid[-1][2],
        best=best[2],
        step=best[0],
        mean=statistics.fmean(last),
        std=statistics.pstdev(last),
        count=len(valid),
        hit=hit[0] if hit else None,
        seconds=hit[1] - valid[0][1] if hit else None,
    )


def append_points(current, delta, resets, purges, budget=90000, per_line=20000):
    """Copy-on-write snapshots. A rerun replaces the affected suffix, never the source."""
    out = {k: v for k, v in current.items() if k[0] not in resets}
    for key, values in list(out.items()):
        run, tag = key
        cuts = purges.get(run, {})
        positions = [cuts[t] for t in ("*", tag) if t in cuts]
        if positions:
            out[key] = values[: bisect_left(values, min(positions), key=lambda p: p[0])]
    for run, tags in delta.items():
        for tag, batch in tags.items():
            key = (run, tag)
            if not batch:
                continue
            points = out.get(key, [])
            if (
                points
                and batch[0][0] > points[-1][0]
                and all(a[0] < b[0] for a, b in zip(batch, batch[1:]))
            ):
                out[key] = (points + list(batch))[-per_line:]
            else:
                indexed = {p[0]: p for p in points}
                indexed.update((p[0], p) for p in batch)
                out[key] = [indexed[i] for i in sorted(indexed)[-per_line:]]
    out = {k: v for k, v in out.items() if v}
    if len(out) > 512:
        out = dict(sorted(out.items(), key=lambda i: i[1][-1][1], reverse=True)[:512])
    if sum(map(len, out.values())) > budget:
        n = max(1, budget // len(out))
        out = {k: v[-n:] for k, v in out.items()}
    return out


class Detector:
    """Edge-triggered, rearmed only after a healthy sample. No alerts on historical replay."""

    def __init__(self):
        self.reset()

    def reset(self):
        self.last_update = None
        self.active = {}
        self.last = {}
        self.count = {}
        self.record = None
        self.previous = None
        self.holding = False

    def pause(self):
        self.last_update = None
        self.holding = True

    def assess(self, points, now, rule, initial=False):
        actions = {}
        if self.last_update is None or points:
            self.last_update = now

        def edge(kind, yes, value, repeat=1):
            self.count[kind] = self.count.get(kind, 0) + 1 if yes else 0
            if not yes:
                self.active[kind] = False
            elif self.count[kind] >= repeat and not self.active.get(kind):
                self.active[kind] = True
                if not initial and now - self.last.get(kind, -1e10) >= rule.get(
                    "cool", 300
                ):
                    self.last[kind] = now
                    actions[kind] = value

        for step, ts, v in points:
            finite = math.isfinite(v)
            msg = f"Step {step:,}   ·   {v:.6g}"
            if rule.get("invalid", True):
                edge("invalid", not finite, msg)
            if not finite:
                continue
            high = rule.get("high", True)
            if rule.get("target"):
                threshold = rule["value"]
                edge(
                    "target",
                    v >= threshold if high else v <= threshold,
                    msg,
                    rule.get("repeat", 1),
                )
            if rule.get("rise") and self.previous is not None:
                edge(
                    "rise",
                    v - self.previous > abs(self.previous) * rule["percent"] / 100,
                    msg,
                    rule.get("repeat", 1),
                )
            if self.record is None or (v > self.record if high else v < self.record):
                if self.record is not None and rule.get("best"):
                    edge("best", True, msg)
                    edge("best", False, msg)
                self.record = v
            self.previous = v
        if rule.get("stall"):
            edge(
                "stall",
                now - self.last_update >= rule["minutes"] * 60,
                f"{rule['minutes']} min",
            )
        self.holding = False
        return actions
