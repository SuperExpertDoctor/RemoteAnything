"""Bounded, per-login histories. A reused PID starts a different series."""

from collections import OrderedDict, deque


class ProcessHistory:
    def __init__(self):
        self.lines = OrderedDict()
        self.selected = 0
        self.seconds = 60
        self.ended = set()
        self.hidden = set()
        self.time = 0

    def prune(self, rules):
        allowed = {tuple(rule) for rule in rules}
        self.ended.intersection_update(allowed)
        for k in list(self.lines):
            if k[0] not in allowed:
                self.lines.pop(k)
        self.hidden.intersection_update(self.lines)
        self.selected = max(0, min(self.selected, len(rules) - 1))

    def sample(self, host, rules, rows, now, issue):
        if not rules or not host.complete:
            return
        self.time = now
        gpu = {}
        for idx, pid, name, amount, rss, start in rows:
            gpu.setdefault((pid, start), []).append(amount)
        active = set()
        # Keep at most 64 series and 120,000 samples per server even on a broad match.
        for (i, pid, start), info in host.tracked.items():
            if i >= len(rules) or info["miss"]:
                continue
            key = (tuple(rules[i]), pid, start)
            active.add(key)
            if key not in self.lines and len(self.lines) >= 64:
                continue
            values = gpu.get((pid, start), [])
            mem = None if issue or None in values else sum(values)
            points = self.lines.setdefault(key, deque(maxlen=3601))
            if not points or points[-1][0] < now:
                points.append((now, mem, info["rss"]))
            self.lines.move_to_end(key)
        count = sum(len(points) for points in self.lines.values())
        limit = 120000 // max(1, len(self.lines))
        for key, points in list(self.lines.items()):
            while points and (
                now - points[0][0] > 3600 or (len(points) > limit and count > 120000)
            ):
                points.popleft()
                count -= 1
            if key not in active and (not points or len(self.lines) >= 64):
                del self.lines[key]
        self.hidden.intersection_update(self.lines)
