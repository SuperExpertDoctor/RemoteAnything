"""The live experiment and tag pickers stay mounted while charts change."""

from pathlib import Path

from PySide6.QtCore import QSignalBlocker, Qt, QTimer
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QFrame, QLineEdit, QTreeWidget, QTreeWidgetItem

from i18n import tr
from visual import BLUE, GRAY, INK, TEAL, frame, icon, label, layout, line, tone

from . import controls


def check_style(kind):
    check = (Path(__file__).resolve().parent.parent / "assets/check.svg").as_posix()
    return f"""
        {kind}::indicator {{ width: 14px; height: 14px; border: 1px solid #A3B2CB; border-radius: 4px; }}
        {kind}::indicator:hover {{ border-color: {tone(BLUE)}; }}
        {kind}::indicator:checked {{ background: {BLUE}; border-color: {BLUE}; image: url("{check}"); }}
    """


def tree(title):
    widget = QTreeWidget()
    widget.setAccessibleName(tr(title))
    widget.setHeaderHidden(True)
    widget.setUniformRowHeights(True)
    widget.setIndentation(15)
    widget.setVerticalScrollMode(QTreeWidget.ScrollPerPixel)
    widget.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
    widget.setStyleSheet(
        f"""
        QTreeWidget {{ border: none; background: transparent; }}
        QTreeWidget::item {{ height: 30px; padding: 0 3px; border-radius: 5px; }}
        QTreeWidget::item:hover, QTreeWidget::item:selected {{
            background: rgba(82,115,222,0.10); color: {tone(INK)};
        }}
        QTreeWidget::item:selected:active {{ background: rgba(82,115,222,0.18); }}
        """
        + check_style("QTreeWidget")
    )
    return widget


def chip(row, text, teal=False):
    color = tone(TEAL if teal else BLUE)
    bg = "rgba(0,166,139,0.13)" if teal else "rgba(86,119,238,0.12)"
    value = label(row, text)
    value.setStyleSheet(
        f"color:{color};background:{bg};border-radius:6px;font-size:12px;"
        "font-weight:600;padding:3px 9px;"
    )
    value.setFixedHeight(24)
    return value


def heading(side, title, glyph):
    row = frame(side, gap=6)
    label(row, "").setPixmap(icon(glyph, BLUE).pixmap(17, 17))
    label(row, tr(title), 15, INK, 650)
    row.addStretch()
    return chip(row, "")


