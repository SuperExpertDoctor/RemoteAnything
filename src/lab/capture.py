"""User initiated, cancellable experiment transfers. The GUI only owns snapshots."""

from __future__ import annotations

import hashlib
import posixpath
from pathlib import Path
from threading import Event

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QDialog,
    QTreeWidget,
    QTreeWidgetItem,
    QLineEdit,
    QCheckBox,
    QComboBox,
    QHeaderView,
    QProgressBar,
    QFileDialog,
    QMessageBox,
)
from i18n import tr
from visual import INK, GRAY, BLUE, TEAL, RED, button, frame, label, layout, line, tone
from training.cache import key
from . import archive as store
from .settings import size


def resources(node):
    """Host series and explicitly monitored PIDs, never guessed process attribution."""
    values = {}
    if not node:
        return values

    def pair(pts, first, second):
        for i, caption in enumerate((first, second), 1):
            out = [(s[0], s[i]) for s in pts if s[i] is not None]
            if out:
                values[caption] = out

    pair(node.cpu.samples, "CPU %", "RAM GiB")
    for idx, device in list(node.devices.items())[:32]:
        pair(device.samples, f"GPU {idx} %", f"GPU {idx} GiB")
    for (_, pid, start), pts in list(node.history.lines.items())[-12:]:
        pair(pts, f"PID {pid} · {start} VRAM MiB", f"PID {pid} · {start} RSS MiB")
    return values


def archive_experiments(w, pairs=(), local=None, initial_name=""):
    if w.archive_task:
        w.archive_task.raise_()
        return
    if not local and not pairs:
        return
    if any(not n.active or j.board.mode != "launch" or not n.conn for n, j in pairs):
        QMessageBox.information(w, tr("实验归档"), tr("请先连接服务器并选择日志目录。"))
        return
    dialog = Capture(w, pairs, local, initial_name)
    w.archive_task = dialog
    try:
        dialog.exec()
    finally:
        w.archive_task = None
        dialog.deleteLater()


