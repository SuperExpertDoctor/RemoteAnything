"""One dashboard per training run. Each source owns its own clock and availability."""

from __future__ import annotations

import posixpath
import time

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QTextCursor
from PySide6.QtWidgets import QGridLayout, QPlainTextEdit, QSizePolicy, QSlider, QWidget

from i18n import tr
from visual import (
    BLUE,
    GRAY,
    INK,
    RED,
    TEAL,
    VIOLET,
    button,
    clear,
    frame,
    icon,
    label,
    layout,
    line,
    tone,
)

from . import archive, sampling
from .analysis import default_metric, finite, pretty
from .charts import Plot
from .controls import combo, scroller
from .run_dialogs import (
    Config,
    details,
    duration,
    heading,
    log_style,
    log_view,
    moment,
    parameters,
    present_text,
)


def tint(widget, color):
    if widget.property("ink") != color:
        widget.setProperty("ink", color)
        widget.setStyleSheet(f"color:{tone(color)}; font-weight:600; font-size:13px")


def raw_points(seq, seconds, metric=True):
    if not seq:
        return []
    if seconds:
        cutoff = seq[-1][1] - seconds
        seq = [p for p in seq if p[1] >= cutoff]
    # Bound the paint cost without skipping short peaks, troughs or gaps.
    # Reserve both endpoints and up to 3 observations for each interval.
    reduced = seq
    if len(seq) > 650:
        reduced = [seq[0]]
        stride = (len(seq) - 2 + 215) // 216
        for start in range(1, len(seq) - 1, stride):
            bucket = seq[start : min(start + stride, len(seq) - 1)]
            valid = [i for i, p in enumerate(bucket) if finite(p[2])]
            indices = set()
            if valid:
                indices.add(min(valid, key=lambda i: bucket[i][2]))
                indices.add(max(valid, key=lambda i: bucket[i][2]))
            if len(valid) < len(bucket):
                indices.add(next(i for i, p in enumerate(bucket) if not finite(p[2])))
            reduced.extend(bucket[i] for i in sorted(indices))
        reduced.append(seq[-1])
    return [(s if metric else t, v, None, 1) for s, t, v in reduced]


def trace(points, key, interval, idx=None):
    result = []
    last = 0
    for point in points:
        t = point["stamp"]
        if last and t - last > max(interval * 3, 12):
            result.append((last + 1, None, None, 1))
        result.append(
            (
                t,
                point.get(key) if idx is None else point.get("gpu", {}).get(idx),
                None,
                1,
            )
        )
        last = t
    return result


