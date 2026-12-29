"""Step-linked TensorBoard text cards and detailed, read-only field comparison."""

import csv
from PySide6.QtCore import QSignalBlocker, QTimer, Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFrame,
    QHeaderView,
    QLineEdit,
    QPlainTextEdit,
    QTreeWidget,
    QTreeWidgetItem,
)
from adaptive import details
from i18n import tr
from visual import BLUE, GRAY, TEAL, button, frame, label, layout, tone
from .export import safe
from .text_data import compare, parse, plain


class TextView(QFrame):
    def __init__(self, studio, src, tag, title, compact=False):
        super().__init__()
        self.studio, self.src, self.tag, self.compact = studio, src, tag, compact
        self.samples = []
        self.signature = None
        self.documents = []
        self.loaded = {}
        self.pending = False
        self.closed_groups = set()
        self.data = []
        self.mode = QComboBox()
        self.mode.setObjectName("textMode")
        self.mode.setAccessibleName(tr("文本展示方式"))
        for key, name in (("auto", "自动展示"), ("table", "表格"), ("raw", "原文")):
            self.mode.addItem(tr(name), key)
        self.mode.setCurrentIndex(
            max(0, self.mode.findData(src.preview_mode.get(("text", tag), "auto")))
        )
        self.mode.currentIndexChanged.connect(self.change_mode)
        title.addWidget(self.mode)
        box = layout(self, True, 0, 5 if compact else 10)
        bar = frame(box, gap=6)
        self.status = label(bar, "", 11 if compact else 13, TEAL, 550, 1)
        self.pick = QComboBox()
        self.pick.setObjectName("textRun")
        self.pick.setMinimumContentsLength(5)
        self.pick.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.pick.setAccessibleName(tr("实验记录"))
        self.pick.currentIndexChanged.connect(self.render)
        bar.addWidget(self.pick, 1)
        self.diff = QCheckBox(tr("仅看差异"))
        self.diff.setObjectName("textDiff")
        self.diff.toggled.connect(self.render)
        bar.addWidget(self.diff)
        self.fetch = button(bar, tr("读取完整记录"), self.read_more, "link")
        self.fetch.hide()
        if not compact:
            tools = frame(box)
            self.search = QLineEdit()
            self.search.setClearButtonEnabled(True)
            self.search.setMaxLength(128)
            self.search.setPlaceholderText(tr("搜索字段或值"))
            tools.addWidget(self.search, 1)
            self.copy = button(tools, tr("复制原文"), self.copy_raw, "link", "copy")
            self.export = button(tools, tr("导出 CSV"), self.save, "link", "folder")
        self.tip = label(box, "", 12, GRAY, wrap=True)
        self.tip.hide()
        self.tree = t = QTreeWidget()
        t.setObjectName("textTable")
        t.setUniformRowHeights(True)
        t.setIndentation(14 if compact else 18)
        t.setAlternatingRowColors(True)
        t.setSelectionMode(QAbstractItemView.ExtendedSelection)
        t.setHorizontalScrollMode(QAbstractItemView.ScrollPerPixel)
        t.setStyleSheet(
            "QTreeWidget::item {height:" + ("24" if compact else "31") + "px;}"
        )
        t.itemCollapsed.connect(lambda it: self.fold(it, True))
        t.itemExpanded.connect(lambda it: self.fold(it, False))
        t.itemDoubleClicked.connect(self.inspect_value)
        box.addWidget(t, 1)
        self.raw = QPlainTextEdit()
        self.raw.setObjectName("textOriginal")
        self.raw.setReadOnly(True)
        self.raw.setMinimumWidth(60)
        box.addWidget(self.raw, 1)
        self.raw.hide()
        self.draw_timer = QTimer(self)
        self.draw_timer.setSingleShot(True)
        self.draw_timer.timeout.connect(self.render)
        self.parse_timer = QTimer(self)
        self.parse_timer.setSingleShot(True)
        self.parse_timer.timeout.connect(self.rebuild)
        if not compact:
            self.search.textChanged.connect(lambda: self.draw_timer.start(120))
        studio.media.changed.connect(self.on_media)

    def change_mode(self):
        self.src.preview_mode[("text", self.tag)] = self.mode.currentData()
        self.render()

    def fold(self, it, closed):
        key = it.data(0, Qt.UserRole)
        if key:
            if closed and len(self.closed_groups) < 128:
                self.closed_groups.add(tuple(key))
            else:
                self.closed_groups.discard(tuple(key))

    def set_records(self, rows):
        sig = tuple(
            (name, run, id(src), id(p[2]) if p else None, p[0] if p else None)
            for name, _, src, run, p in rows
        )
        if sig == self.signature:
            return
        self.signature = sig
        self.samples = [(name, src, p) for name, _, src, _, p in rows if p]
        self.loaded.clear()
        self.pending = False
        self.documents.clear()
        # Coalesce rapid Step changes without starving readers during playback.
        # Clear an expired record immediately, even when the page is hidden.
        if self.samples and self.isVisible():
            if not self.parse_timer.isActive():
                self.parse_timer.start(55)
        else:
            self.parse_timer.stop()
            self.rebuild()

    def rebuild(self):
        self.documents = [
            parse(self.loaded.get(i, p[2]["payload"]))
            for i, (_, _, p) in enumerate(self.samples)
        ]
        selected = self.pick.currentIndex()
        with QSignalBlocker(self.pick):
            self.pick.clear()
            for name, _, p in self.samples:
                self.pick.addItem(f"{name}  ·  Step {p[0]}")
            if self.samples:
                self.pick.setCurrentIndex(min(len(self.samples) - 1, max(0, selected)))
        self.render()

    def read_more(self):
        self.pending = True
        self.fetch.setEnabled(False)
        self.fetch.setText(tr("读取中…"))
        self.on_media()

    def on_media(self):
        if not self.pending:
            return
        waiting = False
        failed = False
        for i, (_, src, p) in enumerate(self.samples):
            value = p[2]["payload"]
            if (
                i in self.loaded
                or value.get("format") != "utf8"
                or not value.get("partial")
            ):
                continue
            if (
                (not getattr(self.studio.media,"local_reader",None) and not src.node.active)
                or src.cancel.is_set()
                or src.node.generation != src.generation
            ):
                failed = True
                continue
            loc = {
                k: value[k]
                for k in ("file", "crc", "index", "bytes", "format", "slot", "offset")
            }
            found = self.studio.media.find(src, loc, priority=True)
            if found is None:
                waiting = True
            elif found.error:
                failed = True
            else:
                self.loaded[i] = {
                    "text": found.raw.decode("utf8", "replace"),
                    "partial": False,
                }
        if not waiting:
            self.pending = False
            self.rebuild()
            if failed:
                self.tip.setText(tr("读取失败或记录已变化，请刷新日志。"))
                self.tip.show()

    def render(self):
        if self.parse_timer.isActive():
            return
        docs = self.documents
        mode = self.mode.currentData()
        idx = max(0, self.pick.currentIndex())
        item = docs[idx] if docs and idx < len(docs) else None
        field_view = mode != "raw" and bool(docs) and all(d.fields for d in docs)
        fields = compare(docs) if field_view else None
        multi = bool(fields and len(docs) > 1)
        self.diff.setVisible(multi)
        self.pick.setVisible(len(docs) > 1 and not multi)
        as_table = bool(
            item and mode != "raw" and (fields or item.fields or item.headers)
        )
        self.raw.setVisible(not as_table)
        self.tree.setVisible(as_table)
        self.fetch.setVisible(
            any(
                i not in self.loaded and p[2]["payload"].get("format") == "utf8"
                for i, (_, _, p) in enumerate(self.samples)
            )
            and not self.compact
        )
        self.fetch.setEnabled(not self.pending)
        self.fetch.setText(tr("读取中…" if self.pending else "读取完整记录"))
        if not self.compact:
            self.copy.setEnabled(bool(docs))
            self.export.setEnabled(as_table)
            self.search.setEnabled(as_table)
        self.data.clear()
        self.tree.clear()
        self.raw.clear()
        self.tip.hide()
        if not item:
            self.status.setText(tr("该步暂无记录"))
            return
        if not as_table:
            self.raw.setPlainText(item.raw)
            if item.warning or mode == "table":
                self.tip.setText(tr(item.warning or "无法可靠识别表格，保留原文。"))
                self.tip.show()
            self.status.setText(tr(item.kind) + f"  ·  Step {self.samples[idx][2][0]}")
            return
        if item.fields and not fields:
            fields = compare([item])
        if fields:
            if multi:
                headers = [tr("字段")] + [
                    name + " · " + str(p[0]) for name, _, p in self.samples
                ]
            else:
                headers = [tr("字段"), tr("值")]
            diff_count = sum(any(changes) for _, _, changes in fields)
            caption = tr("{0} 个字段").format(len(fields))
            if multi:
                caption += "  ·  " + tr("{0} 处差异").format(diff_count)
            else:
                caption = (
                    tr(item.kind)
                    + "  ·  "
                    + caption
                    + f"  ·  Step {self.samples[idx][2][0]}"
                )
            rows = fields
        else:
            headers = list(item.headers)
            caption = (
                tr(item.kind)
                + "  ·  "
                + tr("{0} 行").format(len(item.rows))
                + f"  ·  Step {self.samples[idx][2][0]}"
            )
            rows = [((), list(map(plain, row)), []) for row in item.rows]
        self.status.setText(caption)
        query = "" if self.compact else self.search.text().casefold().strip()
        self.tree.setColumnCount(len(headers))
        self.tree.setHeaderLabels(headers)
        self.tree.setRootIsDecorated(bool(fields and any(len(r[0]) > 1 for r in rows)))
        self.tree.header().setStretchLastSection(False)
        self.tree.header().setMinimumSectionSize(76 if self.compact else 115)
        self.tree.header().setSectionResizeMode(
            QHeaderView.Stretch if len(headers) <= 3 else QHeaderView.Interactive
        )
        if len(headers) > 3:
            for i in range(len(headers)):
                self.tree.setColumnWidth(i, 148 if self.compact else 200)
        groups = {}
        self.data.append(headers)
        with QSignalBlocker(self.tree):
            for path, values, changes in rows:
                if multi and self.diff.isChecked() and not any(changes):
                    continue
                if query and not any(
                    query in val.casefold() for val in [*path, *values]
                ):
                    continue
                parent = self.tree.invisibleRootItem()
                for j, k in enumerate(path[:-1]):
                    prefix = path[: j + 1]
                    if prefix not in groups:
                        group = groups[prefix] = QTreeWidgetItem(parent, [k])
                        group.setData(0, Qt.UserRole, list(prefix))
                        group.setForeground(0, QColor(tone(BLUE)))
                        group.setExpanded(
                            bool(query) or prefix not in self.closed_groups
                        )
                    parent = groups[prefix]
                displayed = [path[-1], *values] if path else values
                child = QTreeWidgetItem(
                    parent, [v.replace("\n", "  ↵  ")[:512] for v in displayed]
                )
                child.setData(0, Qt.UserRole + 1, len(self.data))
                self.data.append([" / ".join(path), *values] if path else values)
                for i, changed in enumerate(changes, 1):
                    if changed:
                        child.setForeground(i, QColor(tone(BLUE)))
                        child.setBackground(i, QColor(80, 128, 244, 27))
        if len(self.data) == 1:
            self.tip.setText(tr("没有匹配的字段" if query else "所选实验的字段一致"))
            self.tip.show()
        elif multi and not self.compact:
            self.tip.setText(tr("按字段路径对齐，蓝色表示与第一个实验不同。"))
            self.tip.show()

    def copy_raw(self):
        if self.documents:
            if self.pick.isHidden() and len(self.documents) > 1:
                value = "\n\n".join(
                    self.pick.itemText(i) + "\n" + d.raw
                    for i, d in enumerate(self.documents)
                )
            else:
                value = self.documents[max(0, self.pick.currentIndex())].raw
            QApplication.clipboard().setText(value)

    def inspect_value(self, item, column):
        idx = item.data(0, Qt.UserRole + 1)
        if idx and idx < len(self.data):
            details(self, self.data[0][column], self.data[idx][column])

    def save(self):
        if len(self.data) < 2:
            return
        rows = list(self.data)
        path, _ = QFileDialog.getSaveFileName(
            self, tr("导出 CSV"), "text.csv", "CSV (*.csv)"
        )
        if path:
            try:
                with open(path, "w", encoding="utf-8-sig", newline="") as stream:
                    csv.writer(stream).writerows([safe(v) for v in row] for row in rows)
            except OSError as e:
                details(self, tr("导出失败"), str(e))
