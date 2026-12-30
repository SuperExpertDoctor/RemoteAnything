"""Model report assembly. Draft edits never replace the active report on cancel."""

from __future__ import annotations

from copy import deepcopy

from PySide6.QtCore import Qt, QSignalBlocker, QTimer
from PySide6.QtWidgets import (
    QDialog,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QAbstractItemView,
    QCheckBox,
    QMenu,
    QInputDialog,
    QMessageBox,
    QPlainTextEdit,
    QTreeWidget,
    QTreeWidgetItem,
)
from i18n import tr
from visual import INK, GRAY, TEAL, RED, button, frame, label, layout, clear
from ..controls import combo, tag_combo
from .model import (
    MAX_COLS,
    MAX_GROUPS,
    MAX_PATHS,
    Column,
    Group,
    Summary,
    Breakdown,
    Report,
    View,
    validate_ratio,
    raw,
    tags,
    Data,
)
from .widgets import StepTable, Trace, Grid

NAMES = {
    "value": "原始数值",
    "pair": "计数 / 总数",
    "percent": "百分比",
    "both": "计数 + 百分比",
}


def fit(dialog, width, height):
    screen = dialog.screen().availableGeometry()
    dialog.resize(
        min(width, max(320, screen.width() - 45)),
        min(height, max(320, screen.height() - 65)),
    )
    dialog.setSizeGripEnabled(True)


def field(box, caption, text="", limit=80):
    row = frame(box)
    label(row, tr(caption), 13, GRAY)
    edit = QLineEdit()
    edit.setText(text)
    edit.setMaxLength(limit)
    edit.setAccessibleName(tr(caption))
    row.addWidget(edit, 1)
    return edit


def tip(box):
    warning = label(box, "", 12, RED, wrap=True)
    warning.setVisible(False)
    return warning


def error(warning, text):
    warning.setText(tr(text))
    warning.setVisible(bool(text))


def selector(box, caption, fields, initial=None):
    row = frame(box)
    label(row, tr(caption), 13, GRAY).setMinimumWidth(70)
    return tag_combo(row, [(k, k) for k in fields], initial or "", caption)


def check_nested(box):
    check = QCheckBox(tr("确认各项来自同一批任务，分子是分母的子集"))
    box.addWidget(check)
    return check


def execute(dialog, attr="result_data"):
    try:
        return (
            getattr(dialog, attr, None) if dialog.exec() == QDialog.Accepted else None
        )
    finally:
        dialog.deleteLater()


class ImportDialog(QDialog):
    def __init__(self, parent):
        super().__init__(parent)
        self.setWindowTitle(tr("粘贴指标数据"))
        box = layout(self, True, 17, 10)
        label(
            box,
            tr("从 Excel 复制表头和数值，或粘贴 CSV、TSV、JSON、JSONL。"),
            14,
            INK,
            600,
            wrap=True,
        )
        self.name = field(box, "模型或运行名称")
        self.scope = field(box, "评估集")
        self.input = QPlainTextEdit()
        self.input.setPlaceholderText(
            "Step\teval/success\teval/total\ttrain/loss\n0\t2\t96\t0.82\n3\t14\t96\t0.31"
        )
        self.input.setLineWrapMode(QPlainTextEdit.NoWrap)
        box.addWidget(self.input, 1)
        label(
            box,
            tr(
                "宽表第一列填 Step。长表使用 run_id、tag、step、value，评估集可用 eval_set 区分。可选 step_label 标注检查点。"
            ),
            12,
            GRAY,
            wrap=True,
        )
        bottom = frame(box)
        bottom.addStretch()
        button(bottom, tr("取消"), self.reject)
        accept = button(bottom, tr("生成报告"), self.submit, "primary", "chart")
        accept.setEnabled(False)
        self.input.textChanged.connect(
            lambda: accept.setEnabled(not self.input.document().isEmpty())
        )
        fit(self, 655, 480)

    def submit(self):
        self.result_data = (
            self.input.toPlainText(),
            self.name.text().strip() or tr("本地模型"),
            self.scope.text().strip() or tr("评估集"),
        )
        self.accept()