class Capture(QDialog):
    def __init__(self, w, pairs, local=None, initial_name=""):
        super().__init__(w)
        self.w = w
        self.root = w.data_home / "tensorboard"
        self.quota = max(1, w.preferences.value("lab/quota", 100, type=int)) * store.GiB
        self.sources = {}
        self.busy = False
        self.saved = []
        self.transfers = []
        for n, j in pairs:
            self.sources[key(n, j)] = (
                n,
                j.board.name,
                j.board.logdir,
                n.conn.transport,
            )
        if local:
            path = Path(local).resolve()
            identity = hashlib.sha256(("local\0" + str(path)).encode()).hexdigest()
            self.sources[identity] = (None, path.name, str(path), None)
        self.cancel = Event()
        self.first = next(iter(self.sources.values()))
        self.scanned = {}
        self.selection = {}
        self.observed = {}
        if w.lab:
            for (key_id, name), state in w.lab.sampling.runs.items():
                if key_id[5:] in self.sources and (
                    state.history or state.versions or state.events or state.log.lines
                ):
                    self.observed.setdefault(key_id[5:], {})[name] = state
        self.setWindowTitle(tr("归档到本地"))
        screen = w.screen().availableGeometry()
        self.resize(min(screen.width() - 40, 745), min(screen.height() - 60, 700))
        box = layout(self, True, 16, 10)
        header = frame(box)
        label(header, tr("实验归档"), 20, INK, 700, 1)
        label(header, "SSH / SFTP" if pairs else tr("本地导入"), 12, TEAL, 600)
        line(box)
        row = frame(box)
        self.mode = QComboBox()
        self.mode.addItem(tr("增量更新"), False)
        self.mode.addItem(tr("独立快照"), True)
        self.mode.setAccessibleName(tr("保存方式"))
        row.addWidget(self.mode)
        self.name = QLineEdit(initial_name or self.first[1])
        self.name.setMaxLength(90)
        self.name.setAccessibleName(tr("归档名称"))
        self.name.setVisible(len(self.sources) == 1)
        row.addWidget(self.name, 1)
        self.rescan = button(row, tr("重新扫描"), self.scan, "link", "refresh")
        self.tree = QTreeWidget()
        self.tree.setObjectName("profileTable")
        self.tree.setColumnCount(3)
        self.tree.setHeaderLabels([tr("实验 / 运行"), tr("事件文件"), tr("文件大小")])
        self.tree.header().setSectionResizeMode(0, QHeaderView.Stretch)
        self.tree.header().setStretchLastSection(False)
        for i in (1, 2):
            self.tree.header().setSectionResizeMode(i, QHeaderView.ResizeToContents)
        self.tree.setMinimumHeight(92)
        self.tree.itemChanged.connect(self.estimate)
        box.addWidget(self.tree, 1)
        opts = frame(box, "card", True, 12, 8)
        self.options = opts.parentWidget()
        self.asset = QLineEdit()
        if len(self.sources) == 1:
            extra = frame(opts)
            self.asset.setPlaceholderText(tr("可另选权重与配置目录"))
            extra.addWidget(self.asset, 1)
            button(extra, tr("浏览"), self.browse, "", "folder")
            self.asset.textChanged.connect(self.changed)
            self.asset.returnPressed.connect(self.scan)
        row = frame(opts)
        label(row, tr("模型权重"), 13, INK, 600)
        self.weights = QComboBox()
        for val, name in [
            ("index", "仅记录清单"),
            ("latest", "每目录最新一份"),
            ("best", "文件名含 best"),
            ("all", "全部权重"),
            ("none", "不记录"),
        ]:
            self.weights.addItem(tr(name), val)
        row.addWidget(self.weights, 1)
        self.weights.currentIndexChanged.connect(self.estimate)
        self.count = label(row, "", 12, BLUE, 500, 1)
        flags = frame(opts)
        self.config, self.telemetry, self.logs = [
            QCheckBox(tr(t)) for t in ("提取超参数", "资源采样", "训练输出日志")
        ]
        self.telemetry.setChecked(bool(pairs))
        self.telemetry.setVisible(bool(pairs))
        self.config.setChecked(True)
        for cb in [self.config, self.telemetry, self.logs]:
            flags.addWidget(cb)
            cb.toggled.connect(self.estimate)
        flags.addStretch()
        self.snippet = QCheckBox(tr("保存已选文件的已读片段"))
        self.snippet.setChecked(True)
        opts.addWidget(self.snippet)
        self.snippet.setVisible(False)
        self.snippet.toggled.connect(self.estimate)
        label(
            opts,
            tr(
                "事件文件按原样保存。增量更新保留未选中的历史运行，独立快照只包含本次选择。"
            ),
            12,
            GRAY,
            wrap=True,
        )
        loc = label(box, str(self.root), 12, GRAY, wrap=True)
        loc.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.progress = QProgressBar()
        self.progress.setTextVisible(False)
        self.progress.setFixedHeight(6)
        box.addWidget(self.progress)
        self.status = label(box, "", 13, GRAY, wrap=True)
        foot = frame(box)
        foot.addStretch()
        self.cancel_btn = button(foot, tr("取消"), self.reject)
        self.go = button(foot, tr("开始归档"), self.capture, "primary", "archive")
        self.go.setEnabled(False)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.report)
        self.timer.start(150)
        QTimer.singleShot(0, self, self.scan)

    def browse(self):
        n, _, path, transport = self.first
        if n:
            from gitgraph.panel import Directory

            d = Directory(self, transport, self.asset.text() or posixpath.dirname(path))
            picked = d.chosen() if d.exec() else ""
            d.deleteLater()
        else:
            picked = QFileDialog.getExistingDirectory(
                self, tr("选择目录"), str(Path(path).parent)
            )
        if picked:
            self.asset.setText(picked)
            self.scan()

    def changed(self):
        self.scanned = {}
        self.go.setEnabled(False)
        self.status.setText(tr("目录已更改，请重新扫描。"))

    def set_busy(self, busy):
        self.busy = busy
        for control in (self.name, self.mode, self.tree, self.options, self.rescan):
            control.setEnabled(not busy)
        self.progress.setVisible(busy)
        self.progress.setRange(0, 0)
        self.go.setEnabled(not busy and bool(self.scanned))

    def run(self, fn, done):
        self.cancel.clear()
        self.set_busy(True)
        self.transfers = []

        def complete(result):
            self.set_busy(False)
            if self.cancel.is_set() and not self.saved:
                return super(Capture, self).reject()
            done(result)

        def fail(msg):
            self.set_busy(False)
            if self.cancel.is_set():
                self.refresh_archive()
                return super(Capture, self).reject()
            self.status.setStyleSheet("color:" + tone(RED))
            self.status.setText(tr(msg) or tr("传输失败"))
            from notifications import operation_failed

            if self.first[0]:
                operation_failed(self.w, self.first[0], tr("实验归档"), tr(msg))
            if self.saved:
                self.refresh_archive()

        if not self.w.ops.submit(("capture", id(self)), fn, complete, fail, owner=self):
            fail(tr("正在处理…"))

    def scan(self):
        if self.busy:
            return
        self.status.setStyleSheet("color:" + tone(GRAY))
        self.status.setText(tr("正在扫描事件文件、配置和权重…"))
        self.scanned = {}
        extra = self.asset.text().strip()
        sources = list(self.sources.items())
        cancel = self.cancel

        def work():
            result = {}
            for identity, (node, name, path, transport) in sources:
                store.check(cancel)
                with store.connection(transport) as client:
                    source = store.Source(path, client)
                    files = store.discover(source, cancel)
                    if extra:
                        separate = store.Source(extra, client)
                        if separate.root != source.root:
                            files = [f for f in files if f.kind == "events"]
                            files += store.discover(separate, cancel, True)
                    result[identity] = files
            return result

        self.run(work, self.show_files)

    def show_files(self, scans):
        self.scanned = scans
        self.tree.blockSignals(True)
        self.tree.clear()
        self.selection = {}
        for identity, files in scans.items():
            runs = {}
            for f in files:
                if f.kind == "events":
                    runs.setdefault(f.run, []).append(f)
            for run in self.observed.get(identity, {}):
                runs.setdefault(run, [])
            self.selection[identity] = {}
            group = QTreeWidgetItem(
                self.tree,
                [
                    self.sources[identity][1],
                    str(sum(map(len, runs.values()))),
                    size(sum(f.size for row in runs.values() for f in row)),
                ],
            )
            group.setFlags(
                group.flags() | Qt.ItemIsAutoTristate | Qt.ItemIsUserCheckable
            )
            for run, items in runs.items():
                item = QTreeWidgetItem(
                    group, [run, str(len(items)), size(sum(i.size for i in items))]
                )
                item.setCheckState(0, Qt.Checked)
                self.selection[identity][run] = item
            group.setExpanded(len(scans) < 4)
        self.tree.blockSignals(False)
        self.estimate()

    def selected(self):
        for identity, files in self.scanned.items():
            runs = {
                r
                for r, item in self.selection[identity].items()
                if item.checkState(0) == Qt.Checked
            }
            if runs:
                yield (
                    identity,
                    store.choose(
                        files,
                        runs,
                        self.weights.currentData(),
                        self.config.isChecked(),
                        self.logs.isChecked(),
                        observed=bool(runs & self.observed.get(identity, {}).keys()),
                    ),
                )

    def states(self, key):
        return [
            self.observed[key][r]
            for r, t in self.selection.get(key, {}).items()
            if t.checkState(0) == Qt.Checked and r in self.observed.get(key, {})
        ]

    def snippets(self):
        return [
            st
            for key in self.sources
            for st in self.states(key)
            if st.cfg["archive_log"] and st.log.lines
        ]

    def estimate(self, *args):
        if self.busy or not self.scanned:
            return
        try:
            files = [f for _, rows in self.selected() for f in rows]
        except ValueError as ex:
            self.go.setEnabled(False)
            self.status.setText(tr(str(ex)))
            return
        self.count.setText(
            tr("{0} 个权重文件").format(sum(f.kind == "weights" for f in files))
        )
        snippets = self.snippets()
        self.snippet.setVisible(bool(snippets))
        if snippets:
            self.snippet.setText(
                tr("保存已选文件的已读片段")
                + "  ·  "
                + size(sum(st.log.size for st in snippets))
            )
        any_data = any(self.states(key) for key in self.sources)
        self.go.setEnabled(bool(files) or any_data)
        if not files and not any_data:
            self.status.setText(
                tr("未找到 TensorBoard 事件文件")
                if not any(self.selection.values())
                else tr("请至少选择一次运行")
            )
            return
        total = sum(
            f.size
            for f in files
            if f.kind != "weights" or self.weights.currentData() != "index"
        )
        self.status.setStyleSheet("color:" + tone(BLUE))
        self.status.setText(
            tr("已选 {0} 个事件文件  ·  原始数据 {1}  ·  归档上限 {2}").format(
                sum(f.kind == "events" for f in files), size(total), size(self.quota)
            )
        )

    def capture(self):
        if self.busy:
            return
        requests = []
        for identity, files in self.selected():
            node, name, path, transport = self.sources[identity]
            if node and (
                not node.active or not node.conn or node.conn.transport is not transport
            ):
                self.status.setText(tr("连接已更改，请重新打开归档窗口。"))
                return
            title = self.name.text().strip() if len(self.sources) == 1 else name
            requests.append(
                (
                    transport,
                    dict(
                        key=identity,
                        name=title or name,
                        items=files,
                        path=path,
                        origin=node.server.name if node else "",
                        server=self.w.log_key(node) if node else "",
                        address=store.endpoint(
                            node.server.user, node.server.host, node.server.ssh
                        )
                        if node
                        else {},
                        snapshot=self.mode.currentData(),
                        weights=self.weights.currentData(),
                        quota=self.quota,
                        resources=resources(node) if self.telemetry.isChecked() else {},
                        observations={
                            st.name: st.export(
                                self.snippet.isChecked() and st.cfg["archive_log"],
                                self.telemetry.isChecked(),
                                self.config.isChecked(),
                            )
                            for st in self.states(identity)
                        },
                    ),
                )
            )
        if not requests:
            return
        snippets = self.snippets() if self.snippet.isChecked() else []
        if (self.logs.isChecked() or snippets) and not self.w.ask(
            tr("训练输出可能包含敏感信息，确定复制到本地？")
            + "".join(
                "\n" + st.cfg["log"] + " · " + size(st.log.size) for st in snippets
            )
        ):
            return
        self.status.setText(tr("正在归档…"))
        cancel, root, committed = self.cancel, self.root, self.saved

        def work():
            for i, (transport, kwargs) in enumerate(requests):
                store.check(cancel)

                def report(done, total, sent):
                    self.transfers = (i, len(requests), done, total, sent)

                with store.connection(transport) as client:
                    result = store.save(
                        root, client=client, cancel=cancel, progress=report, **kwargs
                    )
                    committed.append(result)
            return committed

        def complete(rows):
            self.refresh_archive()
            from notifications import notify, Event as Kind

            for _, info in rows:
                node = self.sources[info["key"]][0]
                if node:
                    notify(
                        self.w,
                        node,
                        Kind.TRANSFER,
                        tr("实验归档"),
                        info["name"] + " · " + size(info["size"]),
                    )
            self.accept()

        self.run(work, complete)

    def refresh_archive(self):
        if not self.saved:
            return
        keys = [identity for identity, _ in self.saved]
        if self.w.lab:
            self.w.lab.reload(keys)
        self.w.experiments("archives", keys)

    def report(self):
        if not self.busy or not self.transfers or self.cancel.is_set():
            return
        i, count, done, total, sent = self.transfers
        self.progress.setRange(0, 1000)
        self.progress.setValue(round(1000 * (i + done / max(1, total)) / count))
        state = tr("建立离线索引…") if done == total else tr("正在归档…")
        self.status.setText(
            f"{i + 1} / {count}    {state}   {size(done)} / {size(total)}    "
            + tr("已传输")
            + " "
            + size(sent)
        )

    def reject(self):
        if self.busy:
            self.cancel.set()
            self.status.setText(tr("正在取消…"))
        else:
            super().reject()
