"""Desktop experiment notebook, checkpoint manager and research previews."""

import json
import posixpath
import queue
import threading
import time
from pathlib import Path

from paramiko import SSHException
from PySide6.QtCore import QSignalBlocker, Qt, QTimer
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QComboBox,
    QDialog,
    QFileDialog,
    QBoxLayout,
    QFormLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QListWidget,
    QMessageBox,
    QPlainTextEdit,
    QSlider,
    QStackedWidget,
    QSizePolicy,
    QTreeWidgetItem,
    QWidget,
)

from files import Pane, complete_folders, fmt_size
from session import background
from i18n import tr
from visual import GRAY, INK, TEAL, button, frame, label, layout, line, tone

from .client import (
    download,
    environment_yaml,
    history,
    key,
    package_diff,
    query,
    resume,
    save_record,
    t,
    versions,
)
from .images import RASTERS, Comparison, projection, read_image
from .schedule import TrainingQueue
from .widgets import Empty, Hint, Sections, card, heading, marker, placeholder, table


def edit(box, value="", hint=""):
    field = QLineEdit()
    field.setMaxLength(4096)
    field.setText(value)
    field.setPlaceholderText(hint)
    box.addWidget(field, 1)
    return field


def ask(owner, title, text, details=""):
    dialog = QMessageBox(owner)
    dialog.setIcon(QMessageBox.Warning)
    dialog.setWindowTitle(title)
    dialog.setTextFormat(Qt.PlainText)
    dialog.setText(text)
    if details:
        dialog.setDetailedText(details)
    dialog.setStandardButtons(QMessageBox.Ok | QMessageBox.Cancel)
    dialog.setDefaultButton(QMessageBox.Cancel)
    result = dialog.exec() == QMessageBox.Ok
    dialog.deleteLater()
    return result