class Filters(QFrame):
    def __init__(self, studio, src):
        super().__init__()
        self.setObjectName("card")
        self.setFixedWidth(190 if studio.compact else 224)
        side = layout(self, True, (13, 13, 13, 12), 8)
        from .instances import key

        manager = studio.manager
        dirs = [(n, j) for n, j in manager.jobs if j.board.mode == "launch"]
        if len(dirs) > 1:
            count = heading(side, "日志目录", "folder")
            count.setText(f"{len(studio.sources)} / {len(dirs)}")
            self.folders = tree("日志目录")
            self.folders.setRootIsDecorated(False)
            self.folders.setFixedHeight(30 * min(4, len(dirs)) + 2)
            for n, j in dirs:
                item = QTreeWidgetItem(
                    self.folders,
                    [
                        (n.server.name + " / " if not studio.w.filter else "")
                        + j.board.name
                    ],
                )
                item.setIcon(0, icon("dot", studio.palette(manager.jobs.index((n, j)))))
                item.setCheckState(
                    0, Qt.Checked if key(n, j) in manager.picked else Qt.Unchecked
                )
            self.folders.itemChanged.connect(
                lambda item, _: manager.toggle(
                    *dirs[self.folders.indexOfTopLevelItem(item)],
                    item.checkState(0) == Qt.Checked,
                    board=True,
                )
            )
            side.addWidget(self.folders)
            line(side)
        self.run_count = heading(side, "实验", "all")
        self.runs = tree("实验")
        self.runs.setRootIsDecorated(False)
        runs = src.runs
        self.runs.setFixedHeight(30 * min(4, len(runs)) + 2)
        self.run_items = {}
        for i, run in enumerate(runs):
            name = src.job.board.name if run == "." else run
            item = QTreeWidgetItem(
                self.runs, [src.config.get("aliases", {}).get(run, name)]
            )
            item.setData(0, Qt.UserRole, run)
            item.setIcon(0, icon("dot", studio.color(src, run, i)))
            self.run_items[run] = item
        side.addWidget(self.runs)
        line(side)
        self.tag_count = heading(side, "显示指标", "chart")
        self.search = QLineEdit()
        self.search.setPlaceholderText(tr("搜索名称或 Tag"))
        self.search.setStyleSheet("font-size:12px;padding-left:4px;")
        self.search.setAccessibleName(self.search.placeholderText())
        self.search.setClearButtonEnabled(True)
        self.search.addAction(icon("search", GRAY), QLineEdit.LeadingPosition)
        side.addWidget(self.search)
        self.tags = tree("显示指标")
        self.tags.setMinimumHeight(92)
        self.groups = {}
        self.tag_items = {}
        for tag in studio.all_tags(src):
            key = tag.partition("/")[0] if "/" in tag else ""
            group = self.groups.get(key)
            if group is None:
                group = QTreeWidgetItem(self.tags, [key or tr("其他")])
                self.groups[key] = group
                font = group.font(0)
                font.setBold(True)
                group.setFont(0, font)
            caption = studio.caption(src, tag)
            if caption == tag and key:
                caption = tag.partition("/")[2] or tag
            item = QTreeWidgetItem(group, [caption])
            item.setData(0, Qt.UserRole, tag)
            self.tag_items[tag] = item
        self.empty = label(side, tr("没有匹配的指标"), 13, GRAY)
        side.addWidget(self.tags, 1)
        self.sync(studio, src)
        self.runs.itemChanged.connect(lambda it, _: studio.toggle_run(it))
        self.runs.itemDoubleClicked.connect(
            lambda it, _: controls.edit_run(studio, it.data(0, Qt.UserRole))
        )
        self.tags.itemChanged.connect(
            lambda it, _: studio.toggle_tag(
                it.data(0, Qt.UserRole), it.checkState(0) == Qt.Checked
            )
        )
        state = src.filters
        self.folded = set(state.get("folded", ()))
        self.query = state.get("query", "")
        self.search.setText(self.query)
        self.search.textChanged.connect(self.match)
        self.match(self.search.text())
        if self.query:
            for key in state.get("search_folded", ()):
                if key in self.groups:
                    self.groups[key].setExpanded(False)
        self.pending_offsets = {}
        for view, items, key in (
            (self.runs, self.run_items, "run"),
            (self.tags, self.tag_items, "tag"),
        ):
            current = items.get(state.get(key))
            if current and not current.isHidden():
                view.setCurrentItem(current)
            if offset := state.get(key + "_offset", 0):
                self.pending_offsets[view] = offset

    def showEvent(self, event):
        super().showEvent(event)
        if self.pending_offsets:
            QTimer.singleShot(0, self, self.restore_offsets)

    def restore_offsets(self):
        if self.isVisible():
            for view, offset in self.pending_offsets.items():
                view.verticalScrollBar().setValue(offset)
            self.pending_offsets.clear()

    def remember(self, src):
        if not self.search.text():
            self.folded = self.collapsed()
        src.filters = {
            "query": self.search.text(),
            "folded": self.folded,
            "search_folded": self.collapsed() if self.query else set(),
        }
        for view, key in ((self.runs, "run"), (self.tags, "tag")):
            src.filters[key + "_offset"] = self.pending_offsets.get(
                view, view.verticalScrollBar().value()
            )
            if view.currentItem():
                src.filters[key] = view.currentItem().data(0, Qt.UserRole)

    def collapsed(self):
        return {key for key, group in self.groups.items() if not group.isExpanded()}

    def match(self, query):
        if query and not self.query:
            self.folded = self.collapsed()
        self.query = query
        needle = query.casefold().strip()
        with QSignalBlocker(self.tags):
            for tag, item in self.tag_items.items():
                item.setHidden(needle not in (item.text(0) + " " + tag).casefold())
            for key, group in self.groups.items():
                group.setHidden(
                    all(group.child(i).isHidden() for i in range(group.childCount()))
                )
                group.setExpanded(bool(query) or key not in self.folded)
        self.empty.setVisible(all(g.isHidden() for g in self.groups.values()))

    def sync(self, studio, src):
        for view, items, picked, count in (
            (self.runs, self.run_items, set(studio.chosen(src)), self.run_count),
            (self.tags, self.tag_items, set(studio.visible_tags(src)), self.tag_count),
        ):
            count.setText(f"{len(picked)} / {len(items)}")
            with QSignalBlocker(view):
                for key, item in items.items():
                    selected = key in picked
                    item.setCheckState(0, Qt.Checked if selected else Qt.Unchecked)
                    item.setForeground(0, QColor(tone(BLUE if selected else INK)))
