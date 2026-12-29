"""Named multi-chart views. The mapping editor and every export share one model."""

from __future__ import annotations

import time
from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QFileDialog,
    QGridLayout,
    QInputDialog,
    QMenu,
    QMessageBox,
    QSizePolicy,
    QWidget,
    QHeaderView,
)
from i18n import tr, language
from visual import BLUE, GRAY, RED, INK, button, frame, layout, clear, label
from . import analysis, views
from .analysis import pretty, config_value
from .charts import Plot, Ranking, tick
from .controls import table, combo, choice, cell, scroller, memo
from .editor import Groups, MetricEditor, Runs


class Comparison(QWidget):
    def __init__(self, lab):
        super().__init__()
        self.lab = lab
        self.host = layout(self, True, gap=9)
        self.pages = frame(self.host, gap=4)
        self.tools = frame(self.host, "card", True, (12, 9, 12, 9), 6)
        self.scroll, self.body = scroller(self.host)
        self.head = None
        self.stamp = None
        self.table_kind = "metrics"
        self.expanded = ""
        self.offset = 0
        self.active_chart = ""
        self.output = None

    @property
    def view(self):
        return self.lab.view

    def buttons(self, head):
        self.head = head
        self.info = label(head, "", 13, BLUE, 600, 1)
        en = language() == "en"
        short = self.lab.width() < 1120 or en
        self.edit_group = button(head, tr("选择实验"), self.select_groups, "", "layers")
        self.mapping = button(head, tr("配置指标组"), self.edit, "", "controls")
        self.exporter = button(
            head, "" if short else tr("导出"), self.export, "", "save", tr("导出")
        )
        self.saver = button(
            head, tr("保存视图"), self.lab.save_view, "primary", "archive"
        )
        self.extra = button(
            head, "", lambda: self.lab.view_menu(self.extra), "icon", "more", tr("更多")
        )

    def view_strip(self):
        clear(self.pages)
        saved = self.lab.book["views"]
        v = self.view
        current = v.get("id", "")
        title = v.get("name") or tr("未命名视图")
        first = choice(
            self.pages,
            self.fontMetrics().elidedText(title, Qt.ElideMiddle, 172),
            lambda: self.view_strip(),
            True,
            glyph="chart",
        )
        first.setAccessibleName(title)
        available = max(0, (self.lab.width() - 724) // 150)
        others = [row for row in saved if row["id"] != current]
        for entry in others[:available]:
            b = choice(
                self.pages,
                self.fontMetrics().elidedText(entry["name"], Qt.ElideMiddle, 136),
                lambda e=entry: self.lab.open_view(e),
            )
            b.setAccessibleName(entry["name"])
        if len(others) > available:
            all_views = button(
                self.pages,
                tr("全部视图"),
                lambda: self.choose_saved(all_views),
                "link",
                "chevronDown",
            )
        button(self.pages, tr("新建视图"), self.lab.create_view, "link", "add")
        self.pages.addStretch()
        self.run_button = button(
            self.pages, tr("选择运行"), self.edit_runs, "link", "filter"
        )

    def choose_saved(self, anchor):
        menu = QMenu(self)
        for v in self.lab.book["views"]:
            menu.addAction(v["name"], lambda checked=False, v=v: self.lab.open_view(v))
        menu.exec(anchor.mapToGlobal(anchor.rect().bottomLeft()))
        menu.deleteLater()

    def select_groups(self):
        d = Groups(
            self, self.lab.entries(), self.view.get("sources", self.lab.selected)
        )
        if d.exec():
            self.lab.selected = d.keys
            if self.view.get("metrics"):
                self.view["building"] = True
                self.view["previous"] = list(self.view["sources"])
                self.view["sources"] = list(d.keys)
                self.view["split"] = False
                self.view["columns"] = {}
            else:
                self.lab.view = {"sources": d.keys, "building": True}
            self.lab.preload()
            self.refresh(True)
        d.deleteLater()

    def edit(self):
        d = MetricEditor(self, self.lab.groups().values(), self.view)
        if d.exec():
            self.lab.view = d.view
            self.lab.view.pop("columns", None)
            self.expanded = ""
            self.offset = 0
            self.change()
        d.deleteLater()

    def edit_runs(self):
        d = Runs(self, self.lab.groups().values(), self.view)
        if d.exec():
            self.view["runs"] = d.selection
            self.view["split"] = d.split.isChecked()
            self.view["reference"] = ""
            self.change()
        d.deleteLater()

    def change(self, **values):
        self.view.update(values)
        self.lab.save()
        self.lab.preload()
        self.refresh(True)

    def toolbar(self, groups, metrics, end):
        v = self.view
        thin = self.lab.width() < 1150 or language() == "en"
        clear(self.tools)
        row = frame(self.tools, gap=6)
        label(row, tr("横轴"), 12, GRAY)
        combo(
            row,
            [
                ("step", tr("训练步数")),
                ("parameter", tr("超参数")),
                ("metric", tr("另一项指标")),
            ],
            v["axis"],
            self.select_axis,
            name="横轴",
        )
        self.step_control(row, "end", end)
        combo(
            row,
            [(1, tr("当前值")), (5, tr("最近 5 点均值"))],
            v["tail"],
            lambda t: self.change(tail=t),
            name="统计方式",
        )
        wrap = self.lab.width() < 900 or (
            language() == "en" and self.lab.width() < 1140
        )
        if wrap:
            row = frame(self.tools, gap=6)
        if not thin or wrap:
            label(row, tr("参照组"), 12, GRAY)
        combo(
            row,
            [(g.key, g.name) for g in groups],
            v["reference"],
            lambda k: self.change(reference=k),
            name="参照组",
        )
        spread = QCheckBox(tr("标准差"))
        spread.setChecked(v["spread"])
        spread.toggled.connect(lambda val: self.change(spread=val))
        row.addWidget(spread)
        self.toggle_delta = choice(
            row,
            tr("差值") if thin else tr("相对参照组"),
            lambda: self.change(delta=not v["delta"]),
            v["delta"],
        )
        if v["axis"] != "step":
            xbar = frame(self.tools, gap=8)
            label(
                xbar,
                tr("横轴") if v["axis"] == "parameter" else tr("横轴指标"),
                12,
                GRAY,
            )
            if v["axis"] == "parameter":
                combo(
                    xbar,
                    [(k, k) for k in self.fields(groups)],
                    v["x"],
                    lambda field: self.change(x=field),
                    name="超参数",
                )
                label(
                    xbar, tr("按数值排列，跨数量级时使用对数轴。"), 12, GRAY, stretch=2
                )
            else:
                combo(
                    xbar,
                    [(m["id"], m["title"]) for m in metrics],
                    v["x"],
                    lambda k: self.change(x=k),
                    name="横轴指标",
                )
                self.step_control(xbar, "xstep", end)
                label(
                    xbar,
                    tr("横纵轴只统计同一次运行中成对的数据。"),
                    12,
                    GRAY,
                    stretch=2,
                )

    def fields(self, groups):
        def valid(x):
            try:
                return not isinstance(x, bool) and analysis.finite(float(x))
            except (TypeError, ValueError, OverflowError):
                return False

        return sorted(
            {
                k
                for g in groups
                for row in g.params.values()
                for k, v in row.items()
                if valid(v)
            }
        )

    def select_axis(self, axis):
        x = ""
        if axis == "parameter":
            fields = self.fields(self.visible_groups)
            if not fields:
                QMessageBox.information(
                    self,
                    tr("超参数"),
                    tr("没有可用的数值超参数，请先归档配置或写入 HParams。"),
                )
                self.refresh(True)
                return
            x = fields[0]
        elif axis == "metric":
            x = self.view["metrics"][0]["id"]
        self.change(axis=axis, x=x)

    def step_control(self, row, field, end):
        v = self.view
        current = v.get(field)
        latest = max(
            (s[-1][0] for g in self.visible_groups for s in g.points.values() if s),
            default=0,
        )
        options = [
            (
                -1,
                (tr("共同步数") if field == "end" else tr("跟随纵轴"))
                + (" · " + tick(end) if current is None and end is not None else ""),
            )
        ]
        steps = {int(f * latest) for f in (0.25, 0.5, 0.75, 1) if latest}
        if current is not None:
            steps.add(current)
        options.extend((s, "Step " + str(s)) for s in sorted(steps))
        options.append((-2, tr("自定义步数…")))

        def select(n):
            if n == -2:
                raw, ok = QInputDialog.getText(
                    self, tr("对齐步数"), "Step", text=str(current or end or 0)
                )
                if not ok or not raw.isdecimal() or len(raw) > 18:
                    self.refresh(True)
                    return
                n = int(raw)
            self.change(**{field: None if n == -1 else n})

        combo(
            row,
            options,
            current if current is not None else -1,
            select,
            name="对齐步数",
        )

    def refresh(self, force=False):
        v = self.view
        if not v.get("sources") and self.lab.selected:
            self.lab.view = v = {"sources": self.lab.selected.copy(), "building": True}
        data = self.lab.groups()
        sources = v.get("sources", [])
        missing = [k for k in sources if k not in data]
        busy = (
            not self.lab.ready
            or bool(set(sources) & self.lab.busy)
            or any(k in self.lab.stored and k not in self.lab.failed for k in missing)
        )
        if not busy and any(
            not g.tags
            and k in self.lab.live
            and self.lab.live[k][0].active
            and k not in self.lab.failed
            and (
                not (s := self.lab.w.training.pool.get(k[5:]))
                or (not s.failure and not s.timestamp)
            )
            for k, g in data.items()
        ):
            busy = True
        if (
            v.get("building")
            and data
            and not busy
            and any(g.tags for g in data.values())
        ):
            if v.get("metrics"):
                v["sources"] = v.pop("previous", [])
                views.set_experiments(v, list(data.values()))
                v.pop("building", None)
            else:
                self.lab.view = v = views.new_view(list(data.values()))
            self.lab.save()
            self.lab.preload()
            busy = bool(set(sources) & self.lab.busy)
        stamp = (
            tuple((k, id(g.points), tuple(g.tags)) for k, g in data.items()),
            tuple(missing),
            busy,
        )
        if not force and self.stamp == stamp:
            return
        self.stamp = stamp
        if v.get("building"):
            self.offset = 0
            self.expanded = ""
        position = self.scroll.verticalScrollBar().value()
        clear(self.body)
        self.view_strip()
        metrics = v.get("metrics", [])
        groups = views.materialize(v, data)
        self.visible_groups = groups
        if v.get("split") and len(groups) > views.MAX_GROUPS:
            v["split"] = False
            groups = self.visible_groups = views.materialize(v, data)
        if groups and v.get("reference") not in {g.key for g in groups} and not missing:
            v["reference"] = groups[0].key
        self.info.setText(tr("{0} 组 · {1} 项指标").format(len(groups), len(metrics)))
        usable = bool(groups and metrics and not busy)
        self.mapping.setEnabled(bool(data and metrics and not busy))
        self.run_button.setEnabled(bool(data and metrics and not busy))
        self.exporter.setEnabled(usable)
        self.saver.setEnabled(usable)
        self.tools.parentWidget().setVisible(usable)
        self.pages.parentWidget().setVisible(bool(sources or self.lab.book["views"]))
        self.info.setVisible(bool(sources))
        for control in (self.mapping, self.saver, self.exporter):
            control.setVisible(bool(sources))
        self.body.setAlignment(Qt.AlignTop if usable else Qt.AlignmentFlag(0))
        if not usable:
            card = frame(self.body, "card", True, 24, 14, 1)
            if busy:
                label(card, tr("正在读取实验数据…"), 16, BLUE, 650)
            elif not sources:
                label(card, tr("选择实验并配置第一组指标"), 18, INK, 650)
                label(
                    card,
                    tr("每个视图可以保存多个实验、指标映射和统计方式。"),
                    13,
                    GRAY,
                    wrap=True,
                )
                from .sources import sources as starters

                starters(card, self.lab, compare=self.select_groups)
            else:
                label(card, tr("暂无可比较的标量指标"), 16, GRAY, 650)
                for key in sources:
                    if key in self.lab.failed:
                        label(card, self.lab.failed[key], 13, RED, wrap=True)
                    elif key in self.lab.live:
                        src = self.lab.w.training.pool.get(key[5:])
                        label(
                            card,
                            self.lab.live[key][1].board.name
                            + " · "
                            + (
                                tr(src.failure)
                                if src and src.failure
                                else tr("等待实验数据")
                            ),
                            13,
                            GRAY,
                            wrap=True,
                        )
                from .sources import source_row
                from visual import line

                for k, g in data.items():
                    if k not in self.lab.live and not g.tags:
                        label(
                            card,
                            g.name + "  ·  " + tr("归档内没有标量指标"),
                            13,
                            GRAY,
                            wrap=True,
                        )
                if any(k in self.lab.entries() for k in sources):
                    live_key = next(k for k in sources if k in self.lab.entries())
                    line(card)
                    source_row(
                        card,
                        "训练监控",
                        "network",
                        "检查数据来源、训练日志和已关联进程。",
                        "训练监控",
                        lambda: self.lab.navigate("monitor", [live_key]),
                    )
                line(card)
                source_row(
                    card,
                    "实验库",
                    "layers",
                    "选中实验后，分别指定每组曲线使用的原始 Tag。",
                    "重新选择实验",
                    self.select_groups,
                    True,
                )
            return
        if missing:
            label(
                self.body,
                tr("{0} 份数据暂不可用，统计仅包括已读实验。").format(len(missing)),
                12,
                RED,
                wrap=True,
            )
        end = views.finish_step(v, groups)
        self.toolbar(groups, metrics, end)
        self.build_charts(groups, metrics)
        self.detail_table(groups, metrics)
        QTimer.singleShot(
            0, self, lambda: self.scroll.verticalScrollBar().setValue(position)
        )

    def build_charts(self, groups, metrics):
        self.plots = []
        v = self.view
        self.results = {}
        self.chart_data = {}
        self.expanded = (
            self.expanded if any(m["id"] == self.expanded for m in metrics) else ""
        )
        self.offset = min(self.offset, (len(metrics) - 1) // 6)
        if self.expanded:
            subset = [m for m in metrics if m["id"] == self.expanded]
        else:
            subset = metrics[self.offset * 6 : self.offset * 6 + 6]
        if len(metrics) > 6 and not self.expanded:
            pager = frame(self.body)
            label(
                pager,
                tr("指标组") + "   " + f"{self.offset + 1} / {(len(metrics) + 5) // 6}",
                13,
                INK,
                600,
                1,
            )
            button(
                pager, "", lambda: self.turn(-1), "icon", "left", tr("上一页")
            ).setEnabled(self.offset > 0)
            button(
                pager, "", lambda: self.turn(1), "icon", "right", tr("下一页")
            ).setEnabled((self.offset + 1) * 6 < len(metrics))
        grid = QGridLayout()
        grid.setHorizontalSpacing(11)
        grid.setVerticalSpacing(10)
        self.body.addLayout(grid)
        columns = 2 if len(subset) > 1 and self.lab.width() >= 920 else 1
        for m in metrics:
            rows = views.evaluate(v, groups, m, charts=m in subset)
            self.results[m["id"]] = rows
        for i, m in enumerate(subset):
            holder = QWidget()
            holder.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
            grid.addWidget(holder, i // columns, i % columns)
            grid.setColumnStretch(i % columns, 1)
            pair = layout(holder, gap=11)
            card = frame(pair, "card", True, (14, 9, 14, 11), 4, 2)
            head = frame(card, gap=6)
            label(head, m["title"], 15, INK, 650, 1)
            if v["axis"] != "step":
                ref = next((r["title"] for r in metrics if r["id"] == v["x"]), v["x"])
                label(head, "× " + ref, 11, GRAY, stretch=1)
            elif m["title"] != m["tag"] and m["title"] == m["tag"].rsplit("/", 1)[-1]:
                label(head, m["tag"], 11, GRAY, stretch=1)
            button(
                head,
                "",
                lambda uid=m["id"]: self.expand(uid),
                "icon",
                "collapse" if self.expanded else "expand",
                tr("还原") if self.expanded else tr("放大"),
            )
            rows = self.results[m["id"]]
            curves = []
            legend = []
            max_per = 3 if columns == 2 else 4
            for j, r in enumerate(rows):
                c = r["color"]
                if j % max_per == 0:
                    badges = frame(card, gap=8)
                series = r["line"]
                if v["delta"]:
                    ref = next((a for a in rows if a["reference"]), None)
                    if ref and v["axis"] == "step":
                        # A delta at x uses the same training budget for both groups.
                        from .analysis import aggregate, measure

                        baseline = [
                            s
                            for (_, tag), s in ref["group"].points.items()
                            if tag == "y"
                        ]
                        series = [
                            (
                                x,
                                y - avg
                                if y is not None
                                and (
                                    avg := aggregate(
                                        measure(s, x, v["tail"]) for s in baseline
                                    )[0]
                                )
                                is not None
                                else None,
                                None,
                                n,
                            )
                            for x, y, sd, n in series
                        ]
                    elif ref and series:
                        series = [(r["x"], r["delta"], None, r["n"])]
                    else:
                        series = []
                curves.append((r["group"].name, c, series))
                badge = frame(badges, gap=3, stretch=1)
                title = label(badge, "● " + r["group"].name, 12, c, 550, 1)
                title.setAccessibleName(r["group"].name + " · " + r["tag"])
                val = label(
                    badge, pretty(r["delta"] if v["delta"] else r["mean"]), 12, c, 650
                )
                legend.append(val)
            plot = Plot(curves, spread=v["spread"] and not v["delta"], axis=v["axis"])
            plot.setMinimumHeight(
                max(
                    168,
                    min(
                        400 if self.expanded else 300,
                        self.lab.height() - (490 if len(subset) <= 2 else 600),
                    ),
                )
            )
            if v["axis"] == "step":
                plot.picked.connect(lambda x: self.change(end=max(0, round(x))))
                plot.hovered.connect(self.crosshair)
            self.plots.append(plot)
            card.addWidget(plot, 1)
            if any(r["mean"] is None for r in rows):
                label(
                    card,
                    tr("— 表示未选择、数据缺失或尚未达到指定步数。"),
                    11,
                    GRAY,
                    wrap=True,
                )
            self.chart_data[plot] = legend
            if len(subset) == 1 and self.lab.width() >= 1020:
                side = frame(pair, "card", True, (15, 12, 15, 12), 7, 1)
                label(
                    side,
                    tr("相对参照组") if v["delta"] else tr("组间比较"),
                    15,
                    INK,
                    650,
                )
                rank = Ranking(rows, v["delta"])
                rank.setMinimumHeight(max(112, len(rows) * 38))
                side.addWidget(rank, 1)
        if self.lab.width() < 920 and len(subset) > 1:
            grid.setColumnStretch(0, 1)

    def crosshair(self, x):
        from bisect import bisect_right

        for plot in self.plots:
            plot.cursor = x
            plot.update()
            for label_widget, (_, _, series) in zip(self.chart_data[plot], plot.curves):
                index = (
                    len(series) - 1
                    if x is None
                    else bisect_right(series, x, key=lambda row: row[0]) - 1
                )
                value = (
                    series[index][1]
                    if index >= 0 and (x is None or x <= series[-1][0])
                    else None
                )
                label_widget.setText(pretty(value))

    def turn(self, delta):
        self.offset += delta
        self.refresh(True)

    def expand(self, key):
        self.expanded = "" if self.expanded else key
        self.refresh(True)

    def detail_table(self, groups, metrics):
        v = self.view
        card = frame(self.body, "card", True, (12, 10, 12, 10), 7)
        row = frame(card, gap=4)
        label(row, tr("实验明细"), 14, INK, 650)
        for name, code in (
            ("指标统计", "metrics"),
            ("超参数", "parameters"),
            ("原始 Tag", "tags"),
        ):
            choice(
                row,
                tr(name),
                lambda c=code: self.switch_table(c),
                self.table_kind == code,
            )
        row.addStretch()
        if self.table_kind == "parameters":
            cb = QCheckBox(tr("仅看差异"))
            cb.setChecked(v.get("differences", False))
            cb.toggled.connect(lambda state: self.change(differences=state))
            row.addWidget(cb)
        btn = button(row, tr("选择列"), lambda: self.columns(btn), "link", "controls")
        self.all_columns = []
        if self.table_kind == "parameters":
            fields = sorted(
                {k for g in groups for cfg in g.params.values() for k in cfg}
            )
            for k in fields:
                vals = [config_value(g, k) for g in groups]
                if not v.get("differences") or len(set(vals)) > 1:
                    self.all_columns.append((k, vals))
        else:
            for m in metrics:
                vals = []
                for r in self.results[m["id"]]:
                    if self.table_kind == "tags":
                        vals.append(r["tag"] or "—")
                    else:
                        data = views.as_text(r, v["delta"])
                        if r["n"] != len(r["runs"]) and r["n"]:
                            data += (
                                "  (" + str(r["n"]) + "/" + str(len(r["runs"])) + ")"
                            )
                        vals.append(data)
                self.all_columns.append((m["title"], vals))
        hidden = v.get("columns", {}).get(self.table_kind, [])
        active = [(k, values) for k, values in self.all_columns if k not in hidden]
        columns = [tr("实验组"), tr("运行次数")] + [field for field, _ in active]
        rows = [
            [g.name, len(g.runs)] + [values[i] for _, values in active]
            for i, g in enumerate(groups)
        ]
        self.output = (columns, rows)
        t = table(card, columns, 0, 36)
        t.setObjectName("experimentResults")
        t.horizontalHeader().setSectionResizeMode(0, QHeaderView.Interactive)
        t.setColumnWidth(0, 180)
        t.setColumnWidth(1, 88)
        t.setRowCount(len(rows))
        t.setFixedHeight(54 + min(len(rows), 7) * 36)
        for i, row in enumerate(rows):
            for j, val in enumerate(row):
                col = views.COLORS[i] if j == 0 else (BLUE if j == 2 else INK)
                label_text = (
                    ("◆ " if v["reference"] == groups[i].key else "● ") + val
                    if j == 0
                    else str(val)
                )
                cell(t, i, j, label_text, col, j in (0, 2))
        for j in range(2, len(columns)):
            t.setColumnWidth(
                j,
                min(
                    280,
                    max(
                        142,
                        max(
                            self.fontMetrics().horizontalAdvance(str(x))
                            for x in [columns[j]] + [r[j] for r in rows]
                        )
                        + 28,
                    ),
                ),
            )
        t.horizontalHeader().setStretchLastSection(True)
        t.cellDoubleClicked.connect(lambda i, j: self.drill(i))
        footer = frame(card)
        if self.table_kind == "parameters" and not active:
            message = tr("暂无对应超参数")
        else:
            message = (
                tr("◆ 参照组 · 双击行查看每次运行")
                if v["delta"]
                else tr("均值 ± 样本标准差 · 双击行查看每次运行")
            )
        if any(g.metadata.get("sampled") for g in groups):
            message += "  ·  " + tr("曲线已降采样")
        label(footer, message, 12, GRAY, stretch=1, wrap=True)
        button(
            footer,
            tr("查看明细"),
            lambda: self.drill(max(t.currentRow(), 0)),
            "link",
            "layers",
        )
        button(footer, tr("记录结论"), self.notes, "link", "edit")
        if v.get("notes"):
            label(card, v["notes"], 13, INK, wrap=True).setTextInteractionFlags(
                Qt.TextSelectableByMouse
            )

    def drill(self, i):
        group = self.visible_groups[i]
        dialog = QDialog(self)
        dialog.setWindowTitle(tr("运行明细"))
        dialog.resize(790, 444)
        box = layout(dialog, True, 15, 10)
        label(box, group.name, 18, INK, 650)
        metrics = self.view["metrics"]
        t = table(box, [tr("运行"), "Seed"] + [m["title"] for m in metrics])
        rows = group.runs
        t.setRowCount(len(rows))
        series = [
            {run: value for run, x, value in self.results[m["id"]][i]["runs"]}
            for m in metrics
        ]
        for j, r in enumerate(rows):
            cell(t, j, 0, r, BLUE, True)
            cell(t, j, 1, group.params.get(r, {}).get("seed", "—"))
            for col, values in enumerate(series):
                cell(t, j, col + 2, pretty(values.get(r)))
        footer = frame(box)
        label(footer, group.origin or tr("本地导入"), 13, GRAY, stretch=1)
        button(footer, tr("关闭"), dialog.reject)
        action = button(footer, tr("训练监控"), dialog.accept, "primary", "chart")
        action.setEnabled(bool(rows))
        t.cellDoubleClicked.connect(lambda i, j: dialog.accept())
        if dialog.exec() and rows:
            self.lab.focus = group.key.split("#", 1)[0]
            self.lab.monitor_run = rows[max(t.currentRow(), 0)]
            self.lab.navigate("monitor")
        dialog.deleteLater()

    def columns(self, anchor):
        menu = QMenu(self)
        mode = self.table_kind
        hidden = set(self.view.get("columns", {}).get(mode, []))
        for k, _ in self.all_columns:
            a = menu.addAction(k)
            a.setCheckable(True)
            a.setChecked(k not in hidden)
            a.triggered.connect(
                lambda on, k=k: hidden.discard(k) if on else hidden.add(k)
            )
        menu.exec(anchor.mapToGlobal(anchor.rect().bottomLeft()))
        menu.deleteLater()
        self.view.setdefault("columns", {})[mode] = sorted(hidden)
        self.change()

    def notes(self):
        text = memo(self, tr("记录结论"), self.view.get("notes", ""))
        if text is not None:
            self.change(notes=text)

    def switch_table(self, name):
        self.table_kind = name
        self.refresh(True)

    def export(self):
        if not self.output:
            return
        folder = self.lab.w.data_home / "exports"
        try:
            folder.mkdir(parents=True, exist_ok=True)
            raw = tr("逐运行明细") + " (*.csv)"
            path, kind = QFileDialog.getSaveFileName(
                self,
                tr("导出"),
                str(folder / ("analysis-" + time.strftime("%Y%m%d-%H%M%S"))),
                "CSV (*.csv);;LaTeX (*.tex);;" + raw,
            )
            if path:
                latex = kind.startswith("LaTeX")
                if not path.lower().endswith((".csv", ".tex")):
                    path += ".tex" if latex else ".csv"
                if kind == raw:
                    columns = [
                        "View",
                        "Metric",
                        "Experiment",
                        "Source",
                        "Run",
                        "Tag",
                        "Axis",
                        "X",
                        "Target Step",
                        "Recorded Step",
                        "Tail",
                        "Value",
                        "Mean",
                        "SD",
                        "N",
                        "Delta",
                        "Source ID",
                    ]
                    analysis.export(
                        path, columns, views.export_rows(self.view, self.visible_groups)
                    )
                else:
                    analysis.export(path, *self.output, latex)
        except OSError as e:
            QMessageBox.warning(self, tr("导出失败"), str(e))
