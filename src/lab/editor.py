"""Choose runs and bind each experimental series to one chart row."""

from __future__ import annotations

import copy
from collections import Counter

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QDialog,
    QHeaderView,
    QLineEdit,
    QTreeWidget,
    QTreeWidgetItem,
    QWidget,
)
from i18n import tr
from visual import GRAY, INK, BLUE, TEAL, RED, button, frame, label, layout
from .controls import cell, table, tag_combo
from . import views


class Groups(QDialog):
    def __init__(self, parent, entries, selected, title="选择实验"):
        super().__init__(parent)
        self.setWindowTitle(tr(title))
        self.resize(660, 490)
        self.keys = list(selected)
        self.entries = entries
        self.items = {}
        box = layout(self, True, 16, 10)
        header = frame(box)
        label(header, tr(title), 18, INK, 650, 1)
        self.count = label(header, "", 13, BLUE, 600)
        search = QLineEdit()
        search.setPlaceholderText(tr("搜索实验、来源或标签"))
        search.setClearButtonEnabled(True)
        box.addWidget(search)
        self.table = t = table(
            box, [tr("实验名称"), tr("服务器 / SSH"), tr("状态")], heights=54
        )
        t.setColumnWidth(1, 225)
        t.setColumnWidth(2, 104)
        t.setRowCount(len(entries))
        for i, (k, entry) in enumerate(entries.items()):
            item = cell(t, i, 0, entry["name"], bold=True, data=k)
            item.setCheckState(Qt.Checked if k in selected else Qt.Unchecked)
            cell(
                t,
                i,
                1,
                (entry["origin"] or tr("本地导入"))
                + ("\n" + entry["ssh"] if entry.get("ssh") else ""),
                GRAY,
            )
            cell(t, i, 2, tr(entry["state"]), TEAL)
            self.items[k] = item
        search.textChanged.connect(self.filter)
        t.itemChanged.connect(self.update_count)
        foot = frame(box)
        button(foot, tr("清除选择"), self.clear, "link")
        foot.addStretch()
        button(foot, tr("取消"), self.reject)
        self.ok = button(foot, tr("应用"), self.accept, "primary")
        self.update_count()

    def clear(self):
        for item in self.items.values():
            item.setCheckState(Qt.Unchecked)

    def filter(self, text):
        for k, item in self.items.items():
            r = self.entries[k]
            self.table.setRowHidden(
                item.row(),
                text.casefold()
                not in " ".join(
                    r.get(f, "")
                    for f in ("name", "origin", "project", "path", "ssh", "tags")
                ).casefold(),
            )

    def update_count(self):
        self.keys = [k for k, v in self.items.items() if v.checkState() == Qt.Checked]
        self.count.setText(
            tr("已选 {0} / {1} 组").format(len(self.keys), views.MAX_GROUPS)
        )
        self.ok.setEnabled(0 < len(self.keys) <= views.MAX_GROUPS)


