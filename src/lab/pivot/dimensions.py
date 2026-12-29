"""Field filters and per-run annotations. Edits belong to a plan, never a TFRecord."""

from __future__ import annotations

import copy

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QDialog,
    QHeaderView,
    QInputDialog,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QTableWidget,
    QTableWidgetItem,
)

from i18n import tr
from visual import GRAY, INK, RED, button, frame, label, layout

from .. import archive
from ..controls import combo
from .fields import Checks
from .model import AXES, FIXED, display, field_title, valid


def fit(dialog, w, h):
    area = dialog.screen().availableGeometry()
    dialog.resize(
        min(w, max(360, area.width() - 72)), min(h, max(360, area.height() - 84))
    )


def dialog_buttons(box, dlg, callback=None):
    bar = frame(box)
    err = label(bar, "", 12, RED, stretch=1, wrap=True)
    button(bar, tr("取消"), dlg.reject)
    button(bar, tr("应用"), callback or dlg.accept, "primary")
    return err


class PaletteValues(QListWidget):
    def __init__(self):
        super().__init__()
        self.itemClicked.connect(self.change)

    def change(self, item):
        if item:
            item.setCheckState(
                Qt.Unchecked if item.checkState() == Qt.Checked else Qt.Checked
            )

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Space:
            self.change(self.currentItem())
        else:
            super().keyPressEvent(event)


class FieldDialog(QDialog):
    def __init__(self, page, key, dest=None):
        super().__init__(page)
        self.page = page
        self.key = key
        self.setWindowTitle(tr("设置字段"))
        p = page.plan
        self.old = p.role(key)
        box = layout(self, True, 16, 9)
        bar = frame(box, gap=6)
        label(bar, field_title(key), 17, INK, 650, 1)
        self.zone = combo(
            bar,
            [(k, tr(v)) for k, v in AXES.items()],
            dest or self.old or "rows",
            lambda _: self.update_zone(),
            name="字段位置",
            width=108,
        )
        self.order = combo(
            bar,
            [(0, tr("原始顺序")), (1, tr("升序")), (-1, tr("降序"))],
            p.directions.get(key, 0),
            name="排序",
            width=126,
        )
        inner = frame(box, "card", True, 12, 5, 1)
        self.hint = label(inner, "", 12, GRAY, wrap=True)
        tools = frame(inner)
        self.search = QLineEdit()
        self.search.setClearButtonEnabled(True)
        self.search.setPlaceholderText(tr("搜索取值"))
        tools.addWidget(self.search, 1)
        self.all = button(tools, tr("全选"), lambda: self.mark(True), "link")
        self.none = button(tools, tr("清空"), lambda: self.mark(False), "link")
        self.values = PaletteValues()
        self.checks = Checks(self.values)
        self.values.setStyleSheet(
            "QListWidget{border:0;background:transparent;}QListWidget::item{min-height:29px;}"
        )
        self.values.setSelectionMode(QAbstractItemView.NoSelection)
        inner.addWidget(self.values, 1)
        self.options = page.dataset.values(key, p)
        chosen = set(p.pick.get(key, self.options))
        for val in self.options:
            item = QListWidgetItem(display(key, val))
            item.setData(Qt.UserRole, val)
            item.setCheckState(Qt.Checked if val in chosen else Qt.Unchecked)
            self.values.addItem(item)
        self.search.textChanged.connect(self.search_for)
        self.values.itemChanged.connect(self.toggle)
        self.update_zone()
        if self.old:
            nav = frame(box)
            n = getattr(p, self.old).index(key)
            button(nav, tr("前移"), lambda: self.shift(-1), "link", "left").setEnabled(
                n > 0
            )
            button(nav, tr("后移"), lambda: self.shift(1), "link", "right").setEnabled(
                n + 1 < len(getattr(p, self.old))
            )
            nav.addStretch()
            button(nav, tr("移除字段"), lambda: self.shift(None), "link", "closeNotice")
        self.err = dialog_buttons(box, self, self.accept_fields)
        fit(self, 490, 480)

    def shift(self, by):
        if by is None:
            self.page.move_field(self.key, None)
        else:
            self.page.move_field(
                self.key,
                self.old,
                getattr(self.page.plan, self.old).index(self.key) + by,
            )
        self.accept()

    def update_zone(self):
        single = self.zone.currentData() == "layers"
        self.all.setVisible(not single)
        self.none.setVisible(not single)
        self.order.setVisible(self.zone.currentData() in ("rows", "cols"))
        self.hint.setText(
            tr("一次只显示一个分层值。")
            if single
            else tr("只显示勾选的取值。全选可解除筛选。")
        )
        if single:
            selected = [
                i
                for i in range(len(self.options))
                if self.values.item(i).checkState() == Qt.Checked
            ]
            if selected:
                self.toggle(self.values.item(selected[0]))

    def toggle(self, current):
        if self.zone.currentData() == "layers" and current.checkState() == Qt.Checked:
            self.values.blockSignals(True)
            for j in range(self.values.count()):
                it = self.values.item(j)
                if it != current:
                    it.setCheckState(Qt.Unchecked)
            self.values.blockSignals(False)

    def mark(self, on):
        for i in range(self.values.count()):
            it = self.values.item(i)
            if not it.isHidden():
                it.setCheckState(Qt.Checked if on else Qt.Unchecked)

    def search_for(self, text):
        for i in range(self.values.count()):
            it = self.values.item(i)
            it.setHidden(text.casefold() not in it.text().casefold())

    def accept_fields(self):
        choices = [
            v
            for i, v in enumerate(self.options)
            if self.values.item(i).checkState() == Qt.Checked
        ]
        if not choices:
            self.err.setText(tr("请至少选择一个值"))
            return
        new = self.zone.currentData()
        p = copy.deepcopy(self.page.plan)
        if new != self.old:
            p.move(self.key, new, value=choices[0])
        if new == "layers" or len(choices) < len(self.options):
            p.pick[self.key] = choices
        else:
            p.pick.pop(self.key, None)
        if self.order.currentData():
            p.directions[self.key] = self.order.currentData()
        else:
            p.directions.pop(self.key, None)
        if p.pick != self.page.plan.pick:
            p.pins.clear()
        self.page.apply(p)
        self.accept()


