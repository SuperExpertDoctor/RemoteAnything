"""Analysis independent of the widget lifecycle, the event reader and storage.

One selected source is a group. Users can also form a group from an explicit
subset of runs. Never pool steps across seeds to compute an uncertainty band.
"""

from __future__ import annotations

import csv
from itertools import chain
from bisect import bisect_right
from dataclasses import dataclass, field
from statistics import fmean, stdev
from math import isfinite
from pathlib import Path


@dataclass
class Group:
    key: str
    name: str
    points: dict = field(default_factory=dict)  # (run, tag) -> [(step, wall, value)]
    params: dict = field(default_factory=dict)  # run -> effective parameters
    resources: dict = field(default_factory=dict)
    origin: str = ""
    status: str = ""
    metadata: dict = field(default_factory=dict)

    @property
    def runs(self):
        return sorted({k[0] for k in self.points} | self.params.keys())

    @property
    def tags(self):
        return sorted({k[1] for k in self.points})

    def subset(self, name, key, runs):
        return Group(
            key,
            name,
            {k: v for k, v in self.points.items() if k[0] in runs},
            {k: v for k, v in self.params.items() if k in runs},
            self.resources,
            self.origin,
            self.status,
            self.metadata,
        )


def finite(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool) and isfinite(v)


def aggregate(values):
    valid = [x for x in values if finite(x)]
    return (
        fmean(valid) if valid else None,
        stdev(valid) if len(valid) > 1 else None,
        len(valid),
    )


def measure(series, step=None, tail=1, *, within=True):
    """As-of join within the measured interval, without extrapolating an unfinished run."""
    if not series or (step is not None and within and series[-1][0] < step):
        return None
    n = len(series) if step is None else bisect_right(series, step, key=lambda x: x[0])
    if not n:
        return None
    # A smoothed value uses the most recent N observations, never future points.
    values = [p[2] for p in series[max(0, n - tail) : n]]
    return fmean(values) if values and all(map(finite, values)) else None


def shared_step(groups, tag):
    series = [
        row for g in groups for (_, t), row in g.points.items() if t == tag and row
    ]
    if not series:
        return None
    last = min(row[-1][0] for row in series)
    return last if all(row[0][0] <= last for row in series) else None


def trajectory(group, tag, tail=1, width=245, end=None):
    """Preserve sampled endpoints. A missing observation never becomes a zero."""
    series = [v for (_, t), v in group.points.items() if t == tag and v]
    if not series:
        return []
    # Avoid allocating a set proportional to the cumulative number of points.
    xs = set()
    for row in series:
        stop = len(row) if end is None else bisect_right(row, end, key=lambda x: x[0])
        if stop:
            xs.update(row[i][0] for i in range(0, stop, max(1, stop // width)))
            xs.add(row[stop - 1][0])
    if end is not None:
        xs.add(end)
    xs = sorted(xs)
    if len(xs) > width:
        xs = [xs[round(i * (len(xs) - 1) / (width - 1))] for i in range(width)]
    return [(x, *aggregate(measure(s, x, tail) for s in series)) for x in xs]


def default_metric(tags):
    for pattern in (
        "eval/success_rate",
        "val/accuracy",
        "success_rate",
        "accuracy",
        "reward",
        "loss",
    ):
        if any(t.lower().endswith(pattern) for t in tags):
            return next(t for t in tags if t.lower().endswith(pattern))
    return next(iter(tags), "")


def summarize(
    groups, tag, step, tail=1, reference=None, *, axis="step", field="", xstep=None
):
    results = []
    for group in groups:
        runs, xs, ys = [], [], []
        for run in group.runs:
            y = measure(group.points.get((run, tag)), step, tail)
            if axis == "parameter":
                x = group.params.get(run, {}).get(field)
                try:
                    x = float(x)
                except (TypeError, ValueError, OverflowError):
                    x = None
                if not finite(x):
                    x = None
            elif axis == "metric":
                x = measure(group.points.get((run, field)), xstep, tail)
            else:
                x = step
            runs.append((run, x, y))
            if y is not None and (axis == "step" or x is not None):
                ys.append(y)
                if x is not None:
                    xs.append(x)
        mean, spread, count = aggregate(ys)
        results.append(
            dict(
                group=group,
                x=aggregate(xs)[0],
                mean=mean,
                sd=spread,
                n=count,
                runs=runs,
            )
        )
    ref = next((r["mean"] for r in results if r["group"].key == reference), None)
    for r in results:
        r["delta"] = (
            r["mean"] - ref if ref is not None and r["mean"] is not None else None
        )
    return results


def pretty(x):
    if x is None or (isinstance(x, float) and not finite(x)):
        return "—"
    if isinstance(x, float):
        return f"{x:.5g}"
    return str(x)


def config_value(group, key):
    values = sorted({pretty(group.params.get(run, {}).get(key)) for run in group.runs})
    return " / ".join(values) or "—"


def aligned(resources, points, *, tolerance=30):
    """Join host measurements by wall clock, keeping gaps in old archives."""
    if not resources or not points:
        return []
    ordered = sorted(resources)
    result = []
    for step, wall, _ in points:
        index = bisect_right(ordered, wall, key=lambda p: p[0]) - 1
        v = (
            ordered[index][1]
            if index >= 0 and wall - ordered[index][0] <= tolerance
            else None
        )
        result.append((step, v, None, int(v is not None)))
    return result


def export(path, columns, rows, latex=False):
    def safe(v):
        s = str(v) if isinstance(v, float) and finite(v) else pretty(v)
        if s.lstrip().startswith(("=", "+", "-", "@")) or s.startswith(
            ("\t", "\r", "\n")
        ):
            try:
                if not isfinite(float(s)):
                    raise ValueError
            except ValueError:
                return "'" + s
        return s

    def escape(v):
        repl = {
            "\\": r"\textbackslash{}",
            "~": r"\textasciitilde{}",
            "^": r"\textasciicircum{}",
        }
        return "".join(
            repl.get(c, "\\" + c if c in "&%$#_{}" else c)
            for c in pretty(v).replace("\n", " ").replace("\r", " ")
        )

    with Path(path).open(
        "w", encoding="utf-8" if latex else "utf-8-sig", newline=""
    ) as stream:
        if latex:
            stream.write(
                r"\begin{tabular}{l" + "r" * (len(columns) - 1) + "}\n\\hline\n"
            )
            for i, row in enumerate(chain([columns], rows)):
                stream.write(" & ".join(map(escape, row)) + r" \\" + "\n")
                if not i:
                    stream.write("\\hline\n")
            stream.write("\\hline\n\\end{tabular}\n")
        else:
            writer = csv.writer(stream)
            for row in chain([columns], rows):
                writer.writerow([safe(v) for v in row])