class Runs(QDialog):
    def __init__(self, parent, groups, view):
        super().__init__(parent)
        self.setWindowTitle(tr("选择运行"))
        self.resize(640, 500)
        box = layout(self, True, 16, 10)
        row = frame(box)
        label(row, tr("每组独立选择参与统计的运行"), 15, INK, 650, 1)
        self.split = QCheckBox(tr("逐运行对比"))
        self.split.setChecked(view.get("split", False))
        row.addWidget(self.split)
        self.tree = t = QTreeWidget()
        t.setObjectName("profileTable")
        t.setHeaderLabels([tr("实验 / 运行"), "Seed", tr("指标")])
        t.header().setStretchLastSection(False)
        t.header().setSectionResizeMode(0, QHeaderView.Stretch)
        self.picks = {}
        for g in groups:
            branch = QTreeWidgetItem(t, [g.name, "", str(len(g.tags))])
            branch.setFlags(
                branch.flags() | Qt.ItemIsAutoTristate | Qt.ItemIsUserCheckable
            )
            self.picks[g.key] = {}
            active = set(view.get("runs", {}).get(g.key, g.runs))
            for run in g.runs:
                cfg = g.params.get(run, {})
                seed = cfg.get("seed", cfg.get("random_seed", "—"))
                item = QTreeWidgetItem(
                    branch,
                    [run, str(seed), str(sum(1 for r, _ in g.points if r == run))],
                )
                item.setCheckState(0, Qt.Checked if run in active else Qt.Unchecked)
                self.picks[g.key][run] = item
            branch.setExpanded(True)
        box.addWidget(t, 1)
        row = frame(box)
        self.info = label(row, "", 12, GRAY, stretch=1, wrap=True)
        button(row, tr("取消"), self.reject)
        self.ok = button(row, tr("应用"), self.accept, "primary")
        t.itemChanged.connect(self.sync)
        self.split.toggled.connect(self.sync)
        self.sync()

    def sync(self):
        self.selection = {
            k: [r for r, item in picks.items() if item.checkState() == Qt.Checked]
            for k, picks in self.picks.items()
            if picks
        }
        count = sum(map(len, self.selection.values()))
        self.ok.setEnabled(
            count > 0
            and all(self.selection.values())
            and (not self.split.isChecked() or count <= views.MAX_GROUPS)
        )
        self.info.setText(
            tr("逐运行对比最多显示 {0} 条曲线。").format(views.MAX_GROUPS)
            if self.split.isChecked()
            else tr("每个实验至少保留一次运行。")
        )


