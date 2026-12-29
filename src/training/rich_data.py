"""Immutable summaries only. Encoded frames and playback buffers are separate and transient."""

from bisect import bisect_right
import json
import math

KINDS = {
    "video": "视频",
    "histogram": "直方图",
    "image": "图像",
    "text": "文本",
    "hparams": "超参数",
    "audio": "音频",
}
TYPES = {
    "all": "全部",
    "scalar": "标量",
    "histogram": "直方图",
    "distribution": "分布",
    "image": "图像",
    "video": "视频",
    "text": "文本",
    "hparams": "超参数",
    "audio": "音频",
}


# Include the plugin in the key to keep a scalar and image with identical tags distinct.
def tag_key(tag, kind):
    return tag + "  · " + kind


def tag_text(tag):
    head, sep, kind = tag.rpartition("  · ")
    return head if sep and kind in KINDS else tag


def at(series, step):
    if not series:
        return None
    # HParams session_start_info describes the run. SummaryWriter can emit
    # it together with the final score at the end of training, long after
    # the first scalar. Keep the score, media and text strictly causal.
    last = series[-1]
    if step is None or (isinstance(last[2], dict) and last[2].get("kind") == "hparams"):
        return last
    i = bisect_right(series, step, key=lambda x: x[0])
    return series[i - 1] if i else None


def checked(entry):
    kind = entry["type"]
    if kind not in KINDS:
        return
    v = entry["value"]
    if not isinstance(v, dict):
        return
    if kind == "histogram":
        if len(v["q"]) != 5 or len(v["bins"]) != 32:
            return
        if not all(
            math.isfinite(n)
            for n in [v["low"], v["high"], v["total"], *v["q"], *v["bins"]]
        ):
            return
        if (
            not math.isfinite(v["high"] - v["low"])
            or v["high"] < v["low"]
            or not all(0 <= x <= 1 for x in v["bins"])
        ):
            return
    elif kind in ("image", "video", "audio"):
        if v.get("format") not in ("gif", "jpeg", "png", "webp", "wav"):
            return
        if not isinstance(v["file"], str) or not isinstance(v["crc"], str):
            return
        if not all(
            type(v[k]) is int and v[k] >= 0
            for k in ("bytes", "slot", "offset", "index")
        ):
            return
    elif kind == "text":
        if not isinstance(v.get("text"), str) or len(v["text"]) > 8192:
            return
        if "slot" in v and not (
            v.get("partial") is True
            and v.get("format") == "utf8"
            and v["slot"] == 0
            and isinstance(v.get("file"), str)
            and isinstance(v.get("crc"), str)
            and all(
                type(v[k]) is int and v[k] >= 0 for k in ("bytes", "offset", "index")
            )
            and v["bytes"] <= 256 * 1024
        ):
            return
    elif kind == "hparams":
        if not all(isinstance(x, (str, bool, int, float)) for x in v.values()):
            return
    tag = entry["tag"]
    run = entry["run"]
    if (
        not isinstance(run, str)
        or not isinstance(tag, str)
        or not tag
        or max(len(run), len(tag)) > 4096
    ):
        return
    if type(entry["step"]) is not int or not math.isfinite(entry["wall"]):
        return
    if len(json.dumps(entry, allow_nan=False)) > (110000 if kind == "text" else 45000):
        return
    return (run, tag_key(tag, kind)), (
        entry["step"],
        entry["wall"],
        dict(kind=kind, payload=v),
    )


def merge(old, entries, resets=(), purges=None):
    if not entries and not resets and not purges:
        return old
    rows = {}
    for k, data in old.items():
        if k[0] in resets:
            continue
        cut = (purges or {}).get(k[0], {}).get("*")
        left = data if cut is None else [r for r in data if r[0] < cut]
        if left:
            rows[k] = list(left)
    for entry in entries[:3200]:
        try:
            pair = checked(entry)
        except (ValueError, KeyError, TypeError, OverflowError):
            continue
        if not pair:
            continue
        key, row = pair
        if key not in rows and len(rows) >= 256:
            continue
        curve = rows.setdefault(key, [])
        while curve and curve[-1][0] >= row[0]:
            curve.pop()
        curve.append(row)
    # Share space fairly, retaining each series' newest record first.
    # Bound both object count and serialized size, including untrusted text.
    keep = {key: [] for key in rows}
    budget = 1300 * 1024
    count = 0
    for i in range(1, 193):
        found = False
        for key, values in rows.items():
            if i > len(values):
                continue
            row = values[-i]
            if row[2]["kind"] == "hparams" and i > 1:
                continue
            cost = len(json.dumps(row)) + 96
            if cost > budget or count >= 2048:
                continue
            keep[key].append(row)
            budget -= cost
            count += 1
            found = True
        if not found:
            break
    return {k: list(reversed(v)) for k, v in keep.items() if v}


def flatten(rows):
    return [
        dict(
            run=run,
            tag=tag_text(tag),
            type=v["kind"],
            step=step,
            wall=wall,
            value=v["payload"],
        )
        for (run, tag), series in rows.items()
        for step, wall, v in series
    ]
