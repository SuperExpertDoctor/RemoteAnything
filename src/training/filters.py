"""The live experiment and tag pickers stay mounted while charts change."""

from html import escape
from pathlib import Path

from PySide6.QtCore import QRect, QSignalBlocker, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import (
    QFrame,
    QLineEdit,
    QStyle,
    QStyledItemDelegate,
    QStyleOptionViewItem,
    QTreeWidget,
    QTreeWidgetItem,
)

from i18n import tr
from visual import BLUE, GRAY, INK, TEAL, button, frame, icon, label, layout, line, tone

from . import controls
from .notebook import native


def check_style(kind):
    check = (Path(__file__).resolve().parent.parent / "assets/check.svg").as_posix()
    return f"""
        {kind}::indicator {{ width: 14px; height: 14px; border: 1px solid #A3B2CB; border-radius: 4px; }}
        {kind}::indicator:hover {{ border-color: {tone(BLUE)}; }}
        {kind}::indicator:checked {{ background: {BLUE}; border-color: {BLUE}; image: url("{check}"); }}
    """


BRANCH = Qt.UserRole + 1
COUNT = Qt.UserRole + 2
MORE = Qt.UserRole + 3
LEAF_BATCH = 128


class BranchDelegate(QStyledItemDelegate):
    """Paint a compact count for runs and branches. Leaves keep the full row."""

    def paint(self, painter, option, index):
        count = index.data(COUNT)
        if count is None:
            super().paint(painter, option, index)
            return
        value = str(count)
        width = max(23, option.fontMetrics.horizontalAdvance(value) + 10)
        rect = option.rect
        copy = QStyleOptionViewItem(option)
        if rect.width() < 80:
            super().paint(painter, option, index)
            return
        copy.rect = rect.adjusted(0, 0, -width - 4, 0)
        super().paint(painter, copy, index)
        painter.save()
        pill = QRect(rect.right() - width - 2, rect.center().y() - 9, width, 19)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(118, 144, 188, 30))
        painter.drawRoundedRect(pill, 6, 6)
        painter.setPen(QColor(tone(GRAY)))
        font = option.font
        font.setBold(False)
        font.setPixelSize(11)
        painter.setFont(font)
        painter.drawText(pill, Qt.AlignCenter, value)
        painter.restore()


class MetricTree(QTreeWidget):
    """Separate tree navigation, checkbox toggles and metric selection."""

    requested = Signal(object)

    def name_at(self, point):
        item = self.itemAt(point)
        if not item or not self.visualItemRect(item).contains(point):
            return None
        if item.data(0, BRANCH) is not None:
            return item
        option = QStyleOptionViewItem()
        self.initViewItemOption(option)
        idx = self.indexFromItem(item)
        self.itemDelegate().initStyleOption(option, idx)
        option.rect = self.visualRect(idx)
        check = self.style().subElementRect(
            QStyle.SE_ItemViewItemCheckIndicator, option, self
        )
        return None if check.contains(point) else item

    def mousePressEvent(self, event):
        self._pressed = None
        if event.button() == Qt.LeftButton:
            self._pressed = self.name_at(event.position().toPoint())
        super().mousePressEvent(event)

    def mouseDoubleClickEvent(self, event):
        # A second click on a checkbox must never open the run style editor.
        if event.button() == Qt.LeftButton and not self.name_at(
            event.position().toPoint()
        ):
            event.accept()
            return
        super().mouseDoubleClickEvent(event)

    def mouseReleaseEvent(self, event):
        item = getattr(self, "_pressed", None)
        self._pressed = None
        super().mouseReleaseEvent(event)
        if item is not None and self.itemAt(event.position().toPoint()) is item:
            self.requested.emit(item)

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key_Enter, Qt.Key_Return) and self.currentItem():
            self.requested.emit(self.currentItem())
            event.accept()
            return
        super().keyPressEvent(event)