class DimensionDialog(QDialog):
    """Edit one dimension at a time, even if hundreds of parameters are present."""

    def __init__(self, page):
        super().__init__(page)
        self.page = page
        self.plan = copy.deepcopy(page.plan)
        self.data = page.dataset
        self.setWindowTitle(tr("编辑运行维度"))
        box = layout(self, True, 16, 10)
        fields = [k for k in self.data.dimensions(self.plan) if k not in FIXED]
        fields = list(
            dict.fromkeys(["benchmark", "env", "task", "model", "seed", "lr", *fields])
        )
        row = frame(box)
        label(row, tr("维度"), 14, INK, 600)
        self.combo = combo(
            row,
            [
                (k, field_title(k) + (" · " + k if k != field_title(k) else ""))
                for k in fields
            ],
            callback=self.change,
            name="维度",
        )
        button(row, tr("新增字段"), self.add, "", "add")
        button(row, tr("批量填写"), self.fill, "", "edit")
        label(
            box,
            tr("双击最后一列填写或修改维度。仅保存到本表方案，原始归档保持不变。"),
            12,
            GRAY,
            wrap=True,
        )
        self.table = t = QTableWidget(len(self.data.runs), 4)
        t.setHorizontalHeaderLabels(
            [tr("实验名称"), tr("运行 ID"), tr("原始值"), tr("制表取值")]
        )
        t.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        t.verticalHeader().hide()
        t.setSelectionBehavior(QAbstractItemView.SelectRows)
        t.setSelectionMode(QAbstractItemView.ExtendedSelection)
        t.setAlternatingRowColors(True)
        box.addWidget(t, 1)
        self.key = None
        self.err = dialog_buttons(box, self, self.commit)
        self.change(self.combo.currentData())
        fit(self, 870, 565)

    def change(self, key):
        if self.key:
            self.store()
        self.key = key
        for i, r in enumerate(self.data.runs):
            value = r.fields.get(key, "")
            for j, v in enumerate(
                (
                    r.fields.get("experiment") or r.fields.get("source", ""),
                    r.run,
                    value,
                    self.plan.overrides.get(r.uid, {}).get(key, value),
                )
            ):
                it = QTableWidgetItem(v)
                if j != 3:
                    it.setFlags(it.flags() & ~Qt.ItemIsEditable)
                self.table.setItem(i, j, it)

    def add(self):
        name, ok = QInputDialog.getText(self, tr("新增字段"), tr("字段名称"))
        name = name.strip()
        if not ok:
            return
        if (
            not valid(name, 128)
            or name in FIXED
            or self.combo.findData(name) >= 0
            or archive.SECRET.search(name)
            or name in ("tag", "step", "value")
        ):
            self.err.setText(tr("字段名重复、含敏感词或无效"))
            return
        self.combo.addItem(name, name)
        self.combo.setCurrentIndex(self.combo.count() - 1)
        self.change(name)

    def fill(self):
        rows = self.table.selectionModel().selectedRows()
        if not rows:
            self.err.setText(tr("请先选中需要填写的运行"))
            return
        v, ok = QInputDialog.getText(
            self, tr("批量填写"), tr("为选中的 {0} 次运行设置取值").format(len(rows))
        )
        if ok:
            for ix in rows:
                self.table.item(ix.row(), 3).setText(v.strip())

    def store(self):
        for i, r in enumerate(self.data.runs):
            value = self.table.item(i, 3).text().strip()
            values = self.plan.overrides.setdefault(r.uid, {})
            if value != r.fields.get(self.key, ""):
                values[self.key] = value
            else:
                values.pop(self.key, None)
            if not values:
                del self.plan.overrides[r.uid]

    def commit(self):
        self.store()
        if self.plan.overrides != self.page.plan.overrides:
            self.plan.pins.clear()
            active = self.data.dimensions(self.plan)
            for key in (
                self.plan.rows + self.plan.cols + self.plan.layers + self.plan.filters
            ):
                if key not in active:
                    self.plan.move(key, None)
                elif key in self.plan.pick:
                    available = self.data.values(key, self.plan)
                    keep = [v for v in self.plan.pick[key] if v in available]
                    if keep:
                        self.plan.pick[key] = keep
                    elif key in self.plan.layers:
                        self.plan.pick[key] = available[:1]
                    else:
                        self.plan.pick.pop(key)
        try:
            self.plan.validate()
        except (TypeError, ValueError) as e:
            self.err.setText(tr(str(e)))
            return
        self.page.apply(self.plan)
        self.accept()
