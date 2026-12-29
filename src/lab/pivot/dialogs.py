"""Curve provenance, ambiguity resolution, and per-metric calculation settings."""

from __future__ import annotations

import copy
import threading
import uuid
from dataclasses import replace

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QGridLayout,
    QHeaderView,
    QInputDialog,
    QLineEdit,
    QSizePolicy,
    QSpinBox,
    QWidget,
)

from i18n import tr
from visual import BLUE, GRAY, INK, TEAL, button, frame, label, layout, line

from ..charts import Plot
from ..controls import cell, combo, scroller, table, tag_combo
from .dimensions import FieldDialog, dialog_buttons, fit
from .engine import stats, trace
from .model import STATS, Metric, display, field_title
from .sources import Reader

__all__ = ["Detail", "FieldDialog", "MetricDialog"]


def title_of(run):
    return "  /  ".join(
        filter(None, (run.fields.get("source"), run.fields.get("experiment"), run.run))
    )


class TraceBox(QWidget):
    """Charts use a bounded preview. The formula and point count come from the full query."""

    def __init__(self, page):
        super().__init__()
        self.page = page
        self.stop = threading.Event()
        self.tokens = [self.stop]
        self.destroyed.connect(lambda *_, events=self.tokens: events[0].set())
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Expanding)
        box = layout(self, True, 0, 8)
        self.caption = label(box, "", 13, INK, 600, wrap=True)
        self.sub = label(box, "", 12, GRAY, wrap=True)
        self.summary = label(box, "", 14, BLUE, 650, wrap=True)
        self.chart = Plot(spread=False)
        box.addWidget(self.chart, 1)
        self.formula = label(box, "", 12, TEAL, wrap=True)
        row = frame(box)
        self.count = label(row, "", 12, GRAY, stretch=1)
        self.prev = button(
            row,
            "",
            lambda: self.update_trace(self.offset - 1),
            "icon",
            "left",
            tr("上一页"),
        )
        self.next = button(
            row,
            "",
            lambda: self.update_trace(self.offset + 1),
            "icon",
            "right",
            tr("下一页"),
        )
        self.samples = table(
            box, ["Step", tr("原始值"), tr("展示值"), tr("是否计入")], heights=30
        )
        self.samples.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.samples.setMinimumHeight(108)
        self.offset = 0
        self.current = None

    def cancel(self):
        self.stop.set()
        self.stop = threading.Event()
        self.tokens[0] = self.stop

    def reset(self, caption):
        self.cancel()
        self.current = None
        self.total = None
        self.caption.setText(caption)
        for w in (self.sub, self.summary, self.formula, self.count):
            w.clear()
        self.samples.setRowCount(0)
        self.chart.data([])
        self.prev.setEnabled(False)
        self.next.setEnabled(False)

    def show_source(self, c, m):
        self.reset(title_of(c.owner))
        self.sub.setText(c.tag + "   ·   " + m.scope())
        self.current = c, m
        self.update_trace(0)

    def update_trace(self, offset):
        if self.current is None:
            return
        c, m = self.current
        self.cancel()
        self.count.setText(tr("正在读取采样点…"))
        self.next.setEnabled(False)
        self.prev.setEnabled(False)
        data = self.page.dataset
        cache = self.page.state.cache
        stop = self.stop
        total_known = self.total
        plot = total_known is None

        def load():
            with Reader(data, stop) as reader:
                numbers = stats(reader, c.owner, c.tag, m, cache)
            return numbers, trace(
                data,
                replace(c, stats=numbers),
                m,
                stop,
                page=offset,
                plot=plot,
                total_known=total_known,
            )

        def done(result):
            if stop.is_set():
                return
            s, (items, points, total) = result
            self.offset = offset
            self.total = total
            n = s.get("n", 0)
            labels = [*dict.fromkeys([*m.stats, "n"])]
            self.summary.setText(
                "    ·    ".join(
                    m.stat_title(k) + "  " + m.format(k, s.get(k)) for k in labels
                )
            )
            if not n:
                self.formula.setText(tr("区间无点"))
            elif n == 1:
                self.formula.setText(tr("只有一个有效点，样本方差与标准差无法计算。"))
            else:
                variance = "pop" if "pop" in m.stats and "var" not in m.stats else "var"
                self.formula.setText(
                    tr("均值")
                    + "  "
                    + f"{s['avg'] * n:.7g} ÷ {n} ≈ {s['avg']:.7g}    ·    "
                    + m.stat_title(variance)
                    + "  "
                    + f"{s['pop'] * n:.7g} ÷ {n if variance == 'pop' else n - 1} ≈ {s[variance]:.7g}"
                )
            if points:
                series = [(x, y, 0, 1) for x, y in points]
                lines = [(tr("原始曲线"), BLUE, series)]
                if n:
                    lines.append(
                        (
                            tr("均值"),
                            TEAL,
                            [(s["lo"], s["avg"], 0, 1), (s["hi"], s["avg"], 0, 1)],
                        )
                    )
                self.chart.data(lines)
            self.count.setText(
                tr("计入 {0} / {1} 个点 · 第 {2} 页").format(n, total, offset + 1)
            )
            self.prev.setEnabled(offset > 0)
            self.next.setEnabled((offset + 1) * 160 < total)
            self.samples.setRowCount(len(items))
            for i, (step, val, used) in enumerate(items):
                for j, value in enumerate(
                    [
                        step,
                        f"{val:.10g}",
                        f"{val * m.scale:.10g}",
                        tr("计入" if used else "区间外"),
                    ]
                ):
                    cell(self.samples, i, j, value, BLUE if used else GRAY)
            self.samples.scrollToTop()

        def failed(error):
            if not stop.is_set():
                self.count.setText(tr(error))

        if not self.page.lab.w.ops.submit(
            ("pivot-detail", uuid.uuid4().hex), load, done, failed, owner=self
        ):
            failed("请稍后重试")


