"""One wall-clock cursor joins real training measurements to available host samples."""

import time
from bisect import bisect_right

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QGridLayout, QWidget, QSlider, QSizePolicy

from i18n import tr
from visual import GRAY, INK, BLUE, TEAL, VIOLET, layout, label, button, frame, clear
from .controls import combo, scroller
from .charts import Plot
from .analysis import default_metric, aligned, pretty
from . import archive


class Monitor(QWidget):
    def __init__(self, lab):
        super().__init__()
        self.lab = lab
        self.key = lab.focus
        self.head = None
        self.stamp = None
        self.selected = []
        self.pos = None
        self.running = False
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.advance)
        self.group = None
        self.sequence = []
        self.run = None
        self.replay_btn = None
        self.empty_key = None
        self.incident = None
        box = layout(self, True, gap=10)
        self.selectors = frame(box, "card", pad=(12, 8, 12, 8))
        entries = lab.filtered()
        combo(
            self.selectors,
            [
                (k, r["name"] + " · " + (r.get("origin") or tr("本地导入")))
                for k, r in entries.items()
            ],
            self.key,
            self.change_group,
            name="实验名称",
            stretch=2,
        )
        self.runs = frame(self.selectors, stretch=1)
        self.info = label(self.selectors, "", 12, GRAY, stretch=1)
        self.scroll, self.body = scroller(box)

    def buttons(self, head):
        self.head = head
        self.online = label(head, "", 12, TEAL, 500, 1)
        if self.key in self.lab.live:
            button(
                head,
                tr("TensorBoard"),
                lambda: self.lab.open_board(self.key),
                "",
                "chart",
            )
            archive_btn = button(
                head,
                tr("保存归档"),
                lambda: self.lab.archive_jobs([self.key]),
                "primary",
                "archive",
            )
            archive_btn.setEnabled(self.lab.live[self.key][0].active)
        elif self.key in self.lab.stored:
            self.replay_btn = button(head, tr("离线回放"), self.replay, "", "play")
            self.replay_btn.setEnabled(False)
        if self.key:
            button(
                head,
                tr("数据分析"),
                lambda: self.lab.create_view([self.key]),
                "primary" if self.key in self.lab.stored else "",
                "chart",
            )

    def change_group(self, k):
        self.lab.focus = k
        self.lab.monitor_run = None
        self.lab.sync(True)

    def change_run(self, name):
        self.lab.monitor_run = name
        self.selected = []
        self.pos = None
        self.refresh(True)

    def replay(self):
        if not self.group:
            return
        from .offline import Replay

        d = Replay(
            self,
            archive.version(self.lab.root, self.key),
            self.group,
            self.run,
            self.pos,
        )
        d.exec()
        d.deleteLater()

    def refresh(self, force=False):
        if not self.isVisible() and not self.head:
            return
        g = self.lab.group(self.key, True)
        if self.replay_btn:
            self.replay_btn.setEnabled(bool(g))
        if g is None or not g.tags:
            self.group = g
            pending = self.key in self.lab.busy or not self.lab.ready
            key = (self.key, pending, self.lab.failed.get(self.key), g is not None)
            if not force and key == self.empty_key:
                return
            self.timer.stop()
            self.sequence = []
            self.empty_key = key
            self.stamp = None
            clear(self.runs)
            clear(self.body)
            card = frame(self.body, "card", True, 20, 8)
            caption = (
                tr("正在读取实验数据…")
                if pending
                else self.lab.failed.get(self.key, tr("暂无对应指标"))
            )
            if g and self.key in self.lab.stored:
                caption = tr("该归档没有标量，可通过离线回放查看其他指标。")
            label(card, caption, 16, INK, 650, wrap=True)
            button(
                card,
                tr("返回实验库"),
                lambda: self.lab.navigate("library"),
                "link",
                "layers",
            )
            return
        self.empty_key = None
        self.group = g
        run = getattr(self.lab, "monitor_run", None)
        runs = sorted({r for r, _ in g.points})
        if run not in runs:
            run = runs[0]
        resources = g.resources
        tags = sorted(t for r, t in g.points if r == run)
        stamp = (run, tuple(runs), tuple(tags), tuple(sorted(resources)))
        if self.stamp == stamp and not force:
            if g.status == "live" and self.last_revision != (
                id(g.points),
                self.last_time(g),
            ):
                self.data()
            return
        self.stamp = stamp
        self.run = run
        clear(self.runs)
        clear(self.body)
        combo(self.runs, [(r, r) for r in runs], run, self.change_run, name="运行")
        self.online.setText(
            tr("本地归档")
            if self.key in self.lab.stored
            else tr("在线" if g.status == "live" else "离线")
        )
        sr = frame(self.body, "card", True, (12, 9, 12, 9), 5)
        row = frame(sr)
        self.play = button(row, tr("回放"), self.toggle, "link", "play")
        self.time = label(row, "", 13, BLUE, 600, 1)
        self.events = button(row, tr("异常事件"), self.open_events, "link", "bell")
        self.events.setEnabled(bool(self.node()))
        button(row, tr("最新"), self.latest, "link", "right")
        self.slider = QSlider(Qt.Horizontal)
        self.slider.setAccessibleName("Step")
        self.slider.valueChanged.connect(self.seek)
        sr.addWidget(self.slider)
        main = default_metric(tags)
        options = [main] + [t for t in tags if t != main]
        charts = [("metric", options[:])]
        if len(tags) > 1:
            loss = next(
                (t for t in tags if t != main and "loss" in t.lower()), options[1]
            )
            charts.append(("metric", [loss] + [t for t in tags if t != loss]))
        names = sorted(resources, key=lambda x: ("GPU" not in x or "%" not in x, x))
        if names:
            charts.append(("resource", names))
            if len(names) > 1:
                mem = next((t for t in names if t != names[0] and "RAM" in t), names[1])
                charts.append(("resource", [mem] + [t for t in names if t != mem]))
        grid = QGridLayout()
        grid.setSpacing(10)
        self.body.addLayout(grid)
        self.tiles = []
        self.selected = [
            self.selected[i]
            if i < len(self.selected) and self.selected[i] in opts
            else opts[0]
            for i, (_, opts) in enumerate(charts)
        ]
        columns = 2 if self.lab.width() >= 910 else 1
        for i, (kind, opts) in enumerate(charts):
            widget = QWidget()
            widget.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
            grid.addWidget(
                widget,
                i // columns,
                i % columns,
                1,
                2 if columns == 2 and i == len(charts) - 1 and i % 2 == 0 else 1,
            )
            card = frame(layout(widget), "card", True, (14, 10, 14, 10), 4, 1)
            header = frame(card)
            color = [BLUE, TEAL, VIOLET, "#CD740E"][i]
            combo(
                header,
                [(t, t) for t in opts],
                self.selected[i],
                lambda t, i=i: self.chart(i, t),
                name="指标",
            )
            val = label(header, "", 15, color, 650)
            plot = Plot()
            plot.setMinimumHeight(
                max(
                    148,
                    min(
                        380,
                        (self.lab.height() - 455) // 2
                        if len(charts) > 2
                        else self.lab.height() - 405,
                    ),
                )
            )
            plot.picked.connect(self.move)
            card.addWidget(plot, 1)
            self.tiles.append([kind, val, plot, color, []])
        foot = frame(self.body, "card", pad=(12, 8, 12, 8))
        self.description = label(foot, "", 12, GRAY, stretch=1, wrap=True)
        if g.status == "live":
            node = self.node()
            button(
                foot,
                tr("资源监视"),
                lambda: self.lab.w.activate(node, 0),
                "link",
                "gpu",
            )
        self.data()
        self.check_events()

    def node(self):
        if self.key in self.lab.live:
            return self.lab.live[self.key][0]
        sid = self.lab.stored.get(self.key, {}).get("server")
        return next((n for n in self.lab.w.nodes if self.lab.w.log_key(n) == sid), None)

    def check_events(self):
        node = self.node()
        if not node or not self.sequence:
            return
        from ops import store

        path = self.lab.w.ops.db(node)

        def done(rows):
            if not self.sequence:
                return
            start, end = self.sequence[0][1], self.sequence[-1][1]
            candidates = [r for r in rows if start <= r["stamp"] <= end]
            self.incident = candidates[0] if candidates else None
            if self.incident:
                self.events.setText(tr("同期异常") + " · " + str(len(candidates)))

        self.lab.w.ops.submit(
            ("lab-incidents", id(self)), lambda: store.events(path), done, owner=self
        )

    def open_events(self):
        node = self.node()
        if node:
            self.lab.incident_node = node
            if self.incident:
                node.review_selected = self.incident["id"]
            self.lab.navigate("incidents")

    def chart(self, i, t):
        self.selected[i] = t
        self.data()

    @staticmethod
    def last_time(g):
        return max((row[-1][0] for row in g.resources.values() if row), default=0)

    def data(self):
        g = self.group
        self.last_revision = id(g.points), self.last_time(g)
        seq = self.sequence = g.points[(self.run, self.selected[0])]
        self.info.setText(
            f"{len(seq)} "
            + tr("个采样点")
            + "  ·  "
            + str(len(g.tags))
            + " "
            + tr("指标")
        )
        self.slider.blockSignals(True)
        self.slider.setRange(0, len(seq) - 1)
        self.slider.blockSignals(False)
        aligned_any = False
        for i, (kind, val, plot, color, _) in enumerate(self.tiles):
            name = self.selected[i]
            if kind == "metric":
                raw = [
                    (s, v, None, 1) for s, _, v in g.points.get((self.run, name), [])
                ]
            else:
                raw = aligned(g.resources.get(name), seq)
                aligned_any |= any(p[1] is not None for p in raw)
            self.tiles[i][-1] = raw
            series = raw[:: max(1, len(raw) // 600)]
            if raw and raw[-1] != series[-1]:
                series.append(raw[-1])
            plot.data([(name, color, series)])
        self.description.setText(
            tr("按时间对齐服务器采样，只显示实际记录的时段。")
            if aligned_any
            else tr("该时段没有匹配的资源采样，缺失值保留为空。")
        )
        if seq:
            self.move(
                self.pos if self.pos is not None else seq[-1][0],
                follow=self.pos is None,
            )

    def move(self, step, follow=False):
        index = max(0, bisect_right(self.sequence, step, key=lambda p: p[0]) - 1)
        self.slider.blockSignals(True)
        self.slider.setValue(index)
        self.slider.blockSignals(False)
        self.seek(index)
        if follow:
            self.pos = None

    def seek(self, i):
        if not getattr(self, "sequence", None):
            return
        step, wall, _ = self.sequence[i]
        self.pos = step
        try:
            stamp = (
                time.strftime("%m-%d %H:%M:%S", time.localtime(wall)) if wall else "—"
            )
        except (ValueError, OSError, OverflowError):
            stamp = "—"
        self.time.setText(f"Step {step:,}    ·    {stamp}")
        for _, val, plot, _, series in self.tiles:
            plot.cursor = step
            plot.update()
            j = bisect_right(series, step, key=lambda p: p[0]) - 1
            val.setText(
                pretty(series[j][1]) if j >= 0 and step <= series[-1][0] else "—"
            )

    def latest(self):
        if self.sequence:
            self.move(self.sequence[-1][0], True)

    def advance(self):
        i = self.slider.value() + 1
        if i > self.slider.maximum():
            self.toggle()
        else:
            self.slider.setValue(i)

    def toggle(self):
        if self.timer.isActive():
            self.timer.stop()
            self.play.setText(tr("回放"))
        else:
            if self.slider.value() == self.slider.maximum():
                self.slider.setValue(0)
            self.timer.start(110)
            self.play.setText(tr("暂停"))

    def hideEvent(self, event):
        if self.timer.isActive():
            self.toggle()
        super().hideEvent(event)