def param_grid(parent, values, limit=4, columns=2):
    grid = QGridLayout()
    grid.setContentsMargins(0, 0, 0, 0)
    grid.setHorizontalSpacing(20)
    grid.setVerticalSpacing(6)
    parent.addLayout(grid)
    for i, (k, v) in enumerate(list(values.items())[:limit]):
        w = QWidget()
        w.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        grid.addWidget(w, i // columns, i % columns)
        row = layout(w, False, gap=4)
        label(row, k, 12, GRAY, stretch=3)
        label(row, pretty(v), 12, INK, 600, 2).setAlignment(
            Qt.AlignRight | Qt.AlignVCenter
        )
    return grid


class RunPage(QWidget):
    """Shared experiment and run pickers for the live dashboard and the timeline."""

    def __init__(self, lab):
        super().__init__()
        self.lab = lab
        self.key = lab.focus
        self.run = None
        self.group = None
        self.state = None
        self.tags = []
        self.choice_key = None
        self.stamp = None
        self.revision = None
        self.entry = lab.entries().get(self.key, {})
        self.title = self.entry.get("name", "")
        self.live = self.key in lab.live
        self.narrow = lab.width() < 950
        self.needs_config = None
        self.container = layout(self, True, gap=9)
        self.selectors = frame(self.container, "card", pad=(12, 7, 12, 7))
        entries = lab.filtered()
        if entries:
            combo(
                self.selectors,
                [
                    (
                        k,
                        r["name"]
                        + "  ·  "
                        + (r.get("origin") or tr("本地导入"))
                        + "  ·  "
                        + tr(r["state"]),
                    )
                    for k, r in entries.items()
                ],
                self.key,
                self.change_group,
                name="实验名称",
                stretch=5,
            )
            self.runs = frame(self.selectors, stretch=4)
            self.info = label(self.selectors, "", 12, GRAY, stretch=1)
            self.past = button(
                self.selectors, tr("历史批次"), self.batches, "link", "clock"
            )
            self.past.hide()
        else:
            self.selectors.parentWidget().hide()
        self.scroll, self.body = scroller(self.container)
        self.body.setAlignment(Qt.AlignmentFlag(0))

    def batches(self):
        from .run_dialogs import batches

        if self.state:
            batches(self, self.state)

    def change_group(self, key):
        self.lab.focus = key
        self.lab.sync(True)

    def change_run(self, name):
        self.lab.monitor_run = name
        self.lab.run_choices[self.key] = name
        self.lab.selected_incident = None
        self.lab.sync(True)

    def configure(self, section=0):
        if not self.live or not self.state:
            return
        d = Config(self, section)
        accepted = d.exec()
        d.deleteLater()
        if accepted:
            self.refresh(True)

    def navigate(self, page):
        self.lab.navigate(page)

    def setup_button(self, head):
        if self.live:
            self.needs_config = button(
                head, tr("监控配置"), self.configure, "", "controls"
            )
            self.needs_config.setEnabled(False)

    def no_data(self, msg):
        if self.stamp == ("idle", msg):
            return
        self.stamp = ("idle", msg)
        clear(self.body)
        box = frame(self.body, "card", True, (22, 16, 22, 16), 12, 1)
        head = heading(box, "数据来源", "layers")
        head.addStretch()
        button(head, tr("返回实验库"), lambda: self.navigate("library"), "link", "left")
        label(box, msg, 17, INK, 650, wrap=True)
        from .sources import sources

        sources(box, self.lab)

    def prepare(self):
        lab = self.lab
        if not self.key:
            self.no_data(tr("尚未添加实验"))
            return False
        g = lab.group(self.key)
        if g is None:
            self.no_data(lab.failed.get(self.key, tr("正在读取实验数据…")))
            return False
        src = lab.w.training.pool.get(self.key[5:]) if self.live else None
        names = set(g.runs)
        if src:
            names.update(r for r, _ in src.rich)
            names.update(getattr(src.reader, "runs", []))
        for (k, name), s in lab.sampling.runs.items():
            if k == self.key and (
                s.cfg["items"] or s.cfg["log"] or s.cfg["config"] or s.events
            ):
                names.add(name)
        if not names:
            names = {"."}
        names = sorted(names)
        run = lab.monitor_run
        if run not in names:
            run = max(
                names,
                key=lambda n: max(
                    (v[-1][1] for (r, _), v in g.points.items() if r == n and v),
                    default=0,
                ),
            )
        lab.monitor_run = run
        lab.run_choices[self.key] = run
        if (names, run) != self.choice_key:
            self.choice_key = (names, run)
            clear(self.runs)
            combo(
                self.runs,
                [(n, tr("根目录") if n == "." else n) for n in names],
                run,
                self.change_run,
                name="运行",
            )
        self.tags = sorted(t for (r, t), v in g.points.items() if r == run and v)
        if self.live:
            s = lab.sampling.ensure(self.key, run)
            if not s or (self.key, run) in lab.sampling.pending:
                self.no_data(tr("正在读取实验数据…"))
                return False
            if lab.section in ("monitor", "incidents"):
                lab.sampling.activate(s)
            if src and not s.cfg["config"] and not s.versions:
                s.parameters(
                    g.params.get(run, {}), src.timestamp or time.time(), "TensorBoard"
                )
        elif self.run != run or g is not self.group:
            s = sampling.archived(g, run)
        else:
            s = self.state
        self.run, self.group, self.state = run, g, s
        history_stamp = (s.id, s.revision, len(s.history), s.batch)
        if history_stamp != getattr(self, "_history_stamp", None):
            self._history_stamp = history_stamp
            self.readings = tuple(
                k
                for k in ("rss", "vram", "cpu")
                if any(finite(point.get(k)) for point in reversed(s.history))
            )
        self.past.setVisible(bool(s.prior))
        self.online = g.status == "live"
        self.source = src
        if self.needs_config:
            self.needs_config.setEnabled(self.online)
        self.info.setText(
            tr("离线回放")
            if not self.live
            else tr("离线")
            if not self.online
            else tr("监控中")
            if s.active
            else tr("已暂停")
            if not s.cfg["enabled"]
            else tr("等待监控")
        )
        tint(self.info, TEAL if self.online and s.active else GRAY)
        return True


class Monitor(RunPage):
    def __init__(self, lab):
        super().__init__(lab)
        self.sequence = []
        self.pos = None
        self.wall = None
        self.selected = []
        self.period = 1800 if self.live else 0
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.advance)
        self.replay_btn = None
        self.follow = True
        self.log_serial = -1
        self.slider = None

    def buttons(self, head):
        head.addStretch()
        if not self.key:
            return
        if self.live:
            if not self.narrow:
                button(
                    head,
                    tr("TensorBoard"),
                    lambda: self.lab.open_board(self.key),
                    "link",
                    "chart",
                )
            self.setup_button(head)
            b = button(
                head,
                tr("保存归档"),
                lambda: self.lab.archive_jobs([self.key]),
                "primary",
                "archive",
            )
            b.setEnabled(self.lab.live[self.key][0].active)
        else:
            self.replay_btn = button(head, tr("离线看板"), self.replay, "", "chart")
            self.replay_btn.setEnabled(False)
            button(
                head,
                tr("数据分析"),
                lambda: self.lab.create_view([self.key]),
                "primary",
                "layers",
            )

    def replay(self):
        from .offline import Replay

        if self.group:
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
        if not self.prepare():
            return
        s = self.state
        if self.replay_btn:
            self.replay_btn.setEnabled(bool(self.group.metadata.get("event_count")))
        stamp = (
            s.id,
            self.run,
            tuple(self.tags),
            bool(s.cfg["items"]),
            s.cfg["log"],
            (bool(s.history), self.readings),
            bool(s.log.lines),
            s.versions[-1]["version"] if s.versions else 0,
            self.online,
            s.cfg["enabled"],
            s.batch,
        )
        if self.stamp != stamp or force:
            if not self.stamp or self.stamp[0] != s.id:
                self.pos = self.wall = None
                self.selected = []
                self.follow = True
            self.stamp = stamp
            self.build()
            self.revision = None
        revision = (
            s.revision,
            id(self.group.points),
            s.log.serial,
            getattr(self.source, "failure", ""),
            getattr(self.source, "timestamp", 0),
            s.active,
        )
        if self.revision != revision:
            self.revision = revision
            self.data()
        self.status()

    def build(self):
        self.timer.stop()
        clear(self.body)
        self.tiles = []
        self.slider = None
        self.log_edit = None
        self.log_serial = -1
        s = self.state
        row = frame(self.body, "card", pad=(15, 9, 15, 9), gap=10)
        self.stats = []
        for i, title in enumerate(
            ("服务器", "训练步数", "监控时长", "关联进程", "训练健康")
        ):
            if i == 0 and self.narrow:
                continue
            box = frame(row, vertical=True, gap=3, stretch=1)
            label(box, tr(title), 12, GRAY)
            self.stats.append((i, label(box, "", 15, INK, 650, 1)))
        if not self.live:
            playback = frame(self.body, "card", pad=(10, 5, 10, 5))
            self.play = button(playback, tr("回放"), self.toggle, "link", "play")
            self.slider = QSlider(Qt.Horizontal)
            self.slider.setAccessibleName(tr("离线回放"))
            self.slider.valueChanged.connect(self.seek)
            playback.addWidget(self.slider, 1)
            self.play_time = label(playback, "", 12, GRAY)
            button(playback, tr("最新"), self.latest, "link", "right")
        self.message = label(self.body, "", 12, RED, wrap=True)
        self.message.hide()
        grid = QGridLayout()
        grid.setSpacing(10)
        grid.setContentsMargins(0, 0, 0, 0)
        self.body.addLayout(grid, 1)

        def panel(setup, row, col=0, span=1):
            widget = QWidget()
            widget.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
            grid.addWidget(widget, row, col, span, 1)
            card = frame(layout(widget), "card", True, (14, 10, 14, 10), 7, 1)
            setup(card)

        # Only plots and actual file contents should stretch. Short status
        # messages stay compact and can become full panels on the next sample.
        if self.narrow:
            for i, setup in enumerate(
                (self.metrics, self.resource, self.logs, self.health)
            ):
                panel(setup, i)
            grid.setRowStretch(0, 1)
            if s.log.lines:
                grid.setRowStretch(2, 1)
            return
        grid.setColumnStretch(0, 7)
        grid.setColumnStretch(1, 4)
        if not s.log.lines:
            panel(self.metrics, 0, span=3)
            panel(self.resource, 0, 1)
            panel(self.health, 1, 1)
            panel(self.logs, 2, 1)
            grid.setRowStretch(0 if self.readings else 1, 1)
        else:
            panel(self.metrics, 0)
            panel(self.resource if self.readings else self.health, 0, 1)
            panel(self.logs, 1)
            panel(self.health if self.readings else self.resource, 1, 1)
            grid.setRowStretch(0, 5 if self.tags else 3)
            grid.setRowStretch(1, 4)

    def metrics(self, box):
        head = heading(box, "训练指标", "chart")
        head.addStretch()
        if not self.tags:
            self.metric_status = label(box, "", 14, INK, 600, wrap=True)
            self.metric_hint = label(box, "", 12, GRAY, wrap=True)
            line(box)
            self.readiness = []
            for name in ("事件文件", "关联进程", "训练日志", "超参数"):
                row = frame(box)
                label(row, tr(name), 13, INK, 500, 1)
                self.readiness.append(label(row, "", 12, GRAY))
            box.addStretch()
            row = frame(box)
            if self.live:
                button(
                    row,
                    tr("TensorBoard"),
                    lambda: self.lab.open_board(self.key),
                    "link",
                    "chart",
                )
                button(row, tr("重新检测"), self.rescan, "", "refresh").setEnabled(
                    self.online
                )
            row.addStretch()
            self.return_latest = button(
                head, tr("回到最新"), self.latest, "link", "right"
            )
            return
        combo(
            head,
            [
                (600, tr("10 分钟")),
                (1800, tr("30 分钟")),
                (3600, tr("1 小时")),
                (0, tr("全部")),
            ],
            self.period,
            self.period_change,
            width=115,
            name="时间范围",
        )
        if self.live:
            button(
                head,
                tr("数据分析"),
                lambda: self.lab.create_view([self.key]),
                "link",
                "layers",
            )
        first = default_metric(self.tags)
        second = next(
            (tag for tag in self.tags if tag != first and "loss" in tag.lower()),
            next((tag for tag in self.tags if tag != first), None),
        )
        fallback = [tag for tag in [first, second] if tag]
        self.selected = [
            self.selected[i]
            if i < len(self.selected) and self.selected[i] in self.tags
            else tag
            for i, tag in enumerate(fallback)
        ]
        charts = frame(box, gap=12, stretch=1)
        for i, tag in enumerate(self.selected):
            lane = frame(charts, vertical=True, gap=4, stretch=1)
            lane.parentWidget().setSizePolicy(
                QSizePolicy.Ignored, QSizePolicy.Expanding
            )
            combo(
                lane,
                [(v, v) for v in self.tags],
                tag,
                lambda t, i=i: self.change_tag(i, t),
                name="指标",
                stretch=0,
            )
            color = [BLUE, TEAL][i]
            value = label(lane, "", 18, color, 650)
            plot = Plot(axis="time")
            plot.picked.connect(self.move_wall)
            plot.setMinimumHeight(124)
            lane.addWidget(plot, 1)
            self.tiles.append((value, plot, color))
        row = frame(box)
        self.cursor = label(row, "", 12, GRAY, stretch=1)
        self.return_latest = button(row, tr("回到最新"), self.latest, "link", "right")

    def resource(self, box):
        head = heading(box, "进程资源", "gpu")
        head.addStretch()
        s = self.state
        self.series = {}
        if s.cfg["items"]:
            button(head, tr("查看明细"), lambda: details(self, s), "link", "tasks")
        if self.live:
            button(
                head, "", lambda: self.configure(1), "icon", "controls", tr("选择进程")
            ).setEnabled(self.online)
        if not self.readings:
            line(box)
            self.wait_resource = label(box, "", 14, INK, 600, wrap=True)
            self.reason = label(box, "", 12, GRAY, wrap=True)
            box.addStretch()
            if self.live:
                button(
                    box, tr("关联进程"), lambda: self.configure(1), "", "tasks"
                ).setEnabled(self.online)
            return
        for k, title, col in (
            ("vram", "GPU 显存", BLUE),
            ("rss", "内存 RSS", TEAL),
            ("cpu", "CPU 占用", VIOLET),
        ):
            if k not in self.readings:
                continue
            row = frame(box, stretch=1)
            field = frame(row, vertical=True, gap=2)
            label(field, tr(title), 12, GRAY)
            data = label(field, "—", 16, INK, 650)
            data.setMinimumWidth(96)
            plot = Plot(spark=True, axis="time")
            plot.setAttribute(Qt.WA_TransparentForMouseEvents, False)
            plot.setCursor(Qt.CrossCursor)
            plot.picked.connect(self.move_wall)
            plot.setMinimumHeight(40)
            row.addWidget(plot, 1)
            self.series[k] = data, plot, col
        self.sampled = label(box, "", 12, GRAY, wrap=True)

    def logs(self, box):
        head = heading(box, "训练日志", "log")
        s = self.state
        label(head, posixpath.basename(s.cfg["log"]), 12, GRAY, stretch=1)
        if self.live:
            self.pause_log = button(
                head, "", self.toggle_follow, "link", "pause", tr("暂停跟随")
            )
            self.pause_log.setVisible(bool(s.log.lines))
            button(
                head, "", self.configure, "icon", "folder", tr("选择文件")
            ).setEnabled(self.online)
        if s.log.lines:
            button(
                head,
                "",
                lambda: log_view(self, s, self.wall),
                "icon",
                "open",
                tr("查看原文"),
            )
            edit = self.log_edit = QPlainTextEdit()
            edit.setMinimumHeight(135)
            log_style(edit)
            edit.verticalScrollBar().actionTriggered.connect(lambda _: self.pause())
            edit.selectionChanged.connect(
                lambda: self.pause() if edit.textCursor().hasSelection() else None
            )
            box.addWidget(edit, 1)
            self.log_hint = label(box, "", 12, GRAY, wrap=True)
        else:
            line(box)
            self.log_hint = label(box, "", 13, GRAY, wrap=True)
            box.addStretch()
            if self.live:
                button(
                    box, tr("选择训练日志"), self.configure, "", "folder"
                ).setEnabled(self.online)

    def health(self, box):
        head = heading(box, "健康检查", "radar")
        head.addStretch()
        self.events = button(
            head, tr("异常事件"), lambda: self.navigate("incidents"), "link", "bell"
        )
        self.conditions = []
        for title in ("进程存活", "指标更新", "资源预警"):
            row = frame(box)
            label(row, tr(title), 12, GRAY, stretch=1)
            self.conditions.append(label(row, "", 13, INK, 600))
        line(box)
        head = heading(box, "超参数", "controls")
        head.addStretch()
        s = self.state
        if s.versions:
            button(
                head,
                tr("查看快照") + "  v" + str(s.versions[-1]["version"]),
                lambda: parameters(self, s),
                "link",
                "clock",
            )
            if not self.narrow and not s.log.lines and not self.readings:
                param_grid(box, s.params, 7, columns=1)
            else:
                param_grid(box, s.params)
        else:
            if self.live:
                button(
                    head, tr("选择配置"), self.configure, "link", "folder"
                ).setEnabled(self.online)
            label(box, tr("暂无超参数记录"), 12, GRAY, wrap=True)
        box.addStretch()

    def period_change(self, value):
        self.period = value
        self.data()

    def rescan(self):
        if self.source:
            self.source.next = 0
            self.source.blocked = False
        self.state.next_sample = 0
        self.state.scan_done = False

    def change_tag(self, i, tag):
        self.selected[i] = tag
        self.data()

    def data(self):
        if not self.state:
            return
        s = self.state
        seqs = [
            self.group.points[self.run, t]
            for t in self.selected
            if (self.run, t) in self.group.points
        ]
        # A log or resource record may precede the first scalar or outlive the last.
        # Keep its timestamp independently, without inventing a training step.
        timeline = {p[1]: p for seq in seqs for p in seq}
        self.last_scalar = max(timeline, default=None)
        for t in (
            {x["stamp"] for x in s.history}
            | {r[1] for r in s.log.lines}
            | {e["stamp"] for e in s.events}
        ):
            timeline.setdefault(t, (None, t, None))
        self.sequence = sorted(timeline.values(), key=lambda p: p[1])
        self.current_step = max(
            (
                v[-1][0]
                for (r, _), v in self.group.points.items()
                if r == self.run and v
            ),
            default=s.step,
        )
        if self.slider:
            self.slider.blockSignals(True)
            self.slider.setRange(0, max(0, len(self.sequence) - 1))
            self.slider.setValue(
                len(self.sequence) - 1 if self.wall is None else self.slider.value()
            )
            self.slider.blockSignals(False)
            self.play.setEnabled(len(self.sequence) > 1)
        for i, (_, plot, col) in enumerate(self.tiles):
            seq = seqs[i]
            plot.data([(self.selected[i], col, raw_points(seq, self.period, False))])
        if self.series:
            values = s.history
            if self.period:
                lower = values[-1]["stamp"] - self.period
                values = [x for x in values if x["stamp"] >= lower]
            for k, (_, plot, col) in self.series.items():
                plot.data([(k, col, trace(values, k, s.cfg["interval"]))])
        self.position()

    def position(self):
        s = self.state
        water = self.wall
        self.return_latest.setEnabled(water is not None)
        if self.tags:
            for tag, (value, plot, _) in zip(self.selected, self.tiles):
                pts = self.group.points[self.run, tag]
                near = (
                    pts[-1]
                    if water is None
                    else min(pts, key=lambda x: abs(x[1] - water))
                )
                value.setText(
                    pretty(near[2])
                    if water is None or abs(near[1] - water) <= 30
                    else "—"
                )
                plot.cursor = water
                plot.update()
            self.cursor.setText(
                moment(water, True)
                + ("   ·   Step " + str(self.pos) if self.pos is not None else "")
                if water is not None
                else tr("最近记录")
                + "  "
                + moment(self.last_scalar, True)
                + "    ·    "
                + tr("点击曲线联动查看")
            )
        if self.slider:
            self.play_time.setText(
                moment(water or (self.sequence[-1][1] if self.sequence else 0), True)
            )
        if self.series:
            row = (
                s.history[-1]
                if water is None
                else min(s.history, key=lambda x: abs(x["stamp"] - water))
            )
            valid = water is None or abs(row["stamp"] - water) <= max(
                10, s.cfg["interval"] * 2
            )
            for k, (v, plot, _) in self.series.items():
                val = row.get(k) if valid else None
                v.setText(
                    f"{val:.1f}" + (" %" if k == "cpu" else " GiB")
                    if finite(val)
                    else "—"
                )
                plot.cursor = water
                plot.update()
            self.sampled.setText(
                (
                    tr("最近采样")
                    + "  "
                    + moment(row["stamp"])
                    + "  ·  "
                    + str(len(s.cfg["items"]))
                    + " "
                    + tr("个进程")
                )
                if valid
                else tr("该时段没有进程采样")
            )
        self.update_log()
        self.status()

    def status(self):
        s = self.state
        if not s:
            return
        alert = list(s.unresolved.values())
        offline = not self.live
        down = self.live and not self.online
        errs = [tr(v) for v in s.errors.values() if v]
        if down:
            errs = [tr("SSH 已中断，显示最后确认的数据。")]
        elif self.source and self.source.failure:
            errs.append(tr(self.source.failure))
        self.message.setVisible(bool(errs))
        self.message.setText("   ·   ".join(errs))
        running = s.current.get("rows", [])
        alive = sum(x.get("state") == "alive" for x in running)
        bound = len(s.cfg["items"])
        unknown = (
            down
            or "sample" in s.errors
            or "connection" in s.errors
            or any(p.get("state") == "unknown" for p in running)
        )
        status = (
            "离线回放"
            if offline
            else "连接中断"
            if down
            else "已暂停"
            if not s.active
            else "有异常"
            if alert
            else "采样不完整"
            if errs
            else "等待关联"
            if not bound
            else "等待采样"
            if not running
            else "等待确认"
            if alive != bound
            else "监控中"
        )
        finish = s.last or self.group.metadata.get("created", 0)
        elapsed = (finish if offline or not s.active or down else time.time()) - s.since
        values = [
            self.group.origin or tr("本地导入"),
            f"{self.pos if self.wall is not None else self.current_step:,}"
            if self.tags and (self.wall is None or self.pos is not None)
            else "—",
            duration(elapsed) if elapsed > 0 else "—",
            str(bound) if bound else tr("未关联"),
            tr(status),
        ]
        for i, stat in self.stats:
            stat.setText(values[i])
            if i == 4:
                tint(stat, RED if alert else TEAL if status == "监控中" else GRAY)
        if not self.tags:
            self.metric_status.setText(
                tr("归档内没有标量指标" if offline else "等待首次指标写入")
            )
            self.metric_hint.setText(tr("其他已关联的数据源可以独立查看。"))
            ready = [
                str(
                    self.group.metadata.get("event_count", 0)
                    if offline
                    else getattr(self.source, "files", 0)
                ),
                str(bound) if bound else tr("未关联"),
                tr("已读取") if s.log.lines else "—",
                "v" + str(s.versions[-1]["version"]) if s.versions else "—",
            ]
            for w, v in zip(self.readiness, ready):
                w.setText(v)
        if not self.series:
            self.wait_resource.setText(
                tr(
                    "没有有效的进程资源读数"
                    if s.history
                    else "归档内没有关联进程采样"
                    if offline
                    else "等待进程采样"
                    if bound
                    else "存在多个候选进程"
                    if s.suggestions
                    else "尚未关联训练进程"
                )
            )
            self.reason.setText(
                tr(
                    "历史运行不会使用当前服务器的资源数据。"
                    if offline
                    else "只统计选中的训练进程，支持多卡和分布式任务。"
                )
            )
        self.events.setText(
            tr("异常事件")
            + "  ·  "
            + str(
                sum(not e.get("reviewed") and e["kind"] != "params" for e in s.events)
            )
        )
        resource = any(e["kind"] in ("vram", "rss", "cpu") for e in alert)
        health = any(e["kind"] in ("invalid", "stall", "silent") for e in alert)
        checks = [
            (
                tr("未知")
                if unknown
                else f"{alive} / {bound}"
                if running
                else tr("未关联")
                if not bound
                else tr("等待采样"),
                TEAL if not unknown and running and alive == bound else GRAY,
            ),
            (
                tr("检测到异常")
                if health
                else tr("评估或保存中")
                if s.evaluating
                else tr("已归档")
                if self.tags and offline
                else tr("已同步")
                if self.tags and s.last_metric and not down
                else tr("等待数据"),
                RED if health else TEAL if self.tags and not down else GRAY,
            ),
            (
                tr("持续超限")
                if resource
                else tr("未知")
                if unknown
                else tr("未启用")
                if not any(s.cfg[k] for k in ("vram", "rss", "cpu"))
                else tr("未归档")
                if offline and not running
                else tr("未关联")
                if not bound
                else tr("等待采样")
                if not running
                else tr("持续检查")
                if not offline
                else tr("已归档"),
                RED if resource else GRAY if unknown or not running else TEAL,
            ),
        ]
        for target, (name, col) in zip(self.conditions, checks):
            target.setText(name)
            tint(target, col)

    def update_log(self):
        s = self.state
        if not self.log_edit:
            self.log_hint.setText(
                tr(
                    "归档中未保存日志原文。"
                    if not self.live
                    else "等待文件追加内容"
                    if s.cfg["log"]
                    else "可选择任意可读文本日志，实时查看新增内容。"
                )
            )
            return
        hint = (
            tr("已归档")
            if not self.live
            else tr("归档时保存片段")
            if s.cfg["archive_log"]
            else tr("仅查看，不保存正文")
        )
        if self.live:
            following = self.follow and self.wall is None
            caption = tr("暂停跟随" if following else "继续跟随")
            if self.pause_log.text() != caption:
                self.pause_log.setText(caption)
                self.pause_log.setAccessibleName(caption)
                self.pause_log.setIcon(icon("pause" if following else "play", BLUE))
        if self.wall is not None:
            records = s.log.nearby(self.wall)
            text = present_text(records)
            if self.log_edit.toPlainText() != text:
                self.log_edit.setPlainText(text)
            self.log_hint.setText(
                tr("按接收时间定位") if records else tr("该时段没有已读日志")
            )
            self.log_serial = -1
            return
        if self.follow or self.log_serial == -1:
            if self.log_serial != s.log.serial:
                self.log_edit.setPlainText(present_text(list(s.log.lines)[-240:]))
                self.log_edit.moveCursor(QTextCursor.End)
                self.log_serial = s.log.serial
            self.log_hint.setText(
                (tr("已裁剪") + "  ·  " if s.log.clipped else "") + hint
            )
        else:
            self.log_hint.setText(
                tr("已暂停跟随")
                + "  ·  "
                + tr("{0} 行新增").format(max(0, s.log.serial - self.log_serial))
            )

    def pause(self):
        if self.live and self.follow and self.wall is None:
            self.follow = False
            self.update_log()

    def toggle_follow(self):
        if self.wall is not None:
            self.latest()
            return
        self.follow = not self.follow
        self.update_log()

    def move(self, step, follow=False):
        if self.tags and self.sequence:
            self.seek(
                min(
                    (i for i, p in enumerate(self.sequence) if p[0] is not None),
                    key=lambda i: abs(self.sequence[i][0] - step),
                )
            )
            if follow:
                self.latest()

    def move_wall(self, wall):
        if self.sequence:
            self.seek(
                min(
                    range(len(self.sequence)),
                    key=lambda i: abs(self.sequence[i][1] - wall),
                )
            )

    def seek(self, i):
        if not 0 <= i < len(self.sequence):
            return
        self.pos, self.wall, _ = self.sequence[i]
        if self.pos is None and self.tags:
            # Reuse only a nearby observed step. Never project across silent stretches.
            closest = min(
                (p for p in self.sequence if p[0] is not None),
                key=lambda p: abs(p[1] - self.wall),
                default=None,
            )
            if closest and abs(closest[1] - self.wall) <= 30:
                self.pos = closest[0]
        if self.slider:
            self.slider.blockSignals(True)
            self.slider.setValue(i)
            self.slider.blockSignals(False)
        self.position()

    def latest(self):
        self.pos = self.wall = None
        self.follow = True
        if self.timer.isActive():
            self.toggle()
        self.data()

    def advance(self):
        if self.slider.value() >= self.slider.maximum():
            self.toggle()
        else:
            self.slider.setValue(self.slider.value() + 1)

    def toggle(self):
        if self.timer.isActive():
            self.timer.stop()
            self.play.setText(tr("回放"))
        else:
            if self.slider.value() == self.slider.maximum():
                self.slider.setValue(0)
            self.timer.start(200)
            self.play.setText(tr("暂停"))

    def hideEvent(self, event):
        if self.timer.isActive():
            self.toggle()
        super().hideEvent(event)
