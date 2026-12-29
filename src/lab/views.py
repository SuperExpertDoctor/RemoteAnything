"""Persistent comparison views. One row maps an independent chart to real tags.

Views store stable source ids, optional run subsets and per-source tag names.
A missing source or tag is kept in the configuration and never substituted.
"""

from __future__ import annotations

import uuid
from bisect import bisect_right
from collections import Counter
from dataclasses import replace
from math import isfinite
from .analysis import default_metric, summarize, trajectory, pretty
from .archive import read_json, write_json, link

MAX_GROUPS = 12
MAX_METRICS = 24
MAX_VIEWS = 100
COLORS = (
    "#3759DB",
    "#008E82",
    "#7652D8",
    "#CD740E",
    "#C74A70",
    "#327495",
    "#819524",
    "#A05186",
    "#607D8B",
    "#6B6ED2",
    "#5D914A",
    "#A55C3A",
)


def _validate_view(v, *, draft=False):
    if not isinstance(v, dict):
        raise ValueError("归档索引无效")
    if not v and draft:
        return
    keys = v.get("sources")
    if (
        not isinstance(keys, list)
        or len(keys) > MAX_GROUPS
        or any(not isinstance(key, str) or not key for key in keys)
        or len(set(keys)) != len(keys)
    ):
        raise ValueError("归档索引无效")
    if draft and v.get("building") and "metrics" not in v:
        return
    if (
        not isinstance(v.get("name"), str)
        or (not draft and not isinstance(v.get("id"), str))
        or v.get("axis") not in ("step", "metric", "parameter")
        or not isinstance(v.get("metrics"), list)
        or not 0 < len(v["metrics"]) <= MAX_METRICS
        or not isinstance(v.get("runs"), dict)
        or not isinstance(v.get("columns", {}), dict)
        or not isinstance(v.get("reference", ""), str)
        or not isinstance(v.get("x"), str)
        or not all(isinstance(v.get(k), bool) for k in ("spread", "delta", "split"))
        or any(
            v.get(k) is not None and (type(v[k]) is not int or not 0 <= v[k] < 2**63)
            for k in ("end", "xstep")
        )
    ):
        raise ValueError("归档索引无效")
    for selected in [*v["runs"].values(), *v.get("columns", {}).values()]:
        if not isinstance(selected, list) or not all(
            isinstance(k, str) for k in selected
        ):
            raise ValueError("归档索引无效")
    seen = set()
    for m in v["metrics"]:
        if (
            not isinstance(m, dict)
            or not all(isinstance(m.get(k), str) for k in ("id", "tag", "title"))
            or m["id"] in seen
            or not isinstance(m.get("tags"), dict)
            or not all(isinstance(t, str) for t in m["tags"].values())
        ):
            raise ValueError("归档索引无效")
        seen.add(m["id"])


def library(root):
    path = root / "library.json"
    if link(root):
        raise ValueError("归档路径不允许使用链接")
    if not path.exists():
        return {"records": {}, "views": [], "draft": {}}
    data = read_json(path)
    if (
        not isinstance(data, dict)
        or not isinstance(data.get("views"), list)
        or not isinstance(data.get("records"), dict)
    ):
        raise ValueError("归档索引无效")
    data.setdefault("draft", {})
    if len(data["views"]) > MAX_VIEWS:
        raise ValueError("归档索引无效")
    for value in data["records"].values():
        if not isinstance(value, dict) or any(
            not isinstance(item, str)
            if key in ("name", "project", "notes", "tags")
            else type(item) is not bool
            if key == "star"
            else not isinstance(item, (int, float)) or key != "visited"
            for key, item in value.items()
        ):
            raise ValueError("归档索引无效")
    if "tables" in data:
        from .pivot.model import Plan

        tables = data["tables"]
        if not isinstance(tables, list) or len(tables) > MAX_VIEWS:
            raise ValueError("归档索引无效")
        seen = set()
        for item in tables:
            p = Plan.parse(item)
            if not p.name or not p.id or p.id in seen:
                raise ValueError("归档索引无效")
            seen.add(p.id)
    for view in data["views"]:
        _validate_view(view)
    _validate_view(data["draft"], draft=True)
    return data


def persist(root, data):
    if link(root):
        raise ValueError("归档路径不允许使用链接")
    write_json(root / "library.json", data)


def metric(tag, groups):
    return dict(
        id=uuid.uuid4().hex,
        title=tag.rsplit("/", 1)[-1],
        tag=tag,
        tags={g.key: tag for g in groups if tag in g.tags},
    )


def set_experiments(view, groups):
    """Do not overwrite explicit exclusions when editing a view."""
    before = set(view.get("sources", []))
    view["sources"] = [g.key for g in groups]
    view["runs"] = {
        key: items
        for key, items in view.get("runs", {}).items()
        if key in view["sources"]
    }
    for m in view.get("metrics", []):
        m["tags"] = {
            key: value for key, value in m["tags"].items() if key in view["sources"]
        }
        for g in groups:
            if g.key not in before and g.key not in m["tags"] and m["tag"] in g.tags:
                m["tags"][g.key] = m["tag"]
    if view.get("reference") not in view["sources"]:
        view["reference"] = view["sources"][0] if groups else ""


