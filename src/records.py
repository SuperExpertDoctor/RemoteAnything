"""Explicit, local snapshots. No server credentials or terminal contents."""

from i18n import tr

import gzip
import json
import time
import uuid

from PySide6.QtWidgets import QDialog, QMessageBox, QScrollArea, QWidget

from host_charts import HostCharts
from telemetry import NetworkStatus
from visual import (
    BLUE,
    GRAY,
    INK,
    TEAL,
    VIOLET,
    Plot,
    frame,
    label,
    layout,
    line,
)


def snapshot(nodes, title, seconds):
    t = time.time()

    def series(it):
        return [p for p in it if p[0] >= t - seconds]

    entries = []
    for n in nodes:
        if not n.active:
            continue
        link = n.host.network_status(n.server.interval, bool(n.error))
        entries.append(
            dict(
                name=n.server.name,
                interval=n.server.interval,
                connection=n.host.summary(link),
                network_current=link.show_speed,
                network=series(n.host.network),
                disks=list(n.host.disks),
                cpu=series(n.cpu.samples),
                cores=n.cpu.cores,
                gpu=[
                    dict(id=idx, row=d.row, samples=series(d.samples))
                    for idx, d in n.devices.items()
                ],
                processes=[
                    dict(
                        gpu=gpu,
                        pid=proc.pid,
                        name=proc.name,
                        samples=[[n.process_time or t, vram, proc.rss]],
                    )
                    for proc in n.processes.values()
                    for gpu, vram in proc.devices.items()
                ],
                boards=[
                    dict(
                        name=j.board.name,
                        mode=j.board.mode,
                        folder=j.board.logdir,
                        tag=None,
                        points=[],
                        local=j.worker.cfg.local,
                        remote=j.worker.cfg.remote,
                    )
                    for j in n.jobs
                    if j.state == "运行中" and j.worker
                ],
            )
        )
    return dict(time=t, window=seconds, title=title, servers=entries)


def persist(folder, record):
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / (
        time.strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:10] + ".json.gz"
    )
    content = json.dumps(record, ensure_ascii=False, allow_nan=False).encode()
    if len(content) > 32 * 1024**2:
        raise ValueError(tr("记录超过 32 MiB，请缩短记录时间范围或选择单台服务器。"))
    with path.open("xb") as f:
        f.write(gzip.compress(content, compresslevel=3))
    return path


def load_record(path):
    with gzip.open(path, "rt", encoding="utf8") as f:
        raw = f.read(32 * 1024**2 + 1)
        if len(raw) > 32 * 1024**2:
            raise ValueError(tr("监控记录过大"))
        return json.loads(raw)


def chart_pair(box, values, seconds, interval, when, gpu=False, cpu=False):
    row = frame(box, gap=24)
    for idx, text, color in [
        (1, tr("GPU 利用率") if gpu else tr("GPU 显存"), TEAL),
        (2, tr("GPU 显存") if gpu else tr("CPU 内存 · RSS"), VIOLET),
    ]:
        if cpu:
            text = tr("CPU 利用率") if idx == 1 else tr("系统内存")
        col = frame(row, vertical=True, stretch=1)
        unit = ("%" if idx == 1 else " GiB") if gpu else " MiB"
        latest = values[-1][idx] if values else None
        label(
            col,
            text + "   " + (f"{latest:.2f}" + unit if latest is not None else "—"),
            14,
            color,
            600,
        )
        graph = Plot(color)
        col.addWidget(graph)
        top = (
            100 if gpu and idx == 1 else max([v[idx] or 0 for v in values] + [1]) * 1.15
        )
        graph.series(values, idx, max(interval * 2.6, 5), seconds, top, unit, end=when)