class Detail(QDialog):
    def __init__(self, page, pos):
        super().__init__(page)
        self.page = page
        self.pos = pos
        self.index = pos[2]
        c = self.c = page.result.cells[pos]
        m = page.plan.metrics[pos[2]]
        self.setWindowTitle(tr("单元格溯源"))
        box = layout(self, True, 16, 9)
        row = frame(box)
        label(row, m.title, 18, INK, 650, 1)
        if c.pinned:
            button(row, tr("重新选择"), lambda: self.pin(None), "link", "refresh")
        fields = page.plan.rows + page.plan.cols
        labels = page.result.rows[pos[0]] + page.result.cols[pos[1]]
        label(
            box,
            "    ·    ".join(
                field_title(k) + "  " + display(k, v) for k, v in zip(fields, labels)
            )
            or tr("全部运行"),
            12,
            GRAY,
            wrap=True,
        )
        inner = frame(box, "card", True, 13, 8, 1)
        if c.owner:
            self.trace = TraceBox(page)
            inner.addWidget(self.trace, 1)
            self.samples = self.trace.samples
            self.trace.show_source(c, m)
            self.finished.connect(lambda _: self.trace.stop.set())
        elif c.status == "conflict":
            self.ambiguity(inner)
        else:
            label(
                inner,
                tr("此运行没有对应 Tag。")
                if c.matched
                else tr("当前维度组合没有运行记录。"),
                15,
                INK,
                650,
                wrap=True,
            )
            label(inner, m.tag + "   ·   " + m.scope(), 12, GRAY, wrap=True)
            label(inner, tr("缺失值保留为空，不参与最优值比较。"), 13, GRAY, wrap=True)
        footer = frame(box)
        if c.owner:
            button(footer, tr("导出曲线"), lambda: page.export("points", c), "", "down")
        footer.addStretch()
        button(footer, tr("调整统计口径"), self.edit, "", "controls")
        button(footer, tr("关闭"), self.reject, "primary")
        fit(self, 780, 695 if c.owner else 485 if c.options else 275)

    def edit(self):
        self.accept()
        self.page.metrics(self.index, self.pos)

    def ambiguity(self, box):
        c = self.c
        page = self.page
        label(
            box,
            tr("匹配到 {0} 条曲线，请选择一条或增加区分字段。").format(len(c.options)),
            14,
            INK,
            650,
            wrap=True,
        )
        fields = page.dataset.dimensions(page.plan)

        def get(r, k):
            return page.plan.overrides.get(r.uid, {}).get(k, r.fields.get(k, ""))

        varied = [k for k in fields if len({get(r, k) for r in c.options}) > 1]
        varied.sort(
            key=lambda k: (
                k in ("run_id", "source", "experiment", "archive_id"),
                k != "seed",
            )
        )
        row = frame(box)
        self.by = combo(row, [(k, field_title(k)) for k in varied], name="维度")
        for zone, name in [
            ("layers", "分层查看"),
            ("rows", "展开到行"),
            ("cols", "展开到列"),
        ]:
            button(row, tr(name), lambda z=zone: self.resolve(z), "link").setEnabled(
                bool(varied)
            )
        t = table(
            box, [tr("实验 / 运行"), tr("区分字段"), tr("来源服务器")], heights=46
        )
        t.setColumnWidth(1, 245)
        t.setColumnWidth(2, 133)
        t.setRowCount(len(c.options))
        for i, r in enumerate(c.options):
            cell(
                t,
                i,
                0,
                (r.fields.get("experiment") or r.fields.get("source") or r.run)
                + "\n"
                + r.run,
            )
            cell(
                t,
                i,
                1,
                " · ".join(
                    field_title(k) + " " + display(k, get(r, k)) for k in varied[:4]
                ),
                BLUE,
            )
            cell(t, i, 2, r.fields.get("source") or "—")
        t.cellDoubleClicked.connect(lambda i, _: self.pin(i))
        t.selectRow(0)
        bar = frame(box)
        label(
            bar,
            tr("手动指定只影响这一格，修改维度或筛选会清除指定。"),
            12,
            GRAY,
            stretch=1,
            wrap=True,
        )
        button(bar, tr("使用选中曲线"), lambda: self.pin(t.currentRow()), "primary")

    def resolve(self, z):
        k = self.by.currentData()
        if k:
            r = self.c.options[0]
            value = self.page.plan.overrides.get(r.uid, {}).get(k, r.fields.get(k, ""))
            self.accept()
            self.page.move_field(k, z, value=value)

    def pin(self, index):
        plan = copy.deepcopy(self.page.plan)
        if index is None:
            plan.pins.pop(self.c.key, None)
        elif index >= 0:
            plan.pins[self.c.key] = self.c.options[index].uid
        else:
            return
        self.accept()
        self.page.apply(plan)