def new_view(groups, name=""):
    groups = list(groups)[:MAX_GROUPS]
    frequencies = Counter(t for g in groups for t in g.tags)
    tags = sorted(frequencies, key=lambda tag: (-frequencies[tag], tag))
    first = (
        default_metric([t for t in tags if frequencies[t] == frequencies[tags[0]]])
        if tags
        else ""
    )
    if first:
        tags.remove(first)
        tags.insert(0, first)
    metrics = [metric(t, groups) for t in tags[: min(4, len(tags))]]
    counts = Counter(m["title"] for m in metrics)
    for m in metrics:
        if counts[m["title"]] > 1:
            m["title"] = m["tag"]
    view = dict(
        name=name,
        metrics=metrics,
        axis="step",
        x="",
        xstep=None,
        end=None,
        tail=1,
        delta=False,
        spread=True,
        notes="",
        runs={},
        split=False,
    )
    set_experiments(view, groups)
    return view


def materialize(view, data):
    groups = []
    for source in view.get("sources", []):
        if source not in data:
            continue
        group = data[source]
        included = view.get("runs", {}).get(source)
        if included is not None:
            group = group.subset(group.name, group.key, set(included))
        if view.get("split"):
            for name in group.runs:
                label = name if name != "." else group.name
                if len(view["sources"]) > 1 and name != ".":
                    label = group.name + " / " + name
                groups.append(group.subset(label, source + "#" + name, {name}))
        else:
            groups.append(group)
    return groups


def resolve(m, g):
    return m["tags"].get(g.key.split("#", 1)[0], "")


def project(groups, m, x=None):
    """Use temporary keys so metric captions never need to equal source tags."""
    result = []
    for g in groups:
        ytag = resolve(m, g)
        xtag = resolve(x, g) if x else None
        pts = {(run, "y"): row for (run, tag), row in g.points.items() if tag == ytag}
        if xtag:
            pts.update(
                {(run, "x"): row for (run, tag), row in g.points.items() if tag == xtag}
            )
        result.append(
            replace(
                g, points=pts, params={run: g.params.get(run, {}) for run in g.runs}
            )
        )
    return result


def finish_step(view, groups):
    if view.get("end") is not None:
        return view["end"]
    # A common budget across all selected tags and sources. Missing series
    # do not force the step back to zero.
    last = []
    for g in groups:
        tags = {resolve(m, g) for m in view.get("metrics", ())}
        last.extend(s[-1][0] for (_, t), s in g.points.items() if s and t in tags)
    return min(last) if last else None


def evaluate(view, groups, m, *, charts=True):
    """Resolve aliases, preserve per-run observations and report absolute deltas."""
    axis = view.get("axis", "step")
    x = (
        next((r for r in view["metrics"] if r["id"] == view.get("x")), None)
        if axis == "metric"
        else None
    )
    mapped = project(groups, m, x)
    end = finish_step(view, groups)
    xtarget = view.get("xstep") if view.get("xstep") is not None else end
    reference = view.get("reference")
    if "#" not in (reference or "") and view.get("split"):
        reference = next(
            (g.key for g in groups if g.key.split("#", 1)[0] == reference), None
        )
    tail = 5 if view.get("tail") == 5 else 1
    result = summarize(
        mapped,
        "y",
        end,
        tail,
        reference,
        axis=axis,
        field="x" if x else view.get("x", ""),
        xstep=xtarget,
    )
    for i, (g, r) in enumerate(zip(groups, result)):
        r["color"] = COLORS[i % len(COLORS)]
        r["reference"] = g.key == reference
        r["tag"] = resolve(m, g)
        r["step"] = end
        if charts:
            r["line"] = (
                trajectory(r["group"], "y", tail, width=190, end=end)
                if axis == "step"
                else [(r["x"], r["mean"], r["sd"], r["n"])]
                if r["x"] is not None
                else []
            )
    return result


def as_text(r, delta=False):
    v = r["delta" if delta else "mean"]
    if v is None or not isfinite(v):
        return "—"
    if delta:
        return f"{v:+.5g}"
    return pretty(v) + (" ± " + pretty(r["sd"]) if r["sd"] is not None else "")


def export_rows(view, groups):
    """Emit auditable, full precision results, one row per run and chart."""
    for m in view["metrics"]:
        for g, r in zip(groups, evaluate(view, groups, m, charts=False)):
            for run, x, y in r["runs"] or [("", None, None)]:
                points = g.points.get((run, r["tag"]), ())
                step = r["step"]
                stop = (
                    bisect_right(points, step, key=lambda p: p[0])
                    if step is not None
                    else len(points)
                )
                observed = points[stop - 1][0] if y is not None and stop else None
                yield [
                    view["name"],
                    m["title"],
                    g.name,
                    g.origin,
                    run,
                    r["tag"],
                    view["axis"],
                    x,
                    step,
                    observed,
                    view.get("tail", 1),
                    y,
                    r["mean"],
                    r["sd"],
                    r["n"],
                    r["delta"],
                    g.key,
                ]