def detail(w, path):
    try:
        obj = load_record(path)
        dialog = QDialog(w)
        dialog.setWindowTitle(tr("监控记录 · ") + obj["title"])
        dialog.resize(960, 690)
        box = layout(dialog, True, 18, 14)
        label(box, obj["title"], 20, INK, 700, wrap=True)
        label(
            box,
            time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(obj["time"]))
            + tr("   ·   最近 {0} 分钟").format(obj["window"] // 60),
            13,
            GRAY,
        )
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        inner = QWidget()
        scroll.setWidget(inner)
        stack = layout(inner, True, 6, 15)
        box.addWidget(scroll, 1)
        for entry in obj["servers"]:
            card = frame(stack, "card", True, 18, 12)
            label(card, entry["name"], 18, INK, 700)
            if "network" in entry:
                charts = HostCharts(card)
                charts.refresh(
                    entry["network"],
                    entry["disks"],
                    NetworkStatus(
                        tr("采样时 · ") + entry["connection"][0],
                        "neutral",
                        entry.get("network_current", True),
                    ),
                    entry["interval"],
                    obj["window"],
                    obj["time"],
                )
            elif entry.get("connection"):
                label(card, "    ·    ".join(entry["connection"]), 13, GRAY, wrap=True)
            if entry.get("cpu"):
                line(card)
                label(
                    card,
                    tr("CPU · {0} 个逻辑核心").format(entry["cores"]),
                    14,
                    INK,
                    600,
                )
                chart_pair(
                    card,
                    entry["cpu"],
                    obj["window"],
                    entry["interval"],
                    obj["time"],
                    True,
                    True,
                )
            for d in entry["gpu"]:
                line(card)
                label(card, f"GPU {d['id']}   ·   {d['row'][1]}", 14, INK, 600)
                chart_pair(
                    card,
                    d["samples"],
                    obj["window"],
                    entry["interval"],
                    obj["time"],
                    True,
                )
            for p in entry["processes"]:
                line(card)
                label(
                    card,
                    f"GPU {p['gpu']}    PID {p['pid']}    {p['name']}",
                    14,
                    INK,
                    600,
                    wrap=True,
                )
                chart_pair(
                    card, p["samples"], obj["window"], entry["interval"], obj["time"]
                )
            for b in entry["boards"]:
                line(card)
                label(
                    card,
                    b["name"] + "   ·   " + " / ".join(b["tag"] or [tr("无标量")]),
                    14,
                    BLUE,
                    600,
                    wrap=True,
                )
                label(
                    card,
                    f"{b['folder']}     {b['remote']} → {b['local']}",
                    13,
                    GRAY,
                    wrap=True,
                )
                if b["points"]:
                    graph = Plot(BLUE, True)
                    graph.scalar_data(b["points"])
                    card.addWidget(graph)
        stack.addStretch()
        dialog.exec()
        dialog.deleteLater()
    except Exception as exc:
        QMessageBox.warning(w, tr("读取记录失败"), str(exc))


def remove_record(w, path):
    if w.ask(tr("移除此条本地监控记录？服务器配置和远端文件会保留。")):
        try:
            path.unlink()
        except OSError as exc:
            QMessageBox.warning(w, tr("无法移除"), str(exc))
        w.render()


def remove_profile(w, n):
    if not w.ask(
        tr(
            "从存档中心删除 {0} 的 SSH 配置、已记住的登录凭据和任务设置？已连接的会话将作为临时连接保留，远端文件不受影响。"
        ).format(n.server.name)
    ):
        return
    if not w.erase_login(n):
        return
    n.archived = False
    if not n.conn and not n.retry_at:
        w.nodes.remove(n)
        if w.filter is n:
            w.filter = None
    w.form.clear_fields()
    w.save()


def archive_profile(w, n):
    w.store_profile(n)


def record_list(w):
    from archives import ArchiveView
    from i18n import language

    if hasattr(w, "archives") and w.archives.language != language():
        w.workspaces.removeWidget(w.archives)
        w.archives.deleteLater()
        del w.archives
    if not hasattr(w, "archives"):
        w.archives = ArchiveView(w)
        w.workspaces.addWidget(w.archives)
    w.scroll.hide()
    w.workspaces.setCurrentWidget(w.archives)
    w.workspaces.show()
    w.archives.sync()
    w.hint.setText(tr("删除 SSH 存档不会中断当前连接。移除本地记录不会修改远端文件。"))