class RatioDialog(QDialog):
    def __init__(self, parent, data, step, existing=None):
        super().__init__(parent)
        self.data = data
        self.step = step
        self.setWindowTitle(tr("编辑比率" if existing else "新建比率"))
        self.setMinimumWidth(365)
        box = layout(self, True, 18, 10)
        visible = [k for k in tags(data) if not data.units.get(k)]
        self.name = field(box, "列名", existing.title if existing else "")
        self.a = selector(box, "分子", visible, existing.tag if existing else None)
        self.b = selector(box, "分母", visible, existing.base if existing else None)
        if not existing and len(visible) > 1:
            self.b.setCurrentIndex(1)
        self.tags = set(visible)
        self.mode = combo(
            box,
            [(x, tr(NAMES[x])) for x in ["percent", "both", "pair"]],
            existing.format if existing else "both",
            name="显示格式",
            stretch=0,
        )
        self.feedback = label(box, "", 15, TEAL, 600, wrap=True)
        self.check = check_nested(box)
        self.warning = tip(box)
        for e in (self.a, self.b):
            e.currentTextChanged.connect(self.refresh)
        self.refresh()
        row = frame(box)
        row.addStretch()
        button(row, tr("取消"), self.reject)
        button(row, tr("确定"), self.submit, "primary")
        fit(self, 490, 402)

    def refresh(self):
        self.check.setChecked(False)
        a, b = [
            self.data.lines.get(c.currentText(), {}).get(self.step)
            for c in (self.a, self.b)
        ]
        result = f"{100 * (a / b):.2f}%" if a is not None and b and 0 <= a <= b else "—"
        self.feedback.setText(f"Step {self.step}     {raw(a)} / {raw(b)}     {result}")

    def submit(self):
        a, b = self.a.currentText(), self.b.currentText()
        if a == b or a not in self.tags or b not in self.tags:
            error(self.warning, "比率需要两个不同的计数指标")
            return
        if not self.check.isChecked():
            error(self.warning, "请确认统计范围")
            return
        if not self.name.text().strip():
            error(self.warning, "请填写列名")
            return
        c = Column(a, self.name.text().strip(), b, self.mode.currentData())
        try:
            validate_ratio(self.data, c)
        except ValueError as exc:
            error(self.warning, str(exc))
            return
        self.result_data = c
        self.accept()


class PathDialog(QDialog):
    def __init__(self, parent, data, path=None):
        super().__init__(parent)
        self.data = data
        self.setWindowTitle(tr("成功率拆解"))
        box = layout(self, True, 18, 10)
        label(
            box,
            tr("成功率 = 达到条件的比例 × 达到条件后的成功率"),
            15,
            INK,
            600,
            wrap=True,
        )
        label(
            box,
            tr(
                "仅用于结果逐层包含的计数。可以另建一条路径，以不同的条件拆解同一结果。"
            ),
            12,
            GRAY,
            wrap=True,
        )
        self.name = field(box, "中间条件", path.name if path else "", 48)
        self.name.setPlaceholderText(tr("例如，优质到达"))
        opts = [k for k in tags(data) if not data.units.get(k)]
        self.total = selector(box, "总任务数", opts, path.total if path else None)
        self.stage = selector(box, "达到条件", opts, path.stage if path else None)
        self.success = selector(box, "最终成功", opts, path.success if path else None)
        self.tags = set(opts)
        self.check = check_nested(box)
        for pick in (self.total, self.stage, self.success):
            pick.currentTextChanged.connect(lambda *_: self.check.setChecked(False))
        self.warning = tip(box)
        row = frame(box)
        row.addStretch()
        button(row, tr("取消"), self.reject)
        button(row, tr("确定"), self.submit, "primary")
        fit(self, 540, 445)

    def submit(self):
        chosen = [c.currentText() for c in (self.total, self.stage, self.success)]
        name = self.name.text().strip()
        if len(set(chosen)) != 3 or not self.tags.issuperset(chosen) or not name:
            error(self.warning, "请填写条件名称并选择三个不同的计数指标")
            return
        if not self.check.isChecked():
            error(self.warning, "请确认统计范围")
            return
        branch = Breakdown(*chosen, name)
        try:
            for c in branch.columns():
                validate_ratio(self.data, c)
        except ValueError as exc:
            error(self.warning, str(exc))
            return
        self.result_data = branch
        self.accept()