class ResearchPanel(QWidget):
    def __init__(self, window, node, job=None, path=None, *, embedded=False):
        super().__init__(window, Qt.Widget if embedded else Qt.Window)
        self.embedded = embedded
        self.stopped = False
        self.pending_path = None
        if not embedded:
            self.setAttribute(Qt.WA_DeleteOnClose)
        self.owner, self.node = window, node
        self.transport = getattr(node.conn, "transport", None)
        self.generation = node.generation
        self.root = (
            window.record_dir.parent
            / "experiments"
            / key(node.server.host, node.server.ssh, node.server.user)
        )
        self.running = None
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.poll)
        self.completers = []
        self.setWindowTitle(t("科研工具", "Research tools") + " · " + node.server.name)
        box = layout(self, True, (0, 0, 8, 8) if embedded else 14, 12)
        if not embedded:
            screen = self.screen().availableGeometry()
            self.resize(min(1060, screen.width() - 28), min(710, screen.height() - 54))
            head = frame(box)
            label(head, tr("科研工具"), 19, INK, 650)
            label(head, node.server.display, 13, GRAY, stretch=1)
        self.tabs = Sections(box)
        self.experiments()
        self.environments()
        self.scheduler = TrainingQueue(self)
        self.rank_page()
        self.weights()
        self.previews()
        foot = frame(box)
        self.status = Hint(foot, 1)
        self.cancel = button(foot, tr("取消操作"), self.abort)
        self.cancel.hide()
        if not embedded:
            button(foot, tr("关闭"), self.close)
        else:
            foot.parentWidget().setSizePolicy(
                QSizePolicy.Preferred, QSizePolicy.Maximum
            )
        self.refresh_jobs()
        self.set_board(job or next(iter(node.jobs), None))
        self.boards.activated.connect(lambda i: self.set_board(self.boards.itemData(i)))
        self.tabs.currentChanged.connect(self.switch_page)
        if path:
            self.open_path(path)
        else:
            self.read_history()

    def read_history(self):
        root = self.root
        self.run(lambda stop: history(root), self.show_history, local=True)

    def switch_page(self, index):
        if not self.running:
            self.status.clear()
            if index == 0 and not self.history_loaded:
                self.read_history()
            if index == 2:
                self.scheduler.source_summary()

    def refresh_jobs(self):
        jobs = self.node.jobs
        signature = [(id(job), job.board.name) for job in jobs]
        if getattr(self, "job_signature", None) == signature:
            return
        self.job_signature = signature
        selected = self.boards.currentData()
        with QSignalBlocker(self.boards):
            self.boards.clear()
            self.boards.addItem(tr("独立实验"), None)
            for job in jobs:
                self.boards.addItem(job.board.name, job)
            self.boards.setCurrentIndex(max(0, self.boards.findData(selected)))
        if selected and self.boards.currentIndex() == 0:
            self.load_accuracy(None)

    def open_path(self, path):
        if self.running:
            self.pending_path = path
            return
        self.tabs.setCurrentWidget(self.preview_page)
        self.input_a.setText(path)
        self.input_b.clear()
        self.preview()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, "scheduler"):
            self.fit_layout()

    def fit_layout(self):
        self.tabs.fit()
        for column in self.form_labels:
            width = max(
                item.fontMetrics().horizontalAdvance(item.text()) for item in column
            )
            for caption in column:
                caption.setFixedWidth(width + 2)
        narrow = self.width() < 850
        self.record_body.setDirection(
            QBoxLayout.TopToBottom if narrow else QBoxLayout.LeftToRight
        )
        self.record_body.setStretch(0, 0 if narrow else 5)
        self.record_body.setStretch(1, 1 if narrow else 2)
        self.history_card.setMinimumWidth(0 if narrow else 236)
        self.history_card.setMinimumHeight(215 if narrow else 0)
        self.scheduler.fit(self.width())
        self.preview_inputs.setDirection(
            QBoxLayout.TopToBottom if narrow else QBoxLayout.LeftToRight
        )

    def retranslate(self):
        self.boards.setItemText(0, tr("独立实验"))
        self.accuracy_source.setItemText(0, tr("手动填写"))
        self.notes.setPlaceholderText(
            tr("记录本次改动、观察和下一步计划。请勿填写凭据。")
        )
        self.scheduler.retranslate()
        self.selection()
        self.fit_layout()

    def closeEvent(self, event):
        self.stop()
        super().closeEvent(event)

    def connected(self):
        return (
            self.node.active
            and self.generation == self.node.generation
            and self.transport is not None
            and getattr(self.node.conn, "transport", None) is self.transport
        )

    def run(self, fn, done, *, local=False, write=False):
        if self.running or self.stopped:
            return
        if not local and not self.connected():
            self.status.setText(
                t(
                    "请重新连接服务器并打开科研工具。",
                    "Reconnect and reopen Research tools.",
                )
            )
            return
        stop = threading.Event()
        results = queue.Queue(1)
        self.running = stop, results, done, local, write
        self.cancel.setVisible(not write)
        self.status.setText(t("正在处理…", "Working…"))
        self.tabs.set_busy(True)

        def worker():
            try:
                results.put(fn(stop))
            except Exception as exc:  # noqa: BLE001 - transport exceptions go to GUI
                results.put(exc)

        background(worker)
        self.timer.start(65)

    def abort(self):
        if self.running:
            self.running[0].set()
            self.status.setText(t("正在取消…", "Cancelling…"))

    def stop(self):
        if self.stopped:
            return
        self.stopped = True
        self.pending_path = None
        self.timer.stop()
        self.abort()
        self.running = None
        self.scheduler.shutdown()
        for completion in self.completers:
            completion.stop()

    def poll(self):
        if not self.running:
            return
        stop, results, done, local, write = self.running
        try:
            data = results.get_nowait()
        except queue.Empty:
            progress = getattr(stop, "progress", "")
            if progress and not stop.is_set():
                self.status.setText(progress)
            return
        self.timer.stop()
        self.tabs.set_busy(False)
        self.cancel.hide()
        self.running = None
        try:
            if stop.is_set():
                self.status.setText(t("已取消", "Cancelled"))
            elif isinstance(data, Exception):
                raise data
            elif not local and not self.connected():
                raise ConnectionError(t("SSH 连接已变化。", "SSH connection changed."))
            else:
                self.status.clear()
                done(data)
        except Exception as exc:  # noqa: BLE001 - renders failures across worker boundary
            message = str(exc) or type(exc).__name__
            if write:
                self.tree.clear()
                message += t(
                    " 请刷新确认远端结果。", " Refresh to verify remote changes."
                )
            self.status.setText(message[:360])
        if self.pending_path and not self.stopped:
            path, self.pending_path = self.pending_path, None
            self.open_path(path)

    def rpc(self, request, done, write=False):
        transport = self.transport
        self.run(lambda stop: query(transport, request, stop), done, write=write)

    def browse(self, target, folder=False):
        if not self.connected():
            self.status.setText(t("SSH 连接不可用。", "SSH is offline."))
            return
        value = target.text().strip()
        initial = value if folder else posixpath.dirname(value)
        initial = initial or self.fields["workdir"].text().strip() or "."
        child = QDialog(self)
        child.setWindowTitle(t("选择远端路径", "Choose remote path"))
        child.resize(620, 530)
        box = layout(child, True, 12, 8)
        pane = Pane(self.transport, compact=True, initial=initial, folders_only=folder)
        pane.tree.setSelectionMode(QAbstractItemView.SingleSelection)
        box.addWidget(pane, 1)
        actions = frame(box)
        actions.addStretch()
        button(actions, t("取消", "Cancel"), child.reject)
        choose = button(actions, t("选择", "Choose"), child.accept, "primary")

        def update():
            items = pane.tree.selectedItems()
            choose.setEnabled(
                bool(
                    pane.tree.isEnabled()
                    and pane.path
                    and (folder or (items and not items[0].data(0, Qt.UserRole)))
                )
            )

        pane.tree.itemSelectionChanged.connect(update)
        pane.loading.connect(lambda: choose.setEnabled(False))
        pane.directoryChanged.connect(update)
        pane.openFile.connect(lambda name: child.accept())
        update()
        if child.exec() and pane.path:
            items = pane.tree.selectedItems()
            name = posixpath.join(pane.path, items[0].text(0)) if items else pane.path
            target.setText(name)
        pane.stop()
        child.deleteLater()

    def path_edit(self, box, field, folder=True):
        if self.transport:
            self.completers.append(complete_folders(field, self.transport))
        button(
            box,
            "",
            lambda: self.browse(field, folder),
            "icon",
            "folder",
            t("浏览远端路径", "Browse remote path"),
        )

    def experiments(self):
        box = self.tabs.page("实验记录", "log")
        toolbar = frame(box, gap=8)
        self.boards = QComboBox()
        self.boards.setProperty("verbatim", True)
        self.boards.setMinimumContentsLength(4)
        self.boards.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.boards.setAccessibleName(tr("关联任务"))
        label(toolbar, tr("关联任务"), 13, GRAY)
        toolbar.addWidget(self.boards, 1)
        button(toolbar, tr("打开仓库"), self.open_git, "", "git")
        button(toolbar, tr("保存快照"), self.save, "primary", "save")
        self.record_body = frame(box, stretch=1, gap=12)
        form = card(self.record_body, stretch=5, gap=10)
        self.fields = {}
        self.form_labels = [[], []]
        self.accuracy_source = QComboBox()
        self.accuracy_source.setProperty("verbatim", True)
        self.accuracy_source.setMinimumContentsLength(4)
        self.accuracy_source.setSizeAdjustPolicy(
            QComboBox.AdjustToMinimumContentsLengthWithIcon
        )
        self.accuracy_source.activated.connect(self.pick_accuracy)

        def rows(specs):
            pair = frame(form, gap=16)
            columns = [QFormLayout(), QFormLayout()]
            for column in columns:
                column.setVerticalSpacing(9)
                column.setHorizontalSpacing(9)
                column.setLabelAlignment(Qt.AlignLeft | Qt.AlignVCenter)
                column.setFieldGrowthPolicy(QFormLayout.AllNonFixedFieldsGrow)
                pair.addLayout(column, 1)
            for i, (name, caption, kind) in enumerate(specs):
                holder = QWidget()
                row = layout(holder, gap=2)
                if name == "metric":
                    field = self.accuracy_source
                    row.addWidget(field, 1)
                else:
                    self.fields[name] = field = edit(row)
                    if kind is not None:
                        self.path_edit(row, field, kind)
                field.setAccessibleName(tr(caption))
                caption_label = QLabel(tr(caption))
                caption_label.setBuddy(field)
                self.form_labels[i % 2].append(caption_label)
                columns[i % 2].addRow(caption_label, holder)

        heading(form, tr("实验配置"), "controls").addStretch()
        rows(
            [
                ("name", "实验名称", None),
                ("env", "Conda 环境", None),
                ("workdir", "工作目录", True),
                ("git", "Git 仓库", True),
                ("script", "训练脚本", False),
                ("config", "配置文件", False),
                ("logdir", "日志目录", True),
                ("weights", "权重目录", True),
            ]
        )
        line(form)
        heading(form, tr("运行与指标"), "chart").addStretch()
        rows(
            [
                ("pid", "PID", None),
                ("gpu", "GPU", None),
                ("accuracy", "最佳准确率", None),
                ("metric", "指标来源", None),
            ]
        )
        self.fields["pid"].editingFinished.connect(self.gpus)
        for field_name, hint in (
            ("pid", "训练进程号"),
            ("gpu", "GPU 序号"),
            ("accuracy", "手动填写"),
            ("script", "选择训练脚本"),
            ("config", "可选"),
        ):
            self.fields[field_name].setPlaceholderText(tr(hint))
        line(form)
        heading(form, tr("实验备注"), "edit").addStretch()
        self.notes = QPlainTextEdit()
        self.notes.setPlaceholderText(
            tr("记录本次改动、观察和下一步计划。请勿填写凭据。")
        )
        self.notes.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Ignored)
        self.notes.setMinimumHeight(67)
        form.addWidget(self.notes, 1)
        side = card(self.record_body, stretch=2)
        self.history_card = side.parentWidget()
        row = heading(side, tr("本机快照"), "clock")
        row.addStretch()
        self.snapshot_count = marker(row, "0")
        line(side)
        self.snapshots = QListWidget()
        self.snapshots.setObjectName("researchHistory")
        self.snapshots.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Ignored)
        self.snapshots.setMinimumHeight(107)
        self.snapshots.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.snapshots.setTextElideMode(Qt.ElideMiddle)
        placeholder(
            self.snapshots, "archive", tr("暂无快照"), tr("保存实验后可在这里载入")
        )
        side.addWidget(self.snapshots, 1)
        self.snapshots.itemDoubleClicked.connect(self.restore)
        self.snapshots.currentRowChanged.connect(self.snapshot_info)
        self.details = Hint(side)
        self.details.setWordWrap(False)
        self.details.setProperty("verbatim", True)
        row = frame(side)
        self.load_button = button(row, tr("载入"), self.restore)
        self.export_button = button(
            row, tr("导出 JSON"), self.export_record, "", "down"
        )
        self.stored = []
        self.history_loaded = False
        self.snapshot_info(-1)

    def load_accuracy(self, job):
        # Offer only observed metrics from this job. Keep manual entry as default.
        from math import isfinite

        self.accuracy_source.clear()
        self.accuracy_source.addItem(t("手动填写", "Manual"))
        pool = getattr(getattr(self.owner, "training", None), "pool", {})
        for source in pool.values():
            if source.node is not self.node or source.job is not job:
                continue
            for (run, tag), samples in source.points.items():
                if "acc" not in tag.lower():
                    continue
                best = max(
                    (value for _, _, value in samples if isfinite(value)), default=None
                )
                if best is not None:
                    self.accuracy_source.addItem(run + " · " + tag, best)

    def pick_accuracy(self, index):
        if index:
            value = self.accuracy_source.itemData(index)
            self.fields["accuracy"].setText(
                f"{value:.8g}" if isinstance(value, float) else str(value)
            )

    def set_board(self, job):
        self.load_accuracy(job)
        self.boards.setCurrentIndex(max(0, self.boards.findData(job)))
        board = job.board if job else None
        for field in self.fields.values():
            field.clear()
        self.notes.clear()
        if board:
            self.fields["name"].setText(board.name)
            self.fields["env"].setText(board.env)
            if board.mode == "launch":
                self.fields["logdir"].setText(board.logdir)
                self.fields["workdir"].setText(
                    posixpath.dirname(board.logdir.rstrip("/"))
                )
        self.conda.setText(
            board.conda if board and board.conda is not None else self.node.server.conda
        )

    def open_git(self):
        path = self.fields["git"].text().strip()
        if not path:
            self.browse(self.fields["git"], True)
            path = self.fields["git"].text().strip()
        if path and self.connected():
            self.owner.open_git(self.node, path)
            if not self.embedded:
                self.showMinimized()

    def gpus(self):
        pid = self.fields["pid"].text().strip()
        if pid.isdecimal() and len(pid) <= 10 and int(pid) in self.node.processes:
            self.fields["gpu"].setText(
                ",".join(map(str, sorted(self.node.processes[int(pid)].devices)))
            )

    def values(self):
        fields = {name: field.text().strip() for name, field in self.fields.items()}
        # Keep the original precision in a snapshot when displaying a rounded metric.
        value = self.accuracy_source.currentData()
        if isinstance(value, float) and fields["accuracy"] == f"{value:.8g}":
            fields["accuracy"] = str(value)
        return fields

    def save(self):
        fields = self.values()
        if not fields["name"] or (fields["pid"] and not fields["pid"].isdigit()):
            self.status.setText(
                t("请填写实验名并检查 PID。", "Enter a name and check the PID.")
            )
            return
        data = {
            "time": time.time(),
            "server": self.node.server.display,
            "fields": fields,
            "notes": self.notes.toPlainText(),
            "version": 1,
            "metric": self.accuracy_source.currentText()
            if self.accuracy_source.currentIndex() > 0
            else "",
        }
        if len(json.dumps(data).encode()) > 96 * 1024:
            self.status.setText(t("请缩短备注或路径。", "Shorten notes or paths."))
            return
        transport, root, online = self.transport, self.root, self.connected()

        def worker(stop):
            if online and (fields["git"] or fields["pid"]):
                try:
                    data["metadata"] = query(
                        transport,
                        {"op": "snapshot", "git": fields["git"], "pid": fields["pid"]},
                        stop,
                    )
                except (OSError, SSHException, EOFError, ValueError):
                    data["metadata"] = {"unavailable": True}
            if stop.is_set():
                raise InterruptedError()
            save_record(root, data)
            return history(root)

        def saved(items):
            self.show_history(items)
            self.status.setText(t("已保存在本机", "Saved locally") + " · " + str(root))

        self.run(worker, saved, local=True)

    def show_history(self, items):
        self.stored = items
        self.history_loaded = True
        self.snapshot_count.setText(str(len(items)))
        self.snapshots.clear()
        for path, obj in items:
            stamp = time.strftime("%Y-%m-%d  %H:%M:%S", time.localtime(obj["time"]))
            self.snapshots.addItem(
                str(obj["fields"].get("name", ""))[:64] + "\n" + stamp
            )
        if items:
            self.snapshots.setCurrentRow(0)

    def snapshot_info(self, index):
        self.load_button.setEnabled(index >= 0)
        self.export_button.setEnabled(index >= 0)
        if index < 0:
            self.details.clear()
            return
        path, obj = self.stored[index]
        meta = obj.get("metadata") or {}
        info = []
        env = obj["fields"].get("env")
        acc = obj["fields"].get("accuracy")
        if env or acc:
            info.append("   ·   ".join(str(v)[:32] for v in (env, acc) if v))
        if meta.get("commit"):
            info.append(
                str(meta.get("branch", ""))[:20] + " · " + str(meta["commit"])[:12]
            )
        if any(
            meta.get(k) for k in ("unavailable", "git_unavailable", "pid_unavailable")
        ):
            info.append(t("部分远端信息不可用", "Some remote metadata unavailable"))
        self.details.setText("\n".join(info))
        self.details.setAccessibleDescription(str(path))

    def restore(self):
        i = self.snapshots.currentRow()
        if i < 0:
            return
        record = self.stored[i][1]
        self.boards.setCurrentIndex(0)
        self.load_accuracy(None)
        if record.get("metric"):
            self.accuracy_source.addItem(
                record["metric"], record["fields"].get("accuracy", "")
            )
            self.accuracy_source.setCurrentIndex(1)
        for name, field in self.fields.items():
            field.setText(str(record["fields"].get(name, "")))
        self.notes.setPlainText(str(record.get("notes", "")))

    def export_record(self):
        i = self.snapshots.currentRow()
        if i >= 0:
            path, record = self.stored[i]
            self.save_text(path.name, json.dumps(record, ensure_ascii=False, indent=2))

    def save_text(self, name, content):
        target, _ = QFileDialog.getSaveFileName(
            self, t("导出到本机", "Export locally"), name
        )
        if target:
            self.run(
                lambda stop: Path(target).write_text(content, encoding="utf-8"),
                lambda result: self.status.setText(target),
                local=True,
            )

    def weights(self):
        box = self.tabs.page("权重管理", "layers")
        controls = frame(box)
        label(controls, tr("权重目录"), 13, GRAY)
        self.folder = edit(controls, hint=tr("选择远端目录，仅扫描当前层"))
        linked = self.fields["weights"]
        linked.textChanged.connect(self.folder.setText)
        self.folder.textChanged.connect(linked.setText)
        self.path_edit(controls, self.folder)
        button(controls, tr("扫描"), self.scan, "primary", "refresh")
        self.folder.returnPressed.connect(self.scan)
        result = card(box, stretch=1)
        row = heading(result, tr("模型权重"), "layers")
        row.addStretch()
        self.summary = label(row, "", 12, GRAY, 500)
        self.tree = table(
            result,
            [tr("文件名"), tr("大小"), tr("修改时间"), tr("保护状态")],
            "layers",
            tr("尚未扫描权重"),
            tr("选择目录后点击扫描，按修改时间查看模型文件"),
        )
        self.tree.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.tree.setColumnWidth(1, 100)
        self.tree.setColumnWidth(2, 170)
        self.tree.setColumnWidth(3, 112)
        self.folder.textChanged.connect(self.invalidate)
        self.tree.itemSelectionChanged.connect(self.selection)
        actions = frame(result, gap=6)
        self.mark_action = button(actions, tr("切换最佳标记"), self.mark)
        self.download_action = button(actions, tr("下载"), self.fetch, "", "down")
        self.resume_action = button(actions, tr("恢复命令"), self.template, "", "code")
        actions.addStretch()
        self.clean_action = button(
            actions, tr("清理所选"), self.cleanup, "stop", "trash"
        )
        label(
            result,
            tr("自动保护最佳、最新、链接和两分钟内更新的文件。清理前会再次检查占用。"),
            12,
            GRAY,
            wrap=True,
        )
        self.invalidate()

    def invalidate(self):
        self.tree.clear()
        self.listed = ""
        self.rows = []
        self.selection()
        self.tree.empty.title.setText(tr("尚未扫描权重"))

    def best_key(self):
        return "research/best/" + key(str(self.root), self.listed)

    def marked(self):
        raw = self.owner.preferences.value(self.best_key(), "[]")
        try:
            return {x for x in json.loads(raw) if isinstance(x, str)}
        except (TypeError, ValueError):
            return set()

    def scan(self):
        folder = self.folder.text().strip()
        if not folder:
            self.status.setText(t("请先选择权重目录。", "Select a checkpoint folder."))
            return
        self.invalidate()
        self.rpc({"op": "weights", "folder": folder}, self.show_weights)

    def show_weights(self, result):
        self.tree.clear()
        self.listed = result["folder"]
        self.rows = result["rows"]
        self.tree.empty.title.setText(tr("该目录未找到权重"))
        marks = self.marked()
        names = {
            "best": "best / last",
            "link": t("链接", "Linked"),
            "recent": t("近期更新", "Recent"),
            "name": t("特殊文件名", "Special name"),
            "newest": t("最新", "Newest"),
            "": "",
        }
        for index, item in enumerate(self.rows):
            modified = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(item["mtime"]))
            reason = (
                t("★ 最佳", "★ Best")
                if item["name"] in marks
                else names[item["reason"]]
            )
            row = QTreeWidgetItem(
                [item["name"], fmt_size(item["size"]), modified, reason]
            )
            row.setData(0, Qt.UserRole, index)
            if reason:
                row.setForeground(3, QColor(tone(TEAL)))
            self.tree.addTopLevelItem(row)
        self.selection()

    def selected(self, one=False):
        rows = [
            self.rows[item.data(0, Qt.UserRole)] for item in self.tree.selectedItems()
        ]
        if not rows or (one and len(rows) != 1):
            self.status.setText(
                t("请选择一个权重。", "Select one checkpoint.")
                if one
                else t("请先选择权重。", "Select checkpoints first.")
            )
            return []
        return rows

    def selection(self):
        chosen = self.tree.selectedItems()
        size = sum(x["size"] for x in self.rows)
        selected = [self.rows[x.data(0, Qt.UserRole)] for x in chosen]
        subtotal = sum(row["size"] for row in selected)
        self.mark_action.setEnabled(bool(chosen))
        self.download_action.setEnabled(bool(chosen))
        self.resume_action.setEnabled(len(chosen) == 1)
        marks = self.marked() if chosen else set()
        count = sum(not row["reason"] and row["name"] not in marks for row in selected)
        self.clean_action.setEnabled(0 < count <= 100)
        self.summary.setText(
            t(
                "共 {0} 个权重 · {1}     已选 {2} 个 · {3}",
                "{0} checkpoints · {1}     {2} selected · {3}",
            ).format(len(self.rows), fmt_size(size), len(chosen), fmt_size(subtotal))
        )

    def mark(self):
        rows = self.selected()
        if not rows:
            return
        current = self.marked()
        current.symmetric_difference_update(x["name"] for x in rows)
        self.owner.preferences.setValue(self.best_key(), json.dumps(sorted(current)))
        self.owner.preferences.sync()
        self.show_weights({"folder": self.listed, "rows": self.rows})
        self.status.setText(
            t("最佳标记已保存在本机。", "Best marks saved on this computer.")
        )

    def fetch(self):
        rows = self.selected()
        if not rows:
            return
        target = QFileDialog.getExistingDirectory(
            self,
            t("下载到本机目录 · 不覆盖同名文件", "Download to folder · no overwrites"),
        )
        if target:
            transport, folder = self.transport, self.listed

            def worker(stop):
                def update(done, total, other):
                    stop.progress = fmt_size(done) + " / " + fmt_size(total)

                return download(transport, folder, rows, target, stop, update)

            self.run(
                worker,
                lambda count: self.status.setText(
                    t("下载完成", "Downloaded") + " · " + target
                ),
            )

    def template(self):
        rows = self.selected(True)
        if not rows:
            return
        try:
            command = resume(
                self.values(), posixpath.join(self.listed, rows[0]["name"])
            )
        except ValueError as exc:
            self.status.setText(str(exc))
            return
        popup = QDialog(self)
        popup.resize(650, 270)
        popup.setWindowTitle(t("恢复训练命令", "Resume training"))
        box = layout(popup, True, 14, 12)
        label(
            box,
            t(
                "请核对脚本参数，命令不会自动执行。",
                "Verify the script flags. This command is never run automatically.",
            ),
            13,
            GRAY,
        )
        source = QPlainTextEdit(command)
        box.addWidget(source, 1)
        button(
            box,
            t("复制到剪贴板", "Copy to clipboard"),
            lambda: QApplication.clipboard().setText(source.toPlainText()),
            "primary",
        )
        popup.exec()
        popup.deleteLater()

    def cleanup(self):
        rows, best = self.selected(), self.marked()
        chosen = [r for r in rows if not r["reason"] and r["name"] not in best]
        if not chosen or len(chosen) > 100:
            self.status.setText(
                t(
                    "请选择 1 到 100 个未受保护的权重。",
                    "Select 1–100 unprotected files.",
                )
            )
            return
        paths = "\n".join(posixpath.join(self.listed, r["name"]) for r in chosen)
        total = fmt_size(sum(r["size"] for r in chosen))
        text = t(
            "永久删除以下 {0} 个远端权重，预计释放 {1}？已排除 {2} 个受保护的文件。此操作无法撤销。",
            "Permanently delete {0} remote checkpoints to free up to {1}? {2} protected files excluded. This cannot be undone.",
        ).format(len(chosen), total, len(rows) - len(chosen))
        if not ask(
            self,
            t("确认清理", "Confirm cleanup"),
            self.node.server.display
            + "\n\n"
            + text
            + (
                "\n\n" + paths
                if len(chosen) <= 6
                else "\n\n"
                + t(
                    "请展开详细信息核对完整路径。",
                    "Expand details to review full paths.",
                )
            ),
            paths if len(chosen) > 6 else "",
        ):
            return
        request = {
            "op": "cleanup",
            "folder": self.listed,
            "best": sorted(self.marked()),
            "selected": [{"name": x["name"], "stamp": x["stamp"]} for x in chosen],
        }

        def removed(result):
            self.invalidate()
            note = t(
                "已删除 {0} 个，跳过 {1} 个已变化、受保护或无法确认占用的文件。请重新扫描。",
                "Deleted {0}. Skipped {1} changed, protected or unverified files. Scan again.",
            ).format(len(result["deleted"]), len(result["skipped"]))
            self.status.setText(note)

        self.rpc(request, removed, write=True)

    def environments(self):
        box = self.tabs.page("Conda 环境", "code")
        form = card(box)
        header = frame(form)
        label(header, tr("Conda 路径"), 13, GRAY)
        self.conda = edit(header, hint=tr("留空自动查找"))
        button(header, tr("列出环境"), self.envs, "primary", "refresh")
        envs = frame(form)
        self.left, self.right = QComboBox(), QComboBox()
        for name, combo in zip(("A", "B"), (self.left, self.right)):
            marker(envs, name)
            combo.setAccessibleName("Conda " + name)
            combo.setProperty("verbatim", True)
            combo.setMinimumContentsLength(3)
            combo.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
            envs.addWidget(combo, 1)
            combo.currentIndexChanged.connect(self.clear_packages)
        self.inspect_a = button(envs, tr("查看 A"), lambda: self.packages(False))
        self.compare_ab = button(
            envs, tr("对比"), lambda: self.packages(True), "", "files"
        )
        result = card(box, stretch=1)
        row = heading(result, tr("环境依赖"), "layers")
        row.addStretch()
        self.package_count = marker(row, "0")
        self.ver = Hint(result)
        self.ver.setProperty("verbatim", True)
        self.pkgs = table(
            result,
            [tr("依赖"), "A", "B"],
            "code",
            tr("等待选择环境"),
            tr("列出环境后查看 A，或选择两个环境对比版本和来源"),
        )
        self.pkgs.header().setSectionResizeMode(QHeaderView.Stretch)
        footer = frame(result)
        label(footer, tr("导出环境 A 的依赖"), 12, GRAY, stretch=1, wrap=True)
        self.yaml_action = button(
            footer, "environment.yml", self.export_env, "", "down"
        )
        self.pip_action = button(
            footer, "requirements.txt", self.export_pip, "", "down"
        )
        self.conda.textChanged.connect(self.left.clear)
        self.conda.textChanged.connect(self.right.clear)
        self.clear_packages()

    def envs(self):
        def show(prefixes):
            preferred = self.fields["env"].text()
            self.left.clear()
            self.right.clear()
            self.left.addItems(prefixes)
            self.right.addItems(prefixes)
            for i, prefix in enumerate(prefixes):
                if preferred in (prefix, posixpath.basename(prefix)):
                    self.left.setCurrentIndex(i)
                    break
            if len(prefixes) > 1:
                self.right.setCurrentIndex(1 if self.left.currentIndex() == 0 else 0)
            self.preview_python.clear()
            self.preview_python.addItem("python3", "python3")
            for prefix in prefixes:
                self.preview_python.addItem(
                    prefix, posixpath.join(prefix, "bin/python")
                )
            self.status.setText(
                t("共 {0} 个环境", "{0} environments").format(len(prefixes))
            )

        self.rpc({"op": "envs", "conda": self.conda.text().strip()}, show)

    def clear_packages(self):
        self.pkgs.clear()
        self.ver.clear()
        self.a_rows = []
        self.package_count.setText("0")
        ready = self.left.currentIndex() >= 0
        self.inspect_a.setEnabled(ready)
        self.compare_ab.setEnabled(ready and self.right.currentIndex() >= 0)
        self.yaml_action.setEnabled(False)
        self.pip_action.setEnabled(ready)
        self.pkgs.empty.title.setText(tr("等待选择环境"))

    def packages(self, compare):
        left, right = self.left.currentText(), self.right.currentText()
        if not left:
            self.envs()
            return
        conda, transport = self.conda.text().strip(), self.transport

        def worker(stop):
            a = query(
                transport, {"op": "packages", "conda": conda, "prefix": left}, stop
            )
            b = (
                query(
                    transport, {"op": "packages", "conda": conda, "prefix": right}, stop
                )
                if compare
                else []
            )
            return a, b

        def loaded(data):
            self.a_rows, b = data
            text = "A   " + versions(self.a_rows)
            if compare:
                text += "\nB   " + versions(b)
            self.ver.setText(text)
            rows = package_diff(self.a_rows, b)
            self.pkgs.clear()
            self.pkgs.setColumnHidden(2, not compare)
            self.yaml_action.setEnabled(bool(self.a_rows))
            self.package_count.setText(str(len(rows)))
            self.pkgs.empty.title.setText(
                tr("两个环境的依赖一致") if compare else tr("未发现依赖")
            )
            self.pkgs.addTopLevelItems([QTreeWidgetItem(list(row)) for row in rows])
            self.status.setText(
                (
                    t("版本或来源差异", "Version or source differences")
                    if compare
                    else t("依赖数量", "Packages")
                )
                + f" · {len(rows)}"
            )

        self.run(worker, loaded)

    def export_env(self):
        if not self.a_rows:
            self.status.setText(t("请先查看环境 A。", "Inspect A first."))
            return
        self.save_text(
            "environment.yml", environment_yaml(self.left.currentText(), self.a_rows)
        )

    def export_pip(self):
        if not self.left.currentText():
            self.envs()
            return
        self.rpc(
            {
                "op": "requirements",
                "prefix": self.left.currentText(),
                "conda": self.conda.text().strip(),
            },
            lambda text: self.save_text("requirements.txt", text),
        )

    def previews(self):
        box = self.tabs.page("数据与图像", "image")
        self.preview_page = self.tabs.widget(self.tabs.count() - 1)
        form = card(box)
        self.preview_inputs = frame(form)
        inputs = []
        for name, hint in [("A", "远端数据文件或图片"), ("B", "对比图片，可留空")]:
            row = frame(self.preview_inputs, gap=4, stretch=1)
            marker(row, name)
            field = edit(row, hint=tr(hint))
            field.setAccessibleName(tr(hint))
            self.path_edit(row, field, False)
            field.returnPressed.connect(self.preview)
            inputs.append(field)
        self.input_a, self.input_b = inputs
        options = frame(form)
        label(options, tr("远端 Python"), 13, GRAY)
        self.preview_python = QComboBox()
        self.preview_python.setProperty("verbatim", True)
        self.preview_python.setSizeAdjustPolicy(
            QComboBox.AdjustToMinimumContentsLengthWithIcon
        )
        self.preview_python.setMinimumContentsLength(5)
        self.preview_python.addItem("python3", "python3")
        options.addWidget(self.preview_python, 1)
        button(options, tr("查找环境"), self.envs)
        button(options, tr("预览"), self.preview, "primary", "open")
        box = card(box, stretch=1)
        row = heading(box, tr("文件预览"), "image")
        row.addStretch()
        self.viewer = QStackedWidget()
        box.addWidget(self.viewer, 1)
        self.no_preview = Empty(
            "image",
            tr("从远端选择一份数据或图片"),
            tr("填写第二张图片后，可并排查看或滑动对比"),
        )
        empty = self.no_preview.layout()
        empty.takeAt(empty.count() - 1)
        label_hint = QLabel(
            "NPY · NPZ · MAT · HDF5 · CSV · JSON · YAML · Parquet · Safetensors · PNG · JPG · PLY · PCD · OBJ"
        )
        empty.addWidget(label_hint)
        label_hint.setWordWrap(True)
        label_hint.setAlignment(Qt.AlignCenter)
        label_hint.setObjectName("researchHint")
        empty.addStretch()
        self.viewer.addWidget(self.no_preview)
        self.text = QPlainTextEdit()
        self.text.setReadOnly(True)
        self.text.setObjectName("journal")
        self.viewer.addWidget(self.text)
        self.canvas = Comparison()
        self.viewer.addWidget(self.canvas)
        self.canvas.status.connect(lambda text: self.status.setText(text))
        tools = frame(box)
        self.image_tools = tools.parentWidget()
        self.mode = QComboBox()
        self.mode.addItems([tr("并排对比"), tr("滑动对比")])
        self.mode.currentIndexChanged.connect(self.compare_mode)
        tools.addWidget(self.mode)
        self.slider = QSlider(Qt.Horizontal)
        self.slider.setRange(0, 100)
        self.slider.setValue(50)
        self.slider.valueChanged.connect(self.compare_mode)
        tools.addWidget(self.slider, 1)
        button(tools, "−", lambda: self.canvas.change_zoom(1 / 1.4))
        button(tools, "+", lambda: self.canvas.change_zoom(1.4))
        button(tools, t("适应", "Fit"), self.canvas.reset)
        button(tools, t("导出 PNG", "Export PNG"), self.export_png, "", "down")
        self.image_tools.hide()
        self.caption = Hint(box)
        self.caption.setText(
            tr(
                "图片上限 24 MiB、1600 万像素。部分格式需在远端安装 scipy、h5py 或 pyarrow。"
            )
        )

    def compare_mode(self):
        swipe = self.mode.currentIndex() == 1
        self.slider.setEnabled(swipe and self.mode.isEnabled())
        self.canvas.swipe = swipe and self.mode.isEnabled()
        self.canvas.split = self.slider.value() / 100
        self.canvas.update()

    def preview(self):
        a, b = self.input_a.text().strip(), self.input_b.text().strip()
        if not a:
            self.status.setText(
                t("请填写文件 A 的远端路径。", "Enter a remote path for A.")
            )
            return
        transport, python = self.transport, self.preview_python.currentData()
        self.image_tools.hide()
        self.caption.clear()
        self.viewer.setCurrentWidget(self.no_preview)
        self.text.clear()
        self.canvas.load([])

        def worker(stop):
            if posixpath.splitext(a)[1].lower() in RASTERS:
                return [read_image(transport, path, stop) for path in [a, b] if path]
            result = query(
                transport, {"op": "preview", "path": a}, stop, interpreter=python
            )
            if isinstance(result["data"], dict) and result["data"].get("points"):
                return [projection(result["data"]["points"])]
            return result

        def show(data):
            if isinstance(data, list):
                self.canvas.load(data)
                self.viewer.setCurrentWidget(self.canvas)
                self.image_tools.show()
                self.mode.setEnabled(len(data) == 2)
                self.compare_mode()
                detail = " · ".join(
                    f"{name} {img.width()} × {img.height()}"
                    for name, img in zip(("A", "B"), data)
                )
                if posixpath.splitext(a)[1].lower() not in RASTERS:
                    detail = t(
                        "XY 投影 · 颜色表示 Z 高度 · 最多 4096 点",
                        "XY projection · colour shows Z · up to 4,096 points",
                    )
                self.caption.setText(
                    detail
                    + "    "
                    + t(
                        "滚轮局部缩放，拖动平移。",
                        "Zoom around the cursor and drag to pan.",
                    )
                )
            else:
                self.viewer.setCurrentWidget(self.text)
                content = data["data"]
                if isinstance(content, dict) and "text" in content:
                    text = content["text"]
                    if content.get("truncated"):
                        text += "\n…"
                else:
                    text = json.dumps(content, ensure_ascii=False, indent=2)[:131072]
                self.text.setPlainText(text)
                self.caption.setText(
                    data["name"]
                    + "    ·    "
                    + fmt_size(data["size"])
                    + "    ·    "
                    + t("仅显示结构或有限样本。", "Metadata or bounded sample only.")
                )

        self.run(worker, show)

    def export_png(self):
        path, _ = QFileDialog.getSaveFileName(
            self,
            t("导出当前视图", "Export current view"),
            "comparison.png",
            "PNG (*.png)",
        )
        if path:
            image = self.canvas.grab().toImage()

            def save(stop):
                if not image.save(path, "PNG"):
                    raise OSError(t("图像导出失败。", "Image export failed."))

            self.run(save, lambda result: self.status.setText(path), local=True)

    def rank_page(self):
        box = self.tabs.page("分布式训练", "network")
        body = card(box, stretch=1)
        bar = heading(body, tr("分布式进程"), "network")
        self.rank_count = marker(bar, "0")
        bar.addStretch()
        button(
            bar,
            tr("检查进程"),
            lambda: self.rpc({"op": "ranks"}, self.show_ranks),
            "primary",
            "refresh",
        )
        self.ranks = table(
            body,
            ["Master", "PID", "Rank", "Local", "World", "GPU", "Slurm"],
            "network",
            tr("尚未检查分布式进程"),
            tr("点击检查进程，查看各个 Rank 所在的 GPU 和训练组"),
        )
        for col in range(1, 7):
            self.ranks.setColumnWidth(col, 73 if col < 5 else 83)
        label(
            body,
            tr("仅读取当前 SSH 用户的进程。GPU 列来自 CUDA_VISIBLE_DEVICES。"),
            12,
            GRAY,
            wrap=True,
        )

    def show_ranks(self, rows):
        self.ranks.clear()
        self.rank_count.setText(str(len(rows)))
        self.ranks.empty.title.setText(tr("当前用户没有分布式训练进程"))
        for item in rows:
            fields = [
                item.get("MASTER_ADDR", "—") + ":" + item.get("MASTER_PORT", "—"),
                str(item["pid"]),
                item.get("RANK", item.get("SLURM_PROCID", "—")),
                item.get("LOCAL_RANK", "—"),
                item.get("WORLD_SIZE", "—"),
                item.get("CUDA_VISIBLE_DEVICES", "—"),
                item.get("SLURM_JOB_ID", "—"),
            ]
            self.ranks.addTopLevelItem(QTreeWidgetItem(fields))
        self.status.setText(
            t("远端检测到 {0} 个进程", "Detected {0} remote processes").format(
                len(rows)
            )
        )