class MetricDialog(QDialog):
    """Stage edits locally and show their effect on one curve before committing."""

    def __init__(self, page, index=0, pos=None, duplicate=False):
        super().__init__(page)
        self.page = page
        self.setWindowTitle(tr("曲线统计"))
        self.metrics = copy.deepcopy(page.plan.metrics)
        self.active = -1
        self.loading = False
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.setInterval(140)
        self.timer.timeout.connect(self.preview)
        box = layout(self, True, 14, 10)
        body = frame(box, gap=12, stretch=1)
        left = frame(body, "card", True, 12, 7)
        left.parentWidget().setFixedWidth(350)
        header = frame(left, gap=3)
        label(header, tr("指标与统计量"), 15, INK, 650, 1)
        button(header, "", self.add, "icon", "add", tr("新增指标"))
        button(header, tr("复制区间"), self.duplicate, "link", "copy")
        self.remove = button(header, "", self.discard, "icon", "trash", tr("移除指标"))
        self.tabs = combo(left, [], callback=self.switch, name="指标", stretch=0)
        _, form = scroller(left)
        form.setSpacing(6)
        label(form, tr("原始 Tag"), 12, GRAY)
        self.tag = tag_combo(None, [(t, t) for t in page.dataset.tags], "")
        self.tag.currentTextChanged.connect(self.tag_changed)
        form.addWidget(self.tag)
        name_row = frame(form)
        self.name = QLineEdit()
        self.name.setMaxLength(160)
        self.name.setPlaceholderText(tr("显示名称"))
        name_row.addWidget(self.name, 1)
        self.name.textEdited.connect(self.schedule)
        button(name_row, tr("映射"), self.mapping, "link", "controls")
        line(form)
        label(form, tr("统计量 · 按勾选顺序显示"), 13, INK, 600)
        group = QGridLayout()
        group.setSpacing(6)
        self.stats = {}
        for n, (key, title) in enumerate(STATS.items()):
            cb = QCheckBox(tr(title))
            self.stats[key] = cb
            cb.setStyleSheet("font-size:12px;min-height:23px")
            cb.toggled.connect(lambda on, k=key: self.stat(k, on))
            group.addWidget(cb, n // 2, n % 2)
        form.addLayout(group)
        line(form)
        row = frame(form)
        label(row, tr("取值范围"), 13, INK, 600)
        self.mode = combo(
            row,
            [
                ("all", tr("全部有效点")),
                ("step", tr("Step 区间")),
                ("last", tr("末尾 N 点")),
            ],
            callback=self.schedule,
            name="取值范围",
        )
        self.bounds = frame(form)
        self.lo = QLineEdit()
        self.hi = QLineEdit()
        for item, key in ((self.lo, "起始 Step"), (self.hi, "结束 Step")):
            item.setPlaceholderText(tr(key))
            item.textChanged.connect(self.schedule)
        self.bounds.addWidget(self.lo, 1)
        label(self.bounds, "—", 12, GRAY)
        self.bounds.addWidget(self.hi, 1)
        self.last = QSpinBox()
        self.last.setRange(1, 10000000)
        self.last.valueChanged.connect(self.schedule)
        form.addWidget(self.last)
        row = frame(form)
        self.scale = combo(
            row,
            [(1, tr("原始数值")), (100, tr("比率 → 百分数"))],
            callback=self.schedule,
            name="单位",
        )
        self.digits = combo(
            row,
            [(i, tr("{0} 位小数").format(i)) for i in range(10)],
            callback=self.schedule,
            name="小数位",
        )
        row = frame(form)
        label(row, tr("优劣方向"), 12, GRAY)
        self.goal = combo(
            row,
            [
                ("max", tr("越大越好")),
                ("min", tr("越小越好")),
                ("none", tr("不标优劣")),
            ],
            callback=self.schedule,
            name="优劣方向",
        )
        label(
            form,
            tr("方差和标准差按较小值标优。样本方差至少需要两个有效点。"),
            11,
            GRAY,
            wrap=True,
        )
        right = frame(body, "card", True, 14, 10, 1)
        row = frame(right)
        label(row, tr("单曲线预览"), 15, INK, 650)
        self.run = combo(row, [], callback=self.schedule, name="运行")
        self.trace = TraceBox(page)
        right.addWidget(self.trace, 1)
        self.err = dialog_buttons(box, self, self.finish)
        self.finished.connect(self.closed)
        self.preferred = None
        if pos is not None:
            owner = page.result.cells[pos].owner
            if owner:
                self.preferred = owner.uid
        self.switch(index)
        if duplicate:
            self.duplicate()
        fit(self, 1160, 740)

    def closed(self, *_):
        self.timer.stop()
        self.trace.stop.set()

    def switch(self, index):
        if self.active >= 0 and not self.pull():
            self.tabs.setCurrentIndex(self.active)
            return
        self.loading = True
        self.active = index
        m = self.metrics[index]
        self.tabs.clear()
        for n, item in enumerate(self.metrics):
            self.tabs.addItem(f"{n + 1}   {item.title} · {item.scope()}", n)
        self.tabs.setCurrentIndex(index)
        self.remove.setEnabled(len(self.metrics) > 1)
        self.tag.setEditText(m.tag)
        self.tag.lineEdit().setCursorPosition(0)
        self.name.setText(m.label)
        self.order = m.stats.copy()
        for k, cb in self.stats.items():
            cb.setChecked(k in self.order)
        for widget, val in (
            (self.mode, m.window),
            (self.digits, m.digits),
            (self.scale, m.scale),
            (self.goal, m.goal),
        ):
            widget.setCurrentIndex(widget.findData(val))
        self.last.setValue(m.last)
        self.lo.setText(str(m.start))
        self.hi.setText(str(m.end))
        self.loading = False
        self.update_runs()
        self.schedule()

    def update_runs(self):
        m = self.metrics[self.active]
        current = self.preferred or self.run.currentData()
        self.preferred = None
        self.run.clear()
        p = self.page.plan
        filters = {k: set(v) for k, v in p.pick.items()}
        self.options = {}
        for r in self.page.dataset.runs:
            if m.tags.get(r.key, m.tag) not in r.tags:
                continue
            if any(
                p.overrides.get(r.uid, {}).get(k, r.fields.get(k, "")) not in v
                for k, v in filters.items()
            ):
                continue
            self.run.addItem(title_of(r), r.uid)
            self.options[r.uid] = r
        if current and self.run.findData(current) >= 0:
            self.run.setCurrentIndex(self.run.findData(current))

    def tag_changed(self, *_):
        if self.loading:
            return
        m = self.metrics[self.active]
        if (
            self.tag.currentText() in self.page.dataset.tags
            and self.tag.currentText() != m.tag
        ):
            m.tag = self.tag.currentText()
            m.tags = {}
            self.update_runs()
        self.schedule()

    def stat(self, k, on):
        if self.loading:
            return
        if on:
            self.order.append(k)
        elif k in self.order:
            self.order.remove(k)
        self.schedule()

    def schedule(self, *_):
        if self.loading:
            return
        self.bounds.parentWidget().setVisible(self.mode.currentData() == "step")
        self.last.setVisible(self.mode.currentData() == "last")
        self.timer.start()

    def pull(self):
        m = copy.deepcopy(self.metrics[self.active])
        if (
            self.tag.currentText() not in self.page.dataset.tags
            and self.tag.currentText() != m.tag
        ):
            self.err.setText(tr("请选择已有的 Tag"))
            return False
        if not self.order:
            self.err.setText(tr("至少选择一个统计量"))
            return False
        try:
            m.label = self.name.text().strip()
            m.stats = self.order.copy()
            m.window = self.mode.currentData()
            if m.window == "step":
                m.start, m.end = int(self.lo.text()), int(self.hi.text())
            m.last = self.last.value()
            m.digits = self.digits.currentData()
            m.goal = self.goal.currentData()
            m.scale = self.scale.currentData()
            m.validate()
        except (ValueError, TypeError):
            self.err.setText(tr("请检查 Step 起止值和统计设置"))
            return False
        self.metrics[self.active] = m
        self.tabs.setItemText(
            self.active, f"{self.active + 1}   {m.title} · {m.scope()}"
        )
        self.err.setText("")
        return True

    def preview(self):
        if not self.pull():
            self.trace.reset(tr("请先检查统计设置"))
            return
        m = self.metrics[self.active]
        r = self.options.get(self.run.currentData())
        if r is None:
            self.trace.reset(tr("当前条件下没有对应曲线"))
            return
        from .engine import Cell

        self.trace.show_source(Cell("", "one", [r], r, m.tags.get(r.key, m.tag)), m)

    def mapping(self):
        if not self.pull():
            return
        m = self.metrics[self.active]
        d = QDialog(self)
        d.setWindowTitle(tr("映射每个实验的原始 Tag"))
        box = layout(d, True, 16, 9)
        label(
            box,
            tr("请确认各实验的指标含义和单位一致。没有对应指标可留空。"),
            12,
            GRAY,
            wrap=True,
        )
        _, inner = scroller(box)
        fields = {}
        for key in self.page.dataset.sources:
            runs = [r for r in self.page.dataset.runs if r.key == key]
            if not runs:
                continue
            tagset = sorted({t for r in runs for t in r.tags})
            title = runs[0].fields.get("experiment") or self.page.dataset.filename
            label(
                inner, title + "  ·  " + runs[0].fields.get("source", ""), 13, INK, 600
            )
            fields[key] = combo(
                inner,
                [("", tr("不参与")), *[(t, t) for t in tagset]],
                m.tags.get(key, m.tag),
                name="原始 Tag",
                stretch=0,
            )
        dialog_buttons(box, d)
        fit(d, 590, 450)
        if d.exec():
            m.tags = {
                k: w.currentData()
                for k, w in fields.items()
                if w.currentData() != m.tag
            }
            self.update_runs()
            self.schedule()
        d.deleteLater()

    def duplicate(self):
        if not self.pull():
            return
        if len(self.metrics) >= 16:
            self.err.setText(tr("一张表最多配置 16 项指标或区间"))
            return
        m = copy.deepcopy(self.metrics[self.active])
        m.id = uuid.uuid4().hex
        m.label = m.title[:148] + " · " + str(len(self.metrics) + 1)
        self.metrics.append(m)
        self.switch(len(self.metrics) - 1)
        self.name.setFocus()
        self.name.selectAll()

    def add(self):
        if not self.pull():
            return
        if len(self.metrics) >= 16:
            self.err.setText(tr("一张表最多配置 16 项指标或区间"))
            return
        tags = self.page.dataset.tags
        tag, ok = QInputDialog.getItem(
            self, tr("新增指标"), tr("原始 Tag"), tags, 0, True
        )
        if ok and tag in tags:
            self.metrics.append(
                Metric(tag, goal="min" if "loss" in tag.lower() else "max")
            )
            self.switch(len(self.metrics) - 1)

    def discard(self):
        if len(self.metrics) <= 1:
            return
        self.metrics.pop(self.active)
        index = min(self.active, len(self.metrics) - 1)
        self.active = -1
        self.switch(index)

    def finish(self):
        if not self.pull():
            return
        p = copy.deepcopy(self.page.plan)
        mappings = {m.id: (m.tag, m.tags) for m in p.metrics}
        if any(
            m.id in mappings and mappings[m.id] != (m.tag, m.tags) for m in self.metrics
        ):
            p.pins.clear()
        p.metrics = self.metrics
        self.accept()
        self.page.apply(p)
