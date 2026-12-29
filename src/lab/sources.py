"""Practical starting points for empty experiment views."""

from PySide6.QtWidgets import QInputDialog

from i18n import tr
from visual import BLUE, GRAY, INK, button, frame, icon, label, line


def start_remote(lab):
    w = lab.w
    nodes = [n for n in w.nodes if n.active]
    if not nodes:
        w.manage()
        return
    server = nodes[0]
    if len(nodes) > 1:
        names = [f"{i + 1}   {n.server.display}" for i, n in enumerate(nodes)]
        name, ok = QInputDialog.getItem(
            lab, tr("添加日志目录"), tr("选择服务器"), names, 0, False
        )
        if not ok:
            return
        server = nodes[names.index(name)]
    if not server.active or server not in w.nodes:
        return
    previous = set(id(job) for job in server.jobs)
    w.activate(server, 1)
    w.edit_task(server)
    if not server.active:
        return
    job = next(
        (j for j in server.jobs if id(j) not in previous and j.board.mode == "launch"),
        None,
    )
    if job:
        from training.cache import key

        w.experiments("monitor", ["live:" + key(server, job)])


def source_row(box, name, glyph, description, action, callback, primary=False):
    row = frame(box, pad=(4, 5, 4, 5), stretch=1, gap=13)
    marker = label(row, "")
    marker.setPixmap(icon(glyph, BLUE, 21).pixmap(21, 21))
    detail = frame(row, vertical=True, gap=5, stretch=1)
    detail.addStretch()
    label(detail, tr(name), 15, INK, 650, wrap=True)
    label(detail, tr(description), 13, GRAY, wrap=True)
    detail.addStretch()
    button(row, tr(action), callback, "primary" if primary else "", glyph)


def sources(box, lab, *, compare=None):
    online = any(n.active for n in lab.w.nodes)
    if compare and lab.entries():
        line(box)
        source_row(
            box,
            "实验库",
            "layers",
            "选中实验后，分别指定每组曲线使用的原始 Tag。",
            "选择实验",
            compare,
            True,
        )
    line(box)
    source_row(
        box,
        "远程训练",
        "server",
        "添加训练目录后可单独关联进程与文本日志，不必启动 TensorBoard 服务。"
        if online
        else "连接 SSH 后选择日志目录，关联训练进程和文本输出。",
        "添加日志目录" if online else "服务器管理",
        lambda: start_remote(lab),
        not compare,
    )
    line(box)
    source_row(
        box,
        "本地实验",
        "folder",
        "导入包含事件文件的目录，离线查看指标、配置与权重清单。",
        "导入目录",
        lab.import_local,
    )
    if lab.stored and not compare and lab.section != "archives":
        line(box)
        source_row(
            box,
            "实验归档",
            "archive",
            "回放已保存的运行，仅显示归档时保留的数据。",
            "打开归档",
            lambda: lab.navigate("archives"),
        )
    elif lab.live and not compare:
        line(box)
        source_row(
            box,
            "实验归档",
            "archive",
            "选择运行、权重和配置，将实验资料保存到本机。",
            "从服务器归档",
            lab.archive_jobs,
        )
    elif not compare or not lab.entries():
        from preferences import settings

        line(box)
        source_row(
            box,
            "本地存储",
            "archive",
            "查看存储目录、归档配额和本机空间。",
            "存储管理",
            lambda: settings(lab.w, "存储管理"),
        )