class SummaryDialog(QDialog):
    def __init__(self, parent, data, report):
        super().__init__(parent)
        self.data = data
        self.paths = deepcopy(report.summary.paths)
        self.setWindowTitle(tr("配置顶部摘要"))
        box = layout(self, True, 14, 12)
        free = frame(box, "card", True, 14, 7)
        label(free, tr("核心指标"), 16, INK, 650)
        label(
            free,
            tr("最多固定三项，可选用原始 Tag 或已组装的比率。"),
            12,
            GRAY,
            wrap=True,
        )
        self.columns = definitions = [None]
        options = [(0, tr("不显示"))]
        for group in report.groups:
            for col in group.columns:
                options.append((len(definitions), group.title + " / " + col.name))
                definitions.append(col)
        picks = report.summary.picks
        for c in [*picks, *(Column(tag) for tag in tags(data))]:
            if c in picks and c in definitions:
                continue
            options.append((len(definitions), c.name))
            definitions.append(c)
        self.selects = []
        for i in range(3):
            self.selects.append(
                combo(
                    free,
                    options,
                    definitions.index(picks[i]) if i < len(picks) else 0,
                    name="核心指标",
                    stretch=0,
                )
            )
        area = frame(box, "card", True, 14, 7, 1)
        row = frame(area)
        label(row, tr("成功率拆解"), 16, INK, 650, 1)
        button(row, tr("新增路径"), self.add, "link", "add")
        self.list = QListWidget()
        self.list.setObjectName("settingsList")
        self.list.setMinimumHeight(76)
        area.addWidget(self.list, 1)
        self.list.itemDoubleClicked.connect(lambda _: self.edit())
        self.draw()
        row = frame(area)
        button(row, tr("编辑"), self.edit, "link", "edit")
        button(row, tr("移除"), self.remove, "link", "trash")
        row.addStretch()
        self.warning = tip(box)
        foot = frame(box)
        foot.addStretch()
        button(foot, tr("取消"), self.reject)
        button(foot, tr("确定"), self.submit, "primary", "save")
        fit(self, 574, 589)

    def draw(self):
        self.list.clear()
        for p in self.paths:
            self.list.addItem(
                p.name + "    ·    " + p.total + "  →  " + p.stage + "  →  " + p.success
            )
        if self.paths:
            self.list.setCurrentRow(0)
        else:
            item = QListWidgetItem(tr("可选。添加一条路径后，报告将展示任务分布。"))
            item.setFlags(Qt.NoItemFlags)
            self.list.addItem(item)

    def add(self):
        if len(self.paths) >= MAX_PATHS:
            error(self.warning, "拆解路径已达上限")
            return
        path = execute(PathDialog(self, self.data))
        if path:
            self.paths.append(path)
            self.draw()
            self.list.setCurrentRow(len(self.paths) - 1)

    def edit(self):
        i = self.list.currentRow()
        if not 0 <= i < len(self.paths):
            return
        path = execute(PathDialog(self, self.data, self.paths[i]))
        if path:
            self.paths[i] = path
            self.draw()
            self.list.setCurrentRow(i)

    def remove(self):
        i = self.list.currentRow()
        if 0 <= i < len(self.paths):
            self.paths.pop(i)
            self.draw()

    def submit(self):
        cols = [self.columns[c.currentData()] for c in self.selects if c.currentData()]
        if not cols and not self.paths:
            error(self.warning, "请至少选择一项核心指标")
            return
        if len({(c.tag, c.base) for c in cols}) != len(cols):
            error(self.warning, "核心指标不能重复")
            return
        if len({p.name for p in self.paths}) != len(self.paths):
            error(self.warning, "请使用不同的计数指标和拆解名称")
            return
        self.result_data = Summary(deepcopy(cols), self.paths)
        self.accept()


class OrderList(QTreeWidget):
    """QTreeWidget can use a remove/insert pair instead of a rowsMoved signal."""

    def dropEvent(self, event):
        super().dropEvent(event)
        if event.isAccepted():
            self.window().moved()


