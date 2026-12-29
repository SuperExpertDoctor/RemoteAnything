"""Global access to existing per-server experiment notes, without migrating user files."""

import heapq
import json

from PySide6.QtWidgets import (
    QComboBox,
    QFileDialog,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
)

from i18n import tr
from visual import GRAY, button, frame, label

from .controls import cell, table
from .run_dialogs import heading, moment, sheet


def records(lab):
    from research.client import history, key

    from .archive import link

    w = lab.w
    root = w.record_dir.parent / "experiments"
    nodes = {key(n.server.host, n.server.ssh, n.server.user): n for n in w.nodes}
    d, box = sheet(lab, "实验记录", 930, 650)
    top = heading(box, "实验记录", "log")
    query = QLineEdit()
    query.setPlaceholderText(tr("搜索实验、来源或标签"))
    query.setClearButtonEnabled(True)
    top.addWidget(query, 1)
    servers = QComboBox()
    servers.setAccessibleName(tr("选择服务器"))
    servers.setMaximumWidth(220)
    top.addWidget(servers)
    for code, n in nodes.items():
        if n.active:
            servers.addItem(n.server.display, code)

    def enter():
        server = nodes.get(servers.currentData())
        if server and server.active:
            d.accept()
            w.show_training_task(server, 0)

    button(top, tr("编辑实验"), enter, "primary", "edit").setEnabled(
        servers.count() > 0
    )
    t = table(box, [tr("实验名称"), tr("服务器"), tr("环境"), tr("时间")], 0, 40)
    for i, size in enumerate((202, 125, 158), 1):
        t.setColumnWidth(i, size)
    detail = QPlainTextEdit()
    detail.setReadOnly(True)
    detail.setMaximumHeight(162)
    detail.setAccessibleName(tr("实验详情"))
    box.addWidget(detail)
    actions = frame(box)
    status = label(actions, tr("正在读取实验数据…"), 12, GRAY, stretch=1, wrap=True)
    results = []
    shown = []

    def save():
        i = t.currentRow()
        if 0 <= i < len(shown):
            path, record = shown[i]
            dest, _ = QFileDialog.getSaveFileName(
                d, tr("导出到本机"), path.name, "JSON (*.json)"
            )
            if dest:
                try:
                    with open(dest, "w", encoding="utf-8") as stream:
                        json.dump(record, stream, ensure_ascii=False, indent=2)
                except OSError as ex:
                    QMessageBox.warning(d, tr("保存失败"), str(ex))

    export = button(actions, tr("导出到本机"), save, "", "save")
    export.setEnabled(False)
    button(actions, tr("关闭"), d.accept)

    def focus():
        i = t.currentRow()
        export.setEnabled(0 <= i < len(shown))
        detail.setPlainText("")
        if 0 <= i < len(shown):
            path, record = shown[i]
            if path.parent.name in nodes:
                servers.setCurrentIndex(servers.findData(path.parent.name))
            fields = "\n".join(f"{k}    {v}" for k, v in record["fields"].items() if v)
            detail.setPlainText(fields + "\n" + str(record.get("notes", "")))

    def draw():
        q = query.text().strip().casefold()
        shown[:] = [(p, v) for p, v in results if q in str(v).casefold()]
        t.blockSignals(True)
        t.setRowCount(0)
        t.setRowCount(len(shown))
        for i, (path, v) in enumerate(shown):
            f = v["fields"]
            for j, val in enumerate(
                [
                    f.get("name", ""),
                    v.get("server", "—"),
                    f.get("env") or "—",
                    moment(v["time"], True),
                ]
            ):
                cell(t, i, j, str(val)[:180])
        t.blockSignals(False)
        if shown:
            t.selectRow(0)
        focus()
        status.setText(
            tr("{0} 条记录").format(len(shown))
            + "  ·  "
            + tr("按服务器汇总本地快照，编辑时请选择在线服务器。")
        )

    t.itemSelectionChanged.connect(focus)
    query.textChanged.connect(draw)

    def read():
        if not root.is_dir() or link(root):
            return []
        return heapq.nlargest(
            500,
            (
                item
                for p in root.iterdir()
                if not link(p) and p.is_dir()
                for item in history(p)
            ),
            key=lambda item: item[1]["time"],
        )

    def loaded(items):
        results[:] = items
        draw()

    w.ops.submit(("library-records", id(d)), read, loaded, status.setText, owner=d)
    d.exec()
    d.deleteLater()