class MetricEditor(QDialog):
    """Sparse overrides. An empty cell explicitly omits that experiment."""

    def __init__(self, parent, groups, view):
        super().__init__(parent)
        self.groups = list(groups)
        self.view = copy.deepcopy(view)
        self.metrics = self.view["metrics"]
        self.available = {g.key: set(g.tags) for g in self.groups}
        freq = Counter(t for tags in self.available.values() for t in tags)
        self.tags = sorted(freq, key=lambda t: (-freq[t], t))
        screen = parent.window().size()
        self.resize(min(1060, screen.width() - 48), min(540, screen.height() - 64))
        self.setWindowTitle(tr("配置指标组"))
        box = layout(self, True, 16, 12)
        head = frame(box)
        label(head, tr("配置指标组"), 19, INK, 700, 1)
        self.name = QLineEdit(view["name"])
        self.name.setMaxLength(72)
        self.name.setPlaceholderText(tr("视图名称"))
        self.name.setAccessibleName(tr("视图名称"))
        head.addWidget(self.name, 1)
        label(
            box,
            tr(
                "每行生成一张对比图。点击实验列选择它自己的 Tag，留空的实验不参与该图。"
            ),
            13,
            GRAY,
            wrap=True,
        )
        bar = frame(box, "settingGroup", pad=9)
        self.primary = tag_combo(bar, [(t, t) for t in self.tags])
        button(bar, tr("添加指标"), self.add, "", "add")
        button(bar, tr("添加共有指标"), self.add_shared, "link")
        self.count = label(bar, "", 12, BLUE, 600)
        self.map = table(
            box,
            [tr("图表名称")] + [g.name for g in self.groups] + [tr("操作")],
            heights=50,
        )
        self.map.setObjectName("metricMapping")
        self.map.horizontalHeader().setSectionResizeMode(0, QHeaderView.Interactive)
        self.map.setColumnWidth(0, 174)
        for i, _ in enumerate(groups):
            self.map.setColumnWidth(i + 1, 218)
        self.map.setColumnWidth(len(self.groups) + 1, 67)
        self.map.setSelectionBehavior(QAbstractItemView.SelectItems)
        self.map.cellClicked.connect(self.choose_tag)
        self.map.cellActivated.connect(self.choose_tag)
        footer = frame(box)
        self.feedback = label(footer, "", 12, GRAY, stretch=1, wrap=True)
        button(footer, tr("取消"), self.reject)
        self.go = button(footer, tr("应用到视图"), self.apply, "primary", "chart")
        self.refresh()

    def add(self):
        tag = self.primary.currentText()
        if tag not in self.tags:
            self.feedback.setText(tr("请从列表选择已有的 Tag。"))
            return
        if len(self.metrics) >= views.MAX_METRICS:
            return
        m = views.metric(tag, self.groups)
        if any(r["title"] == m["title"] for r in self.metrics):
            m["title"] = tag
        self.metrics.append(m)
        self.refresh()
        self.map.scrollToBottom()

    def add_shared(self):
        existing = {m["tag"] for m in self.metrics}
        for tag in self.tags:
            if len(self.metrics) >= views.MAX_METRICS:
                break
            if tag not in existing and all(
                tag in tags for tags in self.available.values()
            ):
                m = views.metric(tag, self.groups)
                m["title"] = tag
                self.metrics.append(m)
        self.refresh()

    def remove(self, metric):
        self.metrics.remove(metric)
        self.refresh()

    def refresh(self):
        self.resize(
            self.width(),
            min(
                max(390, 246 + 50 * len(self.metrics)),
                max(364, self.parentWidget().window().height() - 64),
            ),
        )
        self.map.clearContents()
        self.map.setRowCount(len(self.metrics))
        self.count.setText(f"{len(self.metrics)} / {views.MAX_METRICS}")
        for i, m in enumerate(self.metrics):
            edit = QLineEdit(m["title"])
            edit.setMaxLength(180)
            edit.setAccessibleName(tr("图表名称"))
            edit.textEdited.connect(lambda txt, m=m: m.update(title=txt))
            self.map.setCellWidget(i, 0, edit)
            for j, g in enumerate(self.groups):
                tag = m["tags"].get(g.key, "")
                if tag:
                    display = (
                        tag
                        if tag in self.available[g.key]
                        else tr("缺失") + " · " + tag
                    )
                    color = views.COLORS[j] if tag in self.available[g.key] else RED
                else:
                    display = tr("未选择")
                    color = GRAY
                cell(self.map, i, j + 1, display, color)
            actions = QWidget()
            button(
                layout(actions, pad=3),
                "",
                lambda m=m: self.remove(m),
                "icon",
                "trash",
                tr("移除"),
                RED,
            )
            self.map.setCellWidget(i, len(self.groups) + 1, actions)
        self.go.setEnabled(bool(self.metrics))
        self.feedback.setText(
            tr("每个视图最多 {0} 项指标，支持配置多个视图。").format(views.MAX_METRICS)
        )

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, "map") and self.groups:
            width = max(172, (self.width() - 300) // len(self.groups))
            for j in range(len(self.groups)):
                self.map.setColumnWidth(j + 1, width)

    def choose_tag(self, r, c):
        if (
            not 1 <= c <= len(self.groups)
            or r >= len(self.metrics)
            or self.map.cellWidget(r, c)
        ):
            return
        g, m = self.groups[c - 1], self.metrics[r]
        tags = self.available[g.key]
        old = m["tags"].get(g.key, "")
        options = [("", tr("不参与此图"))] + [(t, t) for t in sorted(tags)]
        widget = tag_combo(None, options, old)
        widget.setAccessibleName(m["title"] + " · " + g.name)
        widget.setMinimumWidth(110)

        def select(index):
            if not 0 <= index < len(options):
                return
            m["tags"][g.key] = options[index][0]
            self.map.removeCellWidget(r, c)
            value = m["tags"][g.key]
            cell(
                self.map,
                r,
                c,
                (value or tr("未选择")),
                views.COLORS[c - 1] if value else GRAY,
            )

        widget.activated.connect(select)
        self.map.setCellWidget(r, c, widget)
        widget.setFocus()
        widget.lineEdit().selectAll()
        widget.showPopup()

    def apply(self):
        if not self.metrics:
            return
        for m in self.metrics:
            m["title"] = m["title"].strip() or m["tag"]
            if not any(
                m["tags"].get(g.key) in self.available[g.key] for g in self.groups
            ):
                self.feedback.setText(tr("至少为每张图选择一个有效指标。"))
                return
        self.view["name"] = self.name.text().strip()
        if self.view.get("axis") == "metric" and self.view["x"] not in {
            m["id"] for m in self.metrics
        }:
            self.view["axis"] = "step"
        self.accept()
