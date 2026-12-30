"""Experiment evidence and acknowledgement are independent of host policy actions."""

import posixpath
import time

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QPlainTextEdit, QSizePolicy, QSplitter, QWidget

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
    label,
    layout,
    line,
    tone,
)

from .analysis import default_metric, pretty
from .charts import Plot
from .controls import choice, scroller
from .monitor import RunPage, param_grid, raw_points, trace
from .run_dialogs import heading, log_style, log_view, moment, parameters, present_text
from .runstate import CATEGORIES, TITLES


def title(event):
    text = tr(TITLES[event["kind"]])
    if event["kind"] == "vram":
        return "GPU " + event["scope"] + "  " + text
    if event["kind"] == "exit":
        return "PID " + event["scope"] + "  " + text
    return text


def status(event):
    if event["kind"] == "params":
        return tr("已记录")
    return tr("已复核") if event["reviewed"] else tr("待复核")


class Incidents(RunPage):
    def __init__(self, lab):
        super().__init__(lab)
        self.scope = "all"
        self.opened = bool(lab.selected_incident)
        self.selected = lab.selected_incident
        self.mode = None
        self.body.setSpacing(8)

    def buttons(self, head):
        head.addStretch()
        if self.key:
            button(
                head,
                tr("训练监控"),
                lambda: self.navigate("monitor"),
                "link",
                "network",
            )
            if self.live:
                self.needs_config = button(
                    head, tr("健康规则"), lambda: self.configure(2), "", "controls"
                )

    def refresh(self, force=False):
        if not self.prepare():
            return
        events = self.state.events
        stamp = (
            self.state.id,
            self.run,
            bool(events),
            self.online,
            self.scope,
            self.state.batch,
            tuple(self.tags) if not events else (),
            self.readings if not events else (),
            bool(self.state.log.lines) if not events else False,
        )
        updated = list((e["id"], e["reviewed"], e["recovered"]) for e in events)
        if stamp != self.stamp or force:
            self.stamp = stamp
            clear(self.body)
            self.mode = None
            self.revision = None
            if events:
                self.make_list()
            else:
                self.empty()
        if not events:
            self.health()
            return
        if self.revision != updated or force:
            self.revision = updated
            self.populate()
        else:
            self.update_chart()

    def empty(self):
        """Show what was actually observed, even before the first incident."""
        self.preview = []
        self.tip_log = None
        self.preview_stamp = None
        top = frame(self.body, "card", True, (16, 12, 16, 12), 5)
        head = heading(top, "运行健康概览", "radar")
        head.addStretch()
        self.sample = label(head, "", 12, GRAY)
        self.summary = label(top, "", 17, INK, 650, wrap=True)
        self.explain = label(top, "", 13, GRAY, wrap=True)
        row = frame(self.body, vertical=self.narrow)
        info = frame(row, "card", True, 14, 6, 1)
        title_bar = heading(info, "监控数据", "layers")
        title_bar.addStretch()
        if self.live:
            button(
                title_bar, tr("监控配置"), self.configure, "link", "controls"
            ).setEnabled(self.online)
        line(info)
        self.coverage = []
        for name, glyph in [
            ("进程存活", "tasks"),
            ("训练指标", "chart"),
            ("进程资源", "gpu"),
            ("超参数", "controls"),
            ("训练日志", "log"),
        ]:
            lane = frame(info, pad=(2, 3, 2, 3))
            heading(lane, name, glyph)
            value = label(lane, "", 13, INK, 500, 1, wrap=True)
            value.setAlignment(Qt.AlignVCenter | Qt.AlignRight)
            self.coverage.append(value)
        info.addStretch()
        meta = frame(row, "card", True, 14, 6, 1)
        self.recorded_rules = self.live or self.run in self.group.metadata.get(
            "observations", {}
        )
        bar = heading(
            meta, "健康规则" if self.recorded_rules else "归档内容", "controls"
        )
        bar.addStretch()
        self.rule_status = label(bar, "", 12, GRAY)
        line(meta)
        self.rule_rows = []
        names = (
            (
                "单张 GPU 显存占比",
                "进程内存合计",
                "进程 CPU 合计",
                "连续超限时间",
                "训练步数或指标停滞",
            )
            if self.recorded_rules
            else ("实验名称", "服务器", "运行", "事件文件", "归档时间")
        )
        for name in names:
            lane = frame(meta, pad=(2, 3, 2, 3))
            label(lane, tr(name), 13, GRAY)
            value = label(lane, "", 13, INK, 550, 1, wrap=True)
            value.setAlignment(Qt.AlignVCenter | Qt.AlignRight)
            self.rule_rows.append(value)
        meta.addStretch()

        # Preview real data only. No invented thresholds for older archives.
        if self.tags or self.readings:
            plots = frame(self.body, gap=9, stretch=1)
            if self.tags:
                first = default_metric(self.tags)
                other = [tag for tag in self.tags if tag != first]
                keys = [first]
                if other:
                    keys.append(
                        next((t for t in other if "loss" in t.lower()), other[0])
                    )
            else:
                keys = self.readings[:2]
            for k, color in zip(keys, (BLUE, TEAL)):
                column = frame(plots, "card", True, (14, 10, 14, 10), 6, 1)
                column.parentWidget().setSizePolicy(
                    QSizePolicy.Ignored, QSizePolicy.Preferred
                )
                name = (
                    k
                    if self.tags
                    else tr(
                        {"vram": "GPU 显存", "rss": "内存 RSS", "cpu": "CPU 占用"}[k]
                    )
                )
                head = frame(column)
                label(head, name, 13, INK, 600, 1)
                amount = label(head, "", 14, color, 650)
                plot = Plot(axis="time")
                plot.setAccessibleName(name)
                plot.picked.connect(self.open_time)
                column.addWidget(plot, 1)
                self.preview.append((k, plot, amount, color))
        elif self.state.log.lines:
            logs = frame(self.body, "card", True, 12, 7, 1)
            heading(logs, "训练日志", "log").addStretch()
            self.tip_log = QPlainTextEdit()
            log_style(self.tip_log)
            logs.addWidget(self.tip_log, 1)
        else:
            self.body.addStretch()
        foot = frame(self.body, pad=(4, 2, 4, 2))
        label(
            foot,
            tr("事件只关联此运行，主机级规则可在服务器工作区查看。"),
            12,
            GRAY,
            stretch=1,
            wrap=True,
        )
        if not self.live:
            button(
                foot,
                tr("数据分析"),
                lambda: self.lab.create_view([self.key]),
                "link",
                "layers",
            )

    def open_time(self, when):
        self.navigate("monitor")
        target = self.lab.page
        if (
            getattr(target, "run", None) == self.run
            and getattr(target, "key", None) == self.key
        ):
            target.move_wall(when)

    def health(self):
        s = self.state
        rows = s.current.get("rows", [])
        latest = max(
            (self.group.points[self.run, tag][-1][1] for tag in self.tags), default=0
        )
        stamp = max(s.last, latest, s.log.lines[-1][1] if s.log.lines else 0)
        self.sample.setText(
            tr("最近记录") + "  " + moment(stamp, True) if stamp else ""
        )
        trouble = self.live and (
            not self.online or s.errors or getattr(self.source, "failure", "")
        )
        summary = (
            "采样不完整"
            if trouble
            else "暂无异常事件"
            if stamp or not self.live
            else "等待监控数据"
        )
        self.summary.setText(tr(summary))
        self.explain.setText(
            tr(
                "仅显示归档时保存的证据。"
                if not self.live
                else "SSH 已中断，显示最后确认的数据。"
                if not self.online
                else "监控已暂停"
                if not s.active
                else "参数变更、持续超限和训练异常将在此处按时间记录。"
            )
        )
        vals = [
            f"{sum(x['state'] == 'alive' for x in rows)} / {len(rows)}"
            if rows
            else tr("等待采样" if s.cfg["items"] and self.live else "未关联"),
            f"{len(self.tags)}  " + tr("指标")
            if self.tags
            else tr("等待首次指标写入")
            if self.live
            else "—",
            f"{len(s.history)} " + tr("个采样点")
            if self.readings
            else tr("没有有效的进程资源读数" if s.history else "暂无进程采样"),
            "v"
            + str(s.versions[-1]["version"])
            + "  ·  "
            + moment(s.versions[-1]["stamp"])
            if s.versions
            else tr("暂无超参数记录"),
            posixpath.basename(s.cfg["log"]) or tr("已读取")
            if s.log.lines
            else tr("等待文件追加内容")
            if self.live and s.cfg["log"]
            else tr("未选择")
            if self.live
            else tr("未归档"),
        ]
        for target, val in zip(self.coverage, vals):
            target.setText(val)
        if self.recorded_rules:
            self.rule_status.setText(
                tr("离线回放") if not self.live else self.info.text()
            )
            cfg = s.cfg
            readings = [
                f"> {cfg[key]} {unit}" if cfg[key] else tr("未启用")
                for key, unit in (("vram", "%"), ("rss", "GiB"), ("cpu", "%"))
            ]
            readings.extend(
                (
                    f"{cfg['duration']} s",
                    f"{cfg['stall']} s" if cfg["stall"] else tr("未启用"),
                )
            )
        else:
            readings = [
                self.group.name,
                self.group.origin or tr("本地导入"),
                self.run if self.run != "." else tr("根目录"),
                str(self.group.metadata.get("event_count", "—")),
                moment(self.group.metadata.get("created", 0), True),
            ]
        for field, text in zip(self.rule_rows, readings):
            field.setText(text)
        signature = (
            s.revision,
            id(self.group.points) if self.tags else None,
            s.log.serial,
            getattr(self.source, "timestamp", 0),
        )
        if self.preview_stamp != signature:
            self.preview_stamp = signature
            for k, plot, amount, color in self.preview:
                if self.tags:
                    seq = raw_points(self.group.points[self.run, k], 0, False)
                    suffix = ""
                else:
                    seq = trace(s.history, k, s.cfg["interval"])
                    suffix = " %" if k == "cpu" else " GiB"
                amount.setText(
                    pretty(seq[-1][1]) + suffix
                    if seq and seq[-1][1] is not None
                    else "—"
                )
                plot.data([(k, color, seq)])
            if self.tip_log:
                self.tip_log.setPlainText(present_text(list(s.log.lines)[-60:]))

    def make_list(self):
        self.split = QSplitter(Qt.Horizontal)
        self.split.setChildrenCollapsible(False)
        self.split.setHandleWidth(9)
        self.body.addWidget(self.split, 1)
        wrappers = [QWidget(), QWidget()]
        for w in wrappers:
            w.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
            self.split.addWidget(w)
        self.left, self.right = wrappers
        self.split.setSizes([325, 690])
        self.split.setStretchFactor(0, 0)
        self.split.setStretchFactor(1, 1)
        self.left.setMinimumWidth(285)
        self.right.setMinimumWidth(360)
        box = frame(layout(self.left), "card", True, 12, 8, 1)
        top = heading(box, "运行时间线", "clock")
        self.count = label(top, "", 12, GRAY, stretch=1)
        self.count.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        row = frame(box, gap=2)
        self.switches = {}
        for code, name in [("all", "全部"), ("open", "待复核"), ("params", "参数变更")]:
            b = choice(
                row,
                tr(name),
                lambda code=code: self.filter_by(code),
                self.scope == code,
            )
            self.switches[code] = b
            row.setStretchFactor(b, 1)
        self.list_scroll, self.rows = scroller(box)
        self.rows.setSpacing(6)
        self.detail_box = frame(
            layout(self.right), "card", True, (14, 10, 14, 10), 7, 1
        )
        if self.narrow:
            button(self.detail_box, tr("返回事件列表"), self.back, "link", "left")
        self.detail_scroll, self.content = scroller(self.detail_box)
        self.content.setAlignment(Qt.AlignmentFlag(0))
        self.footer = frame(self.detail_box)
        self.mode = "events"

    def filter_by(self, scope):
        self.scope = scope
        self.opened = False
        self.refresh(True)

    def back(self):
        self.opened = False
        self.right.hide()
        self.left.show()

    def populate(self):
        clear(self.rows)
        events = self.state.events
        self.filtered = [
            e
            for e in events
            if self.scope == "all"
            or (self.scope == "params" and e["kind"] == "params")
            or (self.scope == "open" and not e["reviewed"] and e["kind"] != "params")
        ]
        self.count.setText(tr("{0} 条记录").format(len(self.filtered)))
        self.links = {}
        if not self.filtered:
            label(self.rows, tr("没有符合筛选条件的事件"), 13, GRAY, wrap=True)
            if not self.narrow:
                clear(self.content)
                clear(self.footer)
                label(
                    self.content, tr("没有符合筛选条件的事件"), 14, GRAY, wrap=True
                ).setAlignment(Qt.AlignCenter)
                button(
                    self.footer, tr("显示全部"), lambda: self.filter_by("all"), "link"
                )
            self.back() if self.narrow else None
            return
        for event in self.filtered:
            key = event["id"]
            top = frame(self.rows, "card", True, (10, 7, 10, 7), 2)
            panel = top.parentWidget()
            row = frame(top)
            category = CATEGORIES.get(event["kind"], "训练健康")
            col = (
                VIOLET
                if event["kind"] == "params"
                else TEAL
                if event["recovered"]
                else RED
            )
            label(row, tr(category), 12, col, 600, 1)
            label(row, moment(event["stamp"]), 12, GRAY)
            action = button(
                top,
                title(event).replace("&", "&&"),
                lambda event=event: self.choose(event),
                "link",
            )
            action.setStyleSheet(
                "text-align:left;padding:0;font-weight:600;color:" + tone(INK)
            )
            row = frame(top)
            label(row, self.subtitle(event), 12, GRAY, stretch=1)
            label(
                row, status(event), 12, BLUE if event["kind"] == "params" else GRAY, 500
            )
            panel.setCursor(Qt.PointingHandCursor)
            panel.mouseReleaseEvent = lambda e, item=event: (
                self.choose(item) if e.button() == Qt.LeftButton else None
            )
            self.links[key] = panel
        self.choose(
            next(
                (e for e in self.filtered if e["id"] == self.selected), self.filtered[0]
            ),
            self.opened,
        )

    def subtitle(self, event):
        k = event["kind"]
        if k == "params":
            return " · ".join(list(event["changes"])[:3])
        if k == "vram":
            return f"{event['used'] / 1024:.1f} / {event['total'] / 1024:g} GiB"
        if event.get("superseded"):
            return tr("监控规则已变更")
        if event.get("recovered"):
            return tr("已恢复") + " " + moment(event["recovered"])
        return "Step " + str(
            event.get("invalid_step", event["step"])
            if event["step"] is not None
            else "—"
        )

    def choose(self, event, open_detail=True):
        self.opened = open_detail
        self.selected = self.lab.selected_incident = event["id"]
        for identity, w in self.links.items():
            w.setStyleSheet(
                "QFrame#card{border:1px solid "
                + tone(BLUE)
                + "; background:rgba(70,109,245,22);border-radius:10px}"
                if identity == self.selected
                else ""
            )
        self.right.setVisible(not self.narrow or self.opened)
        self.left.setVisible(not self.narrow or not self.opened)
        box = self.content
        clear(box)
        clear(self.footer)
        self.detail_scroll.verticalScrollBar().setValue(0)
        self.event = event
        self.chart = None
        kind = event["kind"]
        top = frame(box)
        label(top, title(event), 18, INK, 650, 1, wrap=True)
        label(top, status(event), 12, BLUE, 600)
        step = event.get("invalid_step", event["step"])
        label(
            box,
            "  ·  ".join(
                [
                    self.group.origin or tr("本地导入"),
                    moment(event["stamp"], True),
                    "Step " + str(step) if step is not None else self.run,
                ]
            ),
            12,
            GRAY,
            wrap=True,
        )
        line(box)
        if kind == "params":
            heading(box, "参数变更", "controls")
            for k, (old, new) in list(event["changes"].items())[:64]:
                row = frame(box)
                label(row, k, 13, INK, 550, 2)
                label(row, pretty(old), 13, GRAY, stretch=1)
                label(row, "→", 14, BLUE)
                label(row, pretty(new), 13, TEAL, 600, 1)
        else:
            stats = frame(box, gap=10)
            suffix = {
                "vram": " %",
                "cpu": " %",
                "rss": " GiB",
                "silent": " s",
                "stall": " s",
            }.get(kind, "")
            val = (
                pretty(round(event["value"], 2)) + suffix
                if suffix
                else ("NaN / Inf" if kind == "invalid" else tr("已退出"))
            )
            for text, value in (
                ("触发值", val),
                ("关联进程", " / ".join(map(str, event["pids"])) or "—"),
                (
                    "触发阈值",
                    str(event["limit"]) + suffix
                    if suffix
                    else tr("连续确认")
                    if kind == "exit"
                    else tr("非有限值"),
                ),
            ):
                lane = frame(stats, vertical=True, gap=3, stretch=1)
                lane.parentWidget().setSizePolicy(
                    QSizePolicy.Ignored, QSizePolicy.Preferred
                )
                label(lane, tr(text), 12, GRAY)
                label(lane, value, 15, BLUE if text == "触发值" else INK, 650, 1)
            if kind in ("vram", "cpu", "rss"):
                label(
                    box,
                    tr("开始超限")
                    + "  "
                    + moment(event["start"])
                    + "     ·     "
                    + tr("连续超限时间")
                    + "  "
                    + str(event["seconds"])
                    + " s",
                    12,
                    GRAY,
                )
                self.chart = Plot(axis="time", cursor=event["stamp"])
                self.chart.setMinimumHeight(123)
                box.addWidget(self.chart, 1)
            elif kind == "invalid":
                label(box, event["scope"], 14, RED, wrap=True)
            elif kind == "exit":
                label(box, tr("未检测到原进程，退出原因未知。"), 13, GRAY, wrap=True)
        if event.get("params"):
            v = event["params"]
            row = heading(box, "当时的超参数", "controls")
            label(row, "v" + str(v["version"]), 12, BLUE, stretch=1)
            button(
                row,
                tr("参数记录"),
                lambda: parameters(self, self.state, v),
                "link",
                "clock",
            )
            param_grid(box, v["values"])
        row = heading(box, "日志片段", "log")
        row.addStretch()
        self.log_button = button(
            row,
            tr("定位原文"),
            lambda: log_view(self, self.state, event["stamp"]),
            "link",
            "open",
        )
        self.log_preview = QPlainTextEdit()
        log_style(self.log_preview)
        self.log_preview.setMinimumHeight(79)
        box.addWidget(self.log_preview, 1)
        self.missing = label(box, tr("该时段没有已读日志"), 12, GRAY, wrap=True)
        self.review = label(self.footer, "", 12, GRAY, stretch=1, wrap=True)
        if kind != "params" and self.live and not event["reviewed"]:
            button(self.footer, tr("标记已复核"), self.ack, "primary", "save")
        self.update_chart()

    def update_chart(self):
        if self.mode != "events" or not self.filtered:
            return
        s, e = self.state, self.event
        if self.chart:
            k = e["kind"]
            lo, hi = e["start"] - 180, e["last"] + 120
            data = [x for x in s.history if lo <= x["stamp"] <= hi]
            rows = trace(
                data, k, s.cfg["interval"], e["scope"] if k == "vram" else None
            )
            if not any(y is not None for _, y, _, _ in rows):
                rows = [(e["stamp"], e["value"], None, 1)]
            threshold = [(t, e["limit"], None, 1) for t in (rows[0][0], rows[-1][0])]
            self.chart.data(
                [("value", BLUE, rows), ("threshold", "#D57618", threshold)]
            )
        lines = s.log.nearby(e["stamp"])
        self.missing.setVisible(not lines)
        self.log_button.setEnabled(bool(lines))
        self.log_preview.setVisible(bool(lines))
        if lines:
            raw = present_text(lines)
            if self.log_preview.toPlainText() != raw:
                self.log_preview.setPlainText(raw)
        text = (
            tr("参数更新仅记录，不触发提醒。")
            if e["kind"] == "params"
            else (
                tr("已恢复") + "  " + moment(e["recovered"], True)
                if e["recovered"]
                else tr("复核只记录处理状态。")
            )
        )
        if e["reviewed"]:
            text += "   ·   " + tr("已复核") + " " + moment(e["reviewed"])
        self.review.setText(text)

    def ack(self):
        self.event["reviewed"] = time.time()
        self.state.changed()
        self.lab.sampling.save(self.state, True)
        self.refresh(True)