def tree(title, cls=QTreeWidget):
    widget = cls()
    widget.setAccessibleName(tr(title))
    widget.setHeaderHidden(True)
    widget.setUniformRowHeights(True)
    widget.setIndentation(15)
    widget.setVerticalScrollMode(QTreeWidget.ScrollPerPixel)
    widget.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
    widget.setStyleSheet(
        f"""
        QTreeWidget {{ border: none; background: transparent; selection-background-color: transparent; show-decoration-selected: 0; }}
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
        self.setFixedWidth(studio.filter_width())
        side = layout(self, True, (12, 11, 12, 10), 6)
        self.sections = {}
        self.section_state = src.filters.get("sections", {}).copy()
        self.studio = studio
        from .instances import key as directory_key

        manager = studio.manager
        dirs = [(n, j) for n, j in manager.jobs if native(j)]
        if len(dirs) > 1:
            count = self.section_header(side, "日志目录", "folders")
            count.setText(f"{len(studio.sources)} / {len(dirs)}")
            self.folders = tree("日志目录")
            self.folders.setRootIsDecorated(False)
            self.folders.setFixedHeight(30 * min(3, len(dirs)) + 2)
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
                    0,
                    Qt.Checked
                    if directory_key(n, j) in manager.picked
                    else Qt.Unchecked,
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
        self.run_count = self.section_header(side, "实验", "runs")
        self.runs = tree("实验", MetricTree)
        self.runs.setRootIsDecorated(False)
        self.runs.setTextElideMode(Qt.ElideMiddle)
        self.runs.setItemDelegate(BranchDelegate(self.runs))
        self.runs.setExpandsOnDoubleClick(False)
        run_tip = tr("单击查看全部指标，双击编辑实验样式")
        self.runs.setAccessibleDescription(run_tip)
        runs = src.runs
        self.run_rows = min(3 if len(dirs) > 1 else 4, len(runs))
        self.run_items = {}
        for i, run in enumerate(runs):
            name = src.job.board.name if run == "." else run
            item = QTreeWidgetItem(
                self.runs, [src.config.get("aliases", {}).get(run, name)]
            )
            item.setData(0, Qt.UserRole, run)
            count = len(studio.matching_kind(src, src.tags_by_run[run]))
            item.setData(0, COUNT, count)
            item.setData(
                0, Qt.AccessibleDescriptionRole, f"{run} · {count} · {run_tip}"
            )
            item.setToolTip(0, f"<b>{escape(name)}</b><br>{escape(run_tip)}")
            item.setIcon(0, icon("dot", studio.color(src, run, i)))
            self.run_items[run] = item
        side.addWidget(self.runs)
        self.run_hint = label(side, tr("点名称看全部，勾选叠加曲线"), 11, GRAY)
        self.shared = button(
            side,
            "",
            lambda: studio.select_all_metrics(shared=self.shared.isChecked()),
            "link",
            "filter",
            tr("共有指标"),
        )
        self.shared.setCheckable(True)
        self.shared.setStyleSheet(
            "QPushButton#link{min-height:24px;padding:0 4px;font-size:12px;}"
            "QPushButton#link:checked{background:rgba(77,110,230,0.14);font-weight:600;}"
        )
        line(side)
        self.tag_count = heading(side, "显示指标", "chart")
        self.search = QLineEdit()
        self.search.setPlaceholderText(tr("搜索名称或 Tag"))
        self.search.setStyleSheet("font-size:12px;padding-left:4px;")
        self.search.setAccessibleName(self.search.placeholderText())
        self.search.setClearButtonEnabled(True)
        self.search.addAction(icon("search", GRAY), QLineEdit.LeadingPosition)
        side.addWidget(self.search)
        self.tags = tree("显示指标", MetricTree)
        self.build_index(studio, src)
        self.empty = label(side, tr("没有匹配的指标"), 13, GRAY)
        side.addWidget(self.tags, 1)
        actions = frame(side, gap=4)
        self.select_all = button(
            actions,
            tr("全选指标"),
            studio.select_all_metrics,
            "link",
            "tasks",
            tr("选中实验的全部指标，缺失的曲线不显示"),
        )
        self.restore = button(
            actions, tr("恢复筛选"), studio.restore_metrics, "link", "refresh"
        )
        self.select_all.setStyleSheet(
            "QPushButton#link{min-height:28px;padding:0 4px;font-size:12px;"
            "font-weight:600;background:rgba(77,110,230,0.11);}"
            "QPushButton#link:hover{background:rgba(77,110,230,0.20);}"
        )
        self.select_all.setToolTip(self.select_all.accessibleName())
        self.restore.setStyleSheet(
            "QPushButton#link{min-height:28px;padding:0 4px;font-size:12px;}"
        )
        actions.setStretch(0, 1)
        self.sync(studio, src)
        self.runs.requested.connect(self.open_run)
        self.runs.itemChanged.connect(lambda it, _: studio.toggle_run(it))
        self.runs.itemDoubleClicked.connect(
            lambda it, _: controls.edit_run(studio, it.data(0, Qt.UserRole))
        )
        state = src.filters
        self.query = state.get("query", "")
        self.search.setText(self.query)
        self.search.textChanged.connect(self.search_changed)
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
            if view is self.tags and state.get("branch") is not None:
                current = self.groups.get(state["branch"])
            if current and not current.isHidden():
                view.setCurrentItem(current)
            if offset := state.get(key + "_offset", 0):
                self.pending_offsets[view] = offset

    def section_header(self, side, title, name):
        row = frame(side, gap=6)
        toggle = button(
            row,
            tr(title),
            lambda: self.toggle_section(name),
            "link",
            "chevronDown",
            tr(title),
        )
        toggle.setStyleSheet(
            "QPushButton#link{min-height:24px;padding:0;text-align:left;font-size:14px;font-weight:600;color:"
            + tone(INK)
            + ";}"
        )
        toggle.setCheckable(True)
        row.setStretch(0, 1)
        self.sections[name] = toggle
        return chip(row, "")

    def toggle_section(self, name):
        self.section_state[name] = self.sections[name].isChecked()
        self.fit_sections()

    def fit_sections(self):
        # Shorten the scrollable run list before hiding its name actions.
        # On very short displays the toolbar still switches directories.
        w = self.studio.w
        height = w.scroll.viewport().height() - (145 if w.window_dense else 159)
        tree_min = 86 if height < 360 else 104
        self.tags.setMinimumHeight(tree_min)
        budget = height - tree_min - 168
        if not self.shared.isHidden():
            budget -= 32
        if "folders" in self.sections:
            budget -= 39
        rows = min(self.run_rows, max(1, (budget - 8) // 30))
        self.runs.setFixedHeight(30 * rows + 2)
        for name in ("runs", "folders"):
            if name not in self.sections:
                continue
            view = getattr(self, name)
            btn = self.sections[name]
            visible = self.section_state.get(name, budget >= view.height() + 6)
            if name == "runs" and not self.run_rows:
                visible = False
            if visible:
                budget -= view.height() + 6
            view.setVisible(visible)
            if name == "runs":
                hint_height = self.run_hint.sizeHint().height() + 6
                show_hint = visible and budget >= hint_height
                self.run_hint.setVisible(show_hint)
                if show_hint:
                    budget -= hint_height
            btn.setChecked(visible)
            btn.setIcon(icon("chevronDown" if visible else "chevronRight", BLUE))

    def showEvent(self, event):
        super().showEvent(event)
        QTimer.singleShot(0, self, self.fit_sections)
        if self.pending_offsets:
            QTimer.singleShot(0, self, self.restore_offsets)

    def restore_offsets(self):
        if self.isVisible():
            for view, offset in self.pending_offsets.items():
                view.verticalScrollBar().setValue(offset)
            self.pending_offsets.clear()

    def restore_tree_position(self, offset):
        if self.delay.isActive():
            self.delay.stop()
            self.match(self.search.text())
        self.pending_offsets[self.tags] = offset
        QTimer.singleShot(0, self, self.restore_offsets)

    def open_run(self, item):
        if self.studio.filters is self:
            self.studio.open_run(item.data(0, Qt.UserRole))

    def remember(self, src):
        if not self.search.text():
            self.folded = self.collapsed()
        src.filters = {
            "query": self.search.text(),
            "sections": self.section_state.copy(),
            "folded": self.folded,
            "known": set(self.groups),
            "search_folded": self.collapsed() if self.query else set(),
        }
        for view, key in ((self.runs, "run"), (self.tags, "tag")):
            src.filters[key + "_offset"] = self.pending_offsets.get(
                view, view.verticalScrollBar().value()
            )
            if view.currentItem():
                src.filters[key] = view.currentItem().data(0, Qt.UserRole)
                if key == "tag":
                    src.filters["branch"] = view.currentItem().data(0, BRANCH)

    def collapsed(self):
        return {
            key
            for key, group in self.groups.items()
            if (key in self.folded if group.isHidden() else not group.isExpanded())
        }

    def build_index(self, studio, src):
        # Index full tag keys once. Child items in folded branches of a large
        # run are only materialised when that branch is first expanded.
        self.groups = {}
        self.tag_items = {}
        self.leaves = {}
        self.search_keys = {}
        self.captions = {}
        self.parents = {}
        self.counts = {}
        scope = studio.metric_scope(src)
        self.available = set(scope.tags)
        self.picked_tags = set(studio.selected_tags(src, scope))
        self.page_tags = set(studio.visible_tags(src))
        self.shown = None
        self.more = {}
        self.materialized = {}
        self.tags.setIndentation(14)
        self.tags.setTextElideMode(Qt.ElideMiddle)
        self.tags.setExpandsOnDoubleClick(False)
        self.tags.setItemDelegate(BranchDelegate(self.tags))
        self.tags.itemExpanded.connect(self.expand_group)
        self.tags.requested.connect(self.open_node)
        self.descendants = {}
        bold = self.tags.font()
        bold.setBold(True)
        for tag in studio.catalog(src):
            # Bound nesting for malformed event data. A very long suffix is
            # kept as one leaf, with the original tag still used for identity.
            parts = tag.strip("/").split("/", 32)
            title = studio.caption(src, tag)
            if title == tag:
                title = parts[-1] or tag
            self.captions[tag] = title
            self.search_keys[tag] = (tag + " " + title).casefold()
            parent = None
            for text in parts[:-1] or [""]:
                path = text if parent is None else parent + "/" + text
                if path not in self.groups:
                    item = QTreeWidgetItem(
                        self.tags if parent is None else self.groups[parent],
                        [text or tr("其他")],
                    )
                    item.setFont(0, bold)
                    item.setData(0, BRANCH, path)
                    item.setData(0, Qt.AccessibleDescriptionRole, path)
                    self.groups[path] = item
                    self.parents[path] = parent
                    self.counts[path] = 0
                self.descendants.setdefault(path, []).append(tag)
                self.counts[path] += 1
                parent = path
            self.leaves.setdefault(parent, []).append(tag)
        for path, item in self.groups.items():
            item.setData(0, COUNT, self.counts[path])
            item.setChildIndicatorPolicy(QTreeWidgetItem.ShowIndicator)
        self.folded = set(src.filters.get("folded", ()))
        if len(self.captions) > 80:
            active = set()
            for path, tags in self.leaves.items():
                if not self.page_tags.isdisjoint(tags):
                    while path is not None:
                        active.add(path)
                        path = self.parents[path]
            self.folded.intersection_update(self.groups)
            self.folded.update(
                self.groups.keys() - active - src.filters.get("known", set())
            )
        self.tags.itemChanged.connect(self.change_tag)
        self.delay = QTimer(self)
        self.delay.setSingleShot(True)
        self.delay.setInterval(90)
        self.delay.timeout.connect(lambda: self.match(self.search.text()))

    def expand_group(self, branch, more=False):
        path = branch.data(0, BRANCH)
        if path is None or path not in self.leaves:
            return
        with QSignalBlocker(self.tags):
            all_tags = self.leaves[path]
            # Small branches can keep hidden leaves mounted while runs change.
            # A full logical selection must not eagerly create thousands of rows.
            matching = (
                all_tags
                if self.shown is None or len(all_tags) <= LEAF_BATCH
                else [t for t in all_tags if t in self.shown]
            )
            limit = self.materialized.get(path, LEAF_BATCH) + (
                LEAF_BATCH if more else 0
            )
            self.materialized[path] = limit
            extra = self.more.get(path)
            if extra:
                branch.takeChild(branch.indexOfChild(extra))
            remaining = 0
            for pos, tag in enumerate(matching):
                if tag in self.tag_items:
                    continue
                if pos >= limit and tag not in self.page_tags:
                    remaining += 1
                    continue
                item = QTreeWidgetItem(branch, [self.captions[tag]])
                item.setData(0, Qt.UserRole, tag)
                item.setData(0, Qt.AccessibleDescriptionRole, tag)
                item.setToolTip(0, f"<span>{escape(tag)}</span>")
                self.tag_items[tag] = item
                self.mark(item, tag in self.picked_tags)
                item.setHidden(self.shown is not None and tag not in self.shown)
            if remaining:
                if extra is None:
                    self.more[path] = extra = QTreeWidgetItem()
                    extra.setData(0, MORE, path)
                    extra.setForeground(0, QColor(tone(BLUE)))
                extra.setText(0, tr("再显示 {0} 项").format(min(remaining, LEAF_BATCH)))
                branch.addChild(extra)
            elif extra:
                self.more.pop(path)

    def open_node(self, item):
        if self.studio.filters is not self:
            return
        more = item.data(0, MORE)
        if more is not None:
            self.expand_group(self.groups[more], more=True)
            return
        path = item.data(0, BRANCH)
        if path is None:
            self.studio.open_metrics([item.data(0, Qt.UserRole)])
            return
        tags = self.descendants[path]
        if self.shown is not None:
            tags = [tag for tag in tags if tag in self.shown]
        item.setExpanded(True)
        self.studio.open_metrics(tags, path)

    def change_tag(self, item, _):
        tag = item.data(0, Qt.UserRole)
        if tag is None or self.studio.filters is not self:
            return
        selected = item.checkState(0) == Qt.Checked
        if selected:
            self.picked_tags.add(tag)
        else:
            self.picked_tags.discard(tag)
        with QSignalBlocker(self.tags):
            self.mark(item, selected)
        self.studio.toggle_tag(tag, selected)

    def search_changed(self, text):
        if text and len(self.captions) > 256:
            self.delay.start()
        else:
            self.delay.stop()
            self.match(text)

    def match(self, query):
        if query and not self.query:
            self.folded = self.collapsed()
        self.query = query
        needle = query.casefold().strip()
        shown = None
        if needle:
            shown = {t for t in self.available if needle in self.search_keys[t]}
        elif len(self.available) < len(self.captions):
            shown = self.available
        changed = (
            self.tag_items.keys()
            if self.shown is None or shown is None
            else self.shown ^ shown
        )
        self.shown = shown
        counts = {}
        # Expand a bounded preview for a broad query. A narrow query can
        # still reach a late leaf directly, even in a single huge namespace.
        preview = None
        if needle and shown is not None and len(shown) > LEAF_BATCH:
            preview = set()
            remaining = LEAF_BATCH
            for path, tags in self.leaves.items():
                count = sum(tag in shown for tag in tags)
                if count:
                    remaining -= count
                    while path is not None:
                        preview.add(path)
                        path = self.parents[path]
                if remaining <= 0:
                    break
        with QSignalBlocker(self.tags):
            for tag in changed:
                item = self.tag_items.get(tag)
                if item is not None:
                    item.setHidden(shown is not None and tag not in shown)
            # Accumulate from children, so parent visibility is independent of
            # the previous filter and sibling order.
            for path, group in reversed(self.groups.items()):
                if shown is None:
                    total = self.counts[path]
                else:
                    total = counts.get(path, 0) + sum(
                        tag in shown for tag in self.leaves.get(path, ())
                    )
                    parent = self.parents[path]
                    counts[parent] = counts.get(parent, 0) + total
                group.setHidden(not total)
                group.setData(0, COUNT, total)
                expanded = bool(total) and (
                    (preview is None or path in preview)
                    if needle
                    else path not in self.folded
                )
                if expanded:
                    self.expand_group(group)
                group.setExpanded(expanded)
        self.empty.setText(
            tr("没有匹配的指标") if self.available else tr("所选实验没有此指标")
        )
        self.empty.setVisible(not (self.captions if shown is None else shown))

    @staticmethod
    def mark(item, selected):
        item.setCheckState(0, Qt.Checked if selected else Qt.Unchecked)
        item.setForeground(0, QColor(tone(BLUE if selected else INK)))

    def sync(self, studio, src, scope=None):
        scope = scope or studio.metric_scope(src)
        runs = set(studio.chosen(src))
        self.run_count.setText(f"{len(runs)} / {len(self.run_items)}")
        with QSignalBlocker(self.runs):
            for run, item in self.run_items.items():
                self.mark(item, run in runs)
        self.shared.setVisible(scope.run_count > 1)
        self.fit_sections()
        self.shared.setText(tr("仅看共有 · {0}").format(len(scope.shared)))
        self.shared.setEnabled(bool(scope.shared))
        self.shared.setChecked(src.metric_mode == "shared")
        self.shared.setToolTip(
            tr("共有指标") if scope.shared else tr("所选实验没有共有指标")
        )
        self.select_all.setEnabled(bool(scope.tags))
        self.restore.setEnabled(src.previous_metrics is not None)
        picked = set(studio.selected_tags(src, scope))
        self.page_tags = set(studio.visible_tags(src))
        self.tag_count.setText(f"{len(picked)} / {len(scope.tags)}")
        with QSignalBlocker(self.tags):
            for tag in self.picked_tags ^ picked:
                if tag in self.tag_items:
                    self.mark(self.tag_items[tag], tag in picked)
        self.picked_tags = picked
        available = set(scope.tags)
        if available != self.available:
            # A fresh reader snapshot can arrive before its queued redraw.
            if not available.issubset(self.captions):
                studio.w.dirty = True
                return
            self.available = available
            offset = self.tags.verticalScrollBar().value()
            if not self.query:
                self.folded = self.collapsed()
            folded = self.collapsed() if self.query else set()
            self.match(self.search.text())
            for path in folded:
                self.groups[path].setExpanded(False)
            self.restore_tree_position(offset)
