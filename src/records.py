"""Explicit, local snapshots. No server credentials or terminal contents."""

import gzip
import json
import time
import uuid

from PySide6.QtWidgets import QDialog, QInputDialog, QMessageBox, QScrollArea, QWidget

from host_charts import HostCharts
from visual import (
    BLUE,
    GRAY,
    INK,
    TEAL,
    VIOLET,
    Plot,
    button,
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
        entries.append(
            dict(
                name=n.server.name,
                interval=n.server.interval,
                connection=n.host.summary(),
                network=series(n.host.network),
                disks=list(n.host.disks),
                cpu=series(n.cpu.samples),
                cores=n.cpu.cores,
                gpu=[
                    dict(id=idx, row=d.row, samples=series(d.samples))
                    for idx, d in n.devices.items()
                ],
                processes=[
                    dict(gpu=k[0], pid=k[1], name=k[3], samples=series(v.samples))
                    for k, v in n.processes.items()
                ],
                boards=[
                    dict(
                        name=j.board.name,
                        mode=j.board.mode,
                        folder=j.board.logdir,
                        tag=j.selected,
                        points=j.points,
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
        raise ValueError("记录超过 32 MiB，请缩短记录时间范围或选择单台服务器。")
    with path.open("xb") as f:
        f.write(gzip.compress(content, compresslevel=3))
    return path


def load_record(path):
    with gzip.open(path, "rt", encoding="utf8") as f:
        raw = f.read(32 * 1024**2 + 1)
        if len(raw) > 32 * 1024**2:
            raise ValueError("监控记录过大")
        return json.loads(raw)


def save_record(w):
    nodes = [n for n in w.visible() if n.active]
    if not nodes:
        QMessageBox.information(w, "保存记录", "请先连接要记录的服务器。")
        return
    default = (
        "、".join(n.server.name for n in nodes) + "  " + time.strftime("%m-%d %H:%M")
    )
    title, ok = QInputDialog.getText(w, "保存监控记录", "记录名称", text=default)
    if not ok:
        return
    try:
        path = persist(
            w.record_dir, snapshot(nodes, title.strip() or default, w.seconds)
        )
        w.log("存档", "已保存 " + path.name)
        w.record_page = 0
        w.view(5)
    except (OSError, ValueError) as exc:
        QMessageBox.warning(w, "保存失败", str(exc))


def chart_pair(box, values, seconds, interval, when, gpu=False, cpu=False):
    row = frame(box, gap=24)
    for idx, text, color in [
        (1, "GPU 利用率" if gpu else "GPU 显存", TEAL),
        (2, "GPU 显存" if gpu else "CPU 内存 · RSS", VIOLET),
    ]:
        if cpu:
            text = "CPU 利用率" if idx == 1 else "系统内存"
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
        dialog.setWindowTitle("监控记录 · " + obj["title"])
        dialog.resize(960, 690)
        box = layout(dialog, True, 18, 14)
        label(box, obj["title"], 20, INK, 700, wrap=True)
        label(
            box,
            time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(obj["time"]))
            + f"   ·   最近 {obj['window'] // 60} 分钟",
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
                    "采样时 · " + entry["connection"][0],
                    entry["interval"],
                    obj["window"],
                    obj["time"],
                )
            elif entry.get("connection"):
                label(card, "    ·    ".join(entry["connection"]), 13, GRAY, wrap=True)
            if entry.get("cpu"):
                line(card)
                label(card, f"CPU · {entry['cores']} 个逻辑核心", 14, INK, 600)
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
                    b["name"] + "   ·   " + " / ".join(b["tag"] or ["无标量"]),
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
        QMessageBox.warning(w, "读取记录失败", str(exc))


def remove_record(w, path):
    if w.ask("移除此条本地监控记录？服务器配置和远端文件会保留。"):
        try:
            path.unlink()
        except OSError as exc:
            QMessageBox.warning(w, "无法移除", str(exc))
        w.render()


def remove_profile(w, n):
    if not w.ask(
        f"从存档中心删除 {n.server.name} 的 SSH 配置和任务设置？已连接的会话将作为临时连接保留，远端文件不受影响。"
    ):
        return
    n.archived = False
    if not n.conn and not n.retry_at:
        w.nodes.remove(n)
        if w.filter is n:
            w.filter = None
    w.form.clear_fields()
    w.save()


def archive_profile(w, n):
    n.archived = True
    w.save()


def record_list(w):
    paths = sorted(w.record_dir.glob("*.json.gz"), reverse=True)
    count = sum(n.archived for n in w.nodes)
    label(
        w.overview, f"SSH 存档  {count}     ·     监控快照  {len(paths)}", 14, INK, 600
    )
    group = frame(w.stack, "card", True, 18, 10)
    label(group, "SSH 连接信息", 17, INK, 650)
    if not w.nodes:
        label(group, "暂无 SSH 存档，可从连接入口添加服务器。", 13, GRAY)
    for node in w.nodes:
        s = node.server
        line(group)
        r = frame(group)
        col = frame(r, vertical=True, gap=3, stretch=1)
        label(col, s.name + ("" if node.archived else "  ·  临时"), 14, INK, 600)
        label(
            col,
            f"{s.user}@{s.host}:{s.ssh}   ·   {len(s.boards)} 个监视任务",
            12,
            GRAY,
            wrap=True,
        )
        button(
            r, "进入" if node.conn else "连接", lambda n=node: w.enter(n), "", "right"
        )
        if node.archived:
            button(r, "删除存档", lambda n=node: remove_profile(w, n), "stop")
        else:
            button(r, "保存存档", lambda n=node: archive_profile(w, n), "primary")
    label(w.stack, "监控快照", 17, INK, 650)
    w.hint.setText("删除 SSH 存档不会中断当前连接。移除本地记录不会修改远端文件。")
    if not paths:
        card = frame(w.stack, "card", True, 34, 14)
        label(card, "还没有监控记录", 18, INK, 650)
        label(
            card,
            "连接服务器后点击「保存记录」，可在离线状态下回看曲线。",
            13,
            GRAY,
            wrap=True,
        )
    page = min(getattr(w, "record_page", 0), max(0, (len(paths) - 1) // 12))

    def goto(value):
        w.record_page = value
        w.render(False)

    if len(paths) > 12:
        r = frame(w.stack)
        button(r, "上一页", lambda: goto(page - 1)).setEnabled(page > 0)
        label(r, f"{page + 1} / {(len(paths) + 11) // 12}", 13, GRAY)
        button(r, "下一页", lambda: goto(page + 1)).setEnabled(
            (page + 1) * 12 < len(paths)
        )
        r.addStretch()
    for path in paths[page * 12 : page * 12 + 12]:
        card = frame(w.stack, "card", True, 16, 6)
        row = frame(card)
        try:
            obj = load_record(path)
            label(row, obj["title"], 16, INK, 650, 1)
            button(row, "查看", lambda p=path: detail(w, p), "", "chart")
            servers = obj["servers"]
            note = (
                time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(obj["time"]))
                + f"    ·    {len(servers)} 台服务器    ·    {sum(len(n['processes']) for n in servers)} 个进程    ·    {sum(len(n['boards']) for n in servers)} 个任务"
            )
        except Exception:
            label(row, path.name, 14, INK, 500, 1)
            note = "记录无法读取"
        button(row, "移除", lambda p=path: remove_record(w, p), "stop")
        label(card, note, 12, GRAY)
    w.stack.addStretch()