class Editor(QDialog):
    """One list of available source metrics and an ordered group with a live preview."""

    def __init__(self, parent, view, step, index=0, new=False):
        super().__init__(parent)
        self.data = view.data
        self.step = step
        self.original = view
        self.draft = deepcopy(view.report)
        self.index = index
        self.names = tags(self.data)
        self.setWindowTitle(tr("组装指标"))
        outer = layout(self, True, 12, 9)
        bar = frame(outer, "card", False, (12, 7, 10, 7), 6)
        label(bar, tr("指标组"), 14, INK, 650)
        self.tabs = combo(bar, [], callback=self.tab, name="指标组")
        button(bar, tr("添加指标组"), self.create, "link", "add")
        button(bar, tr("顶部摘要"), self.edit_summary, "link", "controls")
        self.more = button(bar, "", self.menu, "icon", "more", tr("管理分组"))
        columns = frame(outer, gap=10, stretch=1)
        pool = frame(columns, "card", True, 11, 8)
        self.pool = pool.parentWidget()
        label(pool, tr("可用指标"), 14, INK, 650)
        self.search = QLineEdit()
        self.search.setPlaceholderText(tr("搜索名称或 Tag"))
        self.search.setClearButtonEnabled(True)
        pool.addWidget(self.search)
        self.available = QListWidget()
        self.available.setObjectName("settingsList")
        self.available.setAlternatingRowColors(False)
        self.available.setMinimumWidth(72)
        self.available.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.available.setTextElideMode(Qt.ElideMiddle)
        self.available.setUniformItemSizes(True)
        pool.addWidget(self.available, 1)
        button(pool, tr("新建比率"), self.ratio, "", "add")
        body = frame(columns, "card", True, 12, 8, 1)
        self.name = field(body, "分组名称")
        tools = frame(body, gap=3)
        self.n = label(tools, "", 13, GRAY, 500, 1)
        self.type = combo(
            tools,
            [(False, tr("表格")), (True, tr("趋势"))],
            False,
            self.change_view,
            name="显示方式",
            width=88,
            stretch=0,
        )
        for icon, caption, hook in [
            ("edit", "编辑列", self.alias),
            ("up", "上移", lambda: self.move(-1)),
            ("down", "下移", lambda: self.move(1)),
            ("trash", "移除列", self.remove),
        ]:
            button(tools, "", hook, "icon", icon, tr(caption)).setFixedWidth(33)
        self.order = OrderList()
        self.order.setRootIsDecorated(False)
        self.order.setHeaderLabels(
            [tr("指标顺序"), f"Step {self.step}", tr("显示格式")]
        )
        self.order.setObjectName("profileTable")
        self.order.setSelectionMode(QAbstractItemView.SingleSelection)
        self.order.setDragDropMode(QAbstractItemView.InternalMove)
        self.order.setDefaultDropAction(Qt.MoveAction)
        self.order.setMinimumWidth(165)
        self.order.setMinimumHeight(83)
        self.order.setTextElideMode(Qt.ElideMiddle)
        self.order.header().setStretchLastSection(False)
        self.order.header().setSectionResizeMode(
            0, self.order.header().ResizeMode.Stretch
        )
        self.order.setColumnWidth(1, 145)
        self.order.setColumnWidth(2, 130)
        self.order.itemDoubleClicked.connect(lambda *_: self.alias())
        body.addWidget(self.order, 1)
        self.caption = label(body, tr("实时预览"), 13, INK, 650)
        self.preview = frame(body, vertical=True, gap=4)
        self.warning = tip(outer)
        footer = frame(outer)
        self.hint = label(
            footer, tr("拖动调整顺序，双击修改列名或格式"), 12, GRAY, stretch=1
        )
        button(footer, tr("取消"), self.reject)
        button(footer, tr("应用到报告"), self.submit, "primary", "save")
        self.name.textChanged.connect(self.title_changed)
        self.available.itemChanged.connect(self.assign)
        self.search.textChanged.connect(self.catalog)
        self.load()
        if new:
            self.create()
        fit(self, 1090, 799)

    @property
    def group(self):
        return self.draft.groups[self.index]

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if not hasattr(self, "pool"):
            return
        self.pool.setFixedWidth(max(146, min(278, self.width() // 4)))
        self.order.setColumnHidden(1, self.width() < 785)
        self.order.setColumnHidden(2, self.width() < 660)
        self.hint.setVisible(self.width() >= 685)
        self.preview.parentWidget().setVisible(self.height() > 545)
        self.caption.setVisible(self.height() > 545)

    def title_changed(self, s):
        self.group.title = s
        self.tabs.setItemText(self.index, s or tr("未命名"))

    def tab(self, index):
        if index is not None:
            self.index = index
            self.load()

    def load(self):
        error(self.warning, "")
        with (
            QSignalBlocker(self.tabs),
            QSignalBlocker(self.name),
            QSignalBlocker(self.search),
        ):
            self.tabs.clear()
            for i, g in enumerate(self.draft.groups):
                self.tabs.addItem(g.title, i)
            self.tabs.setCurrentIndex(self.index)
            self.name.setText(self.group.title)
            self.type.setCurrentIndex(int(self.group.trend))
            self.search.clear()
        self.catalog()
        self.refresh()

    def catalog(self):
        term = self.search.text().strip().casefold()
        checked = {c.tag for c in self.group.columns if not c.base}
        saved = self.available.verticalScrollBar().value()
        with QSignalBlocker(self.available):
            self.available.clear()
            for tag in self.names:
                if term and term not in tag.casefold():
                    continue
                item = QListWidgetItem(tag)
                item.setCheckState(Qt.Checked if tag in checked else Qt.Unchecked)
                self.available.addItem(item)
        self.available.verticalScrollBar().setValue(saved)

    def assign(self, item):
        tag = item.text()
        cols = self.group.columns
        if item.checkState() == Qt.Checked:
            if len(cols) >= MAX_COLS:
                with QSignalBlocker(self.available):
                    item.setCheckState(Qt.Unchecked)
                error(self.warning, "每组最多 12 列")
                return
            if not any(c.tag == tag and not c.base for c in cols):
                cols.append(Column(tag))
        else:
            cols[:] = [c for c in cols if c.tag != tag or c.base]
        self.refresh(len(cols) - 1)

    def menu(self):
        m = QMenu(self)
        for name, k in [("左移分组", -1), ("右移分组", 1)]:
            m.addAction(
                tr(name), lambda checked=False, offset=k: self.shift(offset)
            ).setEnabled(0 <= self.index + k < len(self.draft.groups))
        m.addAction(tr("复制分组"), lambda: self.create(True)).setEnabled(
            len(self.draft.groups) < MAX_GROUPS
        )
        m.addAction(tr("删除分组"), self.drop).setEnabled(len(self.draft.groups) > 1)
        m.exec(self.more.mapToGlobal(self.more.rect().bottomRight()))
        m.deleteLater()

    def shift(self, offset):
        gs = self.draft.groups
        old = self.index
        self.index += offset
        gs.insert(self.index, gs.pop(old))
        self.load()

    def create(self, duplicate=False):
        if len(self.draft.groups) >= MAX_GROUPS:
            error(self.warning, "指标组数量已达上限")
            return
        new = deepcopy(self.group) if duplicate else Group(tr("新指标组"), [])
        prefix = new.title[:71]
        i = 1
        while any(g.title == new.title for g in self.draft.groups):
            i += 1
            new.title = prefix + f" {i}"
        self.draft.groups.append(new)
        self.index = len(self.draft.groups) - 1
        self.load()
        self.name.setFocus()
        self.name.selectAll()

    def drop(self):
        if (
            len(self.draft.groups) > 1
            and QMessageBox.question(
                self, tr("删除分组"), tr("仅移除该分组，保留原始数据。")
            )
            == QMessageBox.Yes
        ):
            self.draft.groups.pop(self.index)
            self.index = max(0, self.index - 1)
            self.load()

    def edit_summary(self):
        summary = execute(SummaryDialog(self, self.data, self.draft))
        if summary:
            self.draft.summary = summary

    def change_view(self, trend):
        self.group.trend = bool(trend)
        self.refresh()

    def ratio(self):
        if len(self.group.columns) >= MAX_COLS:
            error(self.warning, "每组最多 12 列")
            return
        c = execute(RatioDialog(self, self.data, self.step))
        if c:
            self.group.columns.append(c)
            self.refresh(len(self.group.columns) - 1)

    def position(self):
        item = self.order.currentItem()
        return self.order.indexOfTopLevelItem(item) if item else -1

    def move(self, offset):
        cols = self.group.columns
        i = self.position()
        if i >= 0 and 0 <= i + offset < len(cols):
            cols.insert(i + offset, cols.pop(i))
            self.refresh(i + offset)

    def moved(self, *args):
        cols = self.group.columns
        indices = [
            self.order.topLevelItem(i).data(0, Qt.UserRole)
            for i in range(self.order.topLevelItemCount())
        ]
        if sorted(indices) == list(range(len(cols))):
            self.group.columns = [cols[i] for i in indices]
        QTimer.singleShot(0, self, lambda: self.refresh(self.position()))

    def remove(self):
        i = self.position()
        if i >= 0:
            self.group.columns.pop(i)
            self.catalog()
            self.refresh(max(0, i - 1))

    def alias(self):
        i = self.position()
        if i < 0:
            return
        col = self.group.columns[i]
        if col.base:
            changed = execute(RatioDialog(self, self.data, self.step, col))
            if changed:
                self.group.columns[i] = changed
        else:
            name, ok = QInputDialog.getText(
                self, tr("编辑列"), tr("列名"), text=col.name
            )
            if ok:
                col.title = name.strip()[:90]
        self.refresh(i)

    def refresh(self, current=0):
        error(self.warning, "")
        self.order.clear()
        cols = self.group.columns
        self.n.setText(tr("已选") + "   " + str(len(cols)) + " / " + str(MAX_COLS))
        clear(self.preview)
        if not cols:
            label(
                self.preview,
                tr("从左侧勾选指标，或使用两个计数新建比率。"),
                13,
                GRAY,
                wrap=True,
            )
            return
        # A preview touches only a handful of real steps; opening a large archive stays cheap.
        scope = {*self.original.steps[:3], self.original.steps[-1], self.step}
        small = {
            tag: {
                s: self.data.lines[tag][s] for s in scope if s in self.data.lines[tag]
            }
            for col in cols
            for tag in col.fields
        }
        local = Data("", "", "", "", small, self.data.units)
        for i, c in enumerate(cols):
            value = raw(small[c.tag].get(self.step))
            if c.base:
                value += " / " + raw(small[c.base].get(self.step))
            elif self.data.units.get(c.tag):
                value += self.data.units[c.tag]
            item = QTreeWidgetItem(
                [f"{i + 1:02}    " + c.name, value, tr(NAMES[c.format])]
            )
            item.setFlags(item.flags() & ~Qt.ItemIsDropEnabled)
            item.setData(0, Qt.UserRole, i)
            self.order.addTopLevelItem(item)
        self.order.setCurrentItem(
            self.order.topLevelItem(max(0, min(current, len(cols) - 1)))
        )
        try:
            view = View(
                local,
                Report(
                    [Group(self.group.title.strip() or "…", cols)], Summary(cols[:1])
                ),
            )
        except ValueError as exc:
            label(self.preview, tr(str(exc)), 12, GRAY, wrap=True)
            return
        selected = self.step if self.step in view.steps else view.steps[-1]
        if self.group.trend:
            plots = [
                Trace(view, c, selected, i, mini=True) for i, c in enumerate(cols[:3])
            ]
            widget = Grid(plots, True)
        else:
            widget = StepTable(view, cols, selected, rows=4, compact=True)
        widget.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.preview.addWidget(widget)

    def submit(self):
        for i, g in enumerate(self.draft.groups):
            g.title = g.title.strip()
            if not g.title or not g.columns:
                self.index = i
                self.load()
                error(self.warning, "请填写分组名称并选择至少一个指标")
                return
        try:
            from .model import parse_report
            from dataclasses import asdict

            self.result_data = parse_report(asdict(self.draft))
        except ValueError as exc:
            error(self.warning, str(exc))
            return
        self.accept()
