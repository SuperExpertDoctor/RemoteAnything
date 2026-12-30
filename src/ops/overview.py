"""Incident-free view, scoped to the server and the latest local sample."""

import time
from html import escape

from PySide6.QtCore import QEvent, Qt, QTimer
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import (
    QAbstractButton,
    QBoxLayout,
    QFrame,
    QScrollArea,
    QSizePolicy,
)

from i18n import tr
from visual import (
    BLUE,
    GRAY,
    INK,
    RED,
    TEAL,
    button,
    clear,
    frame,
    icon,
    label,
    layout,
    line,
    tone,
)

from . import domain
from .views import duration, open_settings


class RuleToggle(QAbstractButton):
    """The checked state comes from the saved rule, including after cancellation."""

    def __init__(self, box, rule, action):
        super().__init__()
        self.setCheckable(True)
        self.setChecked(rule["enabled"])
        self.setFixedSize(42, 32)
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.StrongFocus)
        title = tr("停用规则" if rule["enabled"] else "启用规则")
        if not rule["server"]:
            title += " · " + tr("所有连接")
        self.setAccessibleName(title + " · " + tr(rule["name"]))
        self.setToolTip(title)
        self.clicked.connect(lambda: action(rule))
        box.addWidget(self)

    def nextCheckState(self):
        pass

    def paintEvent(self, event):
        with QPainter(self) as painter:
            painter.setRenderHint(QPainter.Antialiasing)
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(tone(BLUE if self.isChecked() else GRAY)))
            painter.drawRoundedRect(3, 6, 36, 20, 10, 10)
            painter.setBrush(Qt.white)
            painter.drawEllipse(22 if self.isChecked() else 6, 9, 14, 14)
            if self.hasFocus():
                painter.setPen(QColor(tone(BLUE)))
                painter.setBrush(Qt.NoBrush)
                painter.drawRoundedRect(0, 3, 41, 26, 13, 13)


class Overview(QScrollArea):
    def __init__(self, review):
        super().__init__()
        self.w, self.engine, self.n = review.w, review.engine, review.n
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.NoFrame)
        content = QFrame()
        self.setWidget(content)
        content.setAutoFillBackground(False)
        b = layout(content, True, (0, 0, 2, 0), 12)
        self.warning = label(b, "", 13, RED, wrap=True)
        self.warning.hide()
        self.banner = frame(b, "card", pad=(18, 19, 18, 19), gap=16)
        intro = frame(self.banner, gap=13, stretch=1)
        self.graphic = label(intro, "")
        self.graphic.setAlignment(Qt.AlignCenter)
        self.graphic.setFixedSize(46, 46)
        text = frame(intro, vertical=True, gap=6, stretch=1)
        self.title = label(text, "", 17, INK, 650, wrap=True)
        self.caption = label(text, "", 13, GRAY, wrap=True)
        stats = frame(self.banner, gap=18)
        self.totals = []
        for title in ("生效规则", "采样间隔", "待复核"):
            divider = QFrame()
            divider.setObjectName("line")
            divider.setFixedWidth(1)
            stats.addWidget(divider)
            item = frame(stats, vertical=True, gap=5)
            label(item, tr(title), 12, GRAY)
            self.totals.append(label(item, "—", 17, INK, 650))

        table = frame(b, "card", True, (16, 10, 16, 10), 7)
        row = frame(table)
        label(row, tr("监测规则"), 15, INK, 650, 1)
        button(row, "", review.update_rows, "icon", "refresh", tr("刷新"))
        button(
            row,
            tr("管理规则"),
            lambda: open_settings(self.w, "管理规则"),
            "link",
            "controls",
        )
        self.table = frame(table, vertical=True, gap=9)
        self.cards = frame(b, gap=12)
        coverage = frame(self.cards, "card", True, (16, 10, 16, 14), 8, 1)
        head = frame(coverage)
        label(head, tr("采样覆盖"), 15, INK, 650, 1)
        button(
            head,
            tr("采样与存储").replace("&", "&&"),
            lambda: open_settings(self.w, "采样与存储"),
            "link",
            "settings",
        )
        line(coverage)
        self.last = self.field(coverage, "最近采样")
        self.counts = self.field(coverage, "任务 / 进程")
        self.valid = self.field(coverage, "样本完整的规则")
        notifications = frame(self.cards, "card", True, (16, 10, 16, 14), 8, 1)
        head = frame(notifications)
        label(head, tr("通知与复核"), 15, INK, 650, 1)
        button(
            head,
            tr("通知设置"),
            lambda: open_settings(self.w, "异常提醒"),
            "link",
            "settings",
        )
        line(notifications)
        self.inside = self.field(notifications, "应用内弹窗")
        self.system = self.field(notifications, "系统通知")
        button(
            notifications,
            tr("查看处置记录"),
            lambda: self.w.activate(self.n, 14),
            "link",
            "log",
        )
        b.addStretch()
        self.rendered = None
        self.timer = QTimer(self)
        self.timer.setInterval(1000)
        self.timer.timeout.connect(self.refresh)

    @staticmethod
    def field(box, title):
        row = frame(box)
        label(row, tr(title), 13, GRAY, 400, 1, True)
        return label(row, "—", 13, INK, 600)

    def showEvent(self, event):
        super().showEvent(event)
        self.refresh()
        self.timer.start()

    def hideEvent(self, event):
        self.timer.stop()
        super().hideEvent(event)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        direction = (
            QBoxLayout.TopToBottom if self.viewport().width() < 760 else QBoxLayout.LeftToRight
        )
        self.banner.setDirection(direction)
        self.cards.setDirection(direction)
        self.refresh()

    def eventFilter(self, watched, event):
        if event.type() == QEvent.Resize and watched.property("ruleTitle"):
            watched.setText(
                watched.fontMetrics().elidedText(
                    watched.accessibleName(), Qt.ElideMiddle, event.size().width()
                )
            )
        return super().eventFilter(watched, event)

    def refresh(self):
        cfg = self.engine.config
        endpoint = self.w.log_key(self.n)
        rules = [
            r for r in self.engine.rules if not r["server"] or r["server"] == endpoint
        ]
        active = [r for r in rules if r["enabled"]]
        compact = self.viewport().width() < 735
        signature = ([(r["id"], r["version"], r["enabled"]) for r in rules], compact)
        if self.rendered != signature:
            self.rendered = signature
            self.show_rules(rules, compact)

        state = self.engine.states.get(self.n)
        if state and (state.key != endpoint or state.generation != self.n.generation):
            state = None
        touched = state.touched if state and state.frame else 0
        fresh = touched and 0 <= time.time() - touched <= max(
            2.5 * cfg["interval"], cfg["interval"] + 6
        )
        complete = bool(
            self.n.active
            and fresh
            and state.frame.get("complete")
            and state.frame.get("boot")
            and not state.error
        )
        coverage = state.policy.coverage if complete else {}
        covered = sum(
            0 < good == total
            for good, total in (coverage.get(r["id"], (0, 0)) for r in active)
        )
        if not self.n.active:
            status = "未连接"
        elif state and state.error:
            status = "采样不完整" if touched else "采样失败"
        elif not touched:
            status = "等待服务器采样"
        elif not fresh:
            status = "样本已过期"
        elif not complete:
            status = "采样不完整"
        elif active and not any(coverage.get(r["id"], (0, 0))[1] for r in active):
            status = "等待匹配对象"
        elif covered < len(active):
            status = "采样覆盖不完整"
        else:
            status = "采样正常"
        healthy = bool(active and status == "采样正常")
        if not active:
            title = "尚未启用监测规则"
            caption = tr(status) + " · " + tr("启用规则后才会判断异常。")
        elif healthy:
            title = "暂未发现异常"
            caption = (
                tr(status)
                + " · "
                + tr("最近采样")
                + " "
                + time.strftime("%H:%M:%S", time.localtime(touched))
            )
        else:
            title = status
            caption = tr("缺失的样本不计入持续时间，无法确认是否存在异常。")
        self.title.setText(tr(title))
        self.caption.setText(caption)
        color = TEAL if healthy else BLUE if not active else GRAY
        if self.graphic.property("statusColor") != color:
            self.graphic.setProperty("statusColor", color)
            self.graphic.setPixmap(
                icon("radar" if active else "bell", color, 25).pixmap(25, 25)
            )
            tint = QColor(tone(color))
            self.graphic.setStyleSheet(
                f"background:rgba({tint.red()},{tint.green()},{tint.blue()},22);border-radius:13px"
            )
        self.totals[0].setText(f"{len(active)} / {len(rules)}")
        self.totals[1].setText(str(cfg["interval"]) + " s")
        self.totals[2].setText("0" if active else "—")
        self.last.setText(
            time.strftime("%m-%d  %H:%M:%S", time.localtime(touched))
            if touched
            else "—"
        )
        self.counts.setText(
            f"{len(state.groups.get('job', []))} / {len(state.groups.get('pid', []))}"
            if complete
            else "—"
        )
        self.valid.setText(f"{covered} / {len(active)}" if complete and active else "—")
        on = self.w.preferences.value("notify/POLICY", True, type=bool)
        self.inside.setText(tr("已启用" if on and cfg["popup"] else "未启用"))
        self.system.setText(tr("已启用" if on and cfg["system_popup"] else "未启用"))

    def show_rules(self, rules, compact):
        clear(self.table)
        if not rules:
            line(self.table)
            label(self.table, tr("没有适用于此服务器的规则。"), 13, GRAY, wrap=True)
            return
        if not compact:
            head = frame(self.table, pad=(0, 4, 0, 4), gap=12)
            label(head, tr("规则名称"), 12, GRAY, 500, 5)
            label(head, tr("触发条件"), 12, GRAY, 500, 6)
            label(head, tr("持续时间"), 12, GRAY, 500).setFixedWidth(86)
            label(head, tr("状态"), 12, GRAY, 500).setFixedWidth(72)
            action = label(head, tr("操作"), 12, GRAY, 500)
            action.setFixedWidth(80)
            action.setAlignment(Qt.AlignCenter)
        ordered = sorted(rules, key=lambda r: not r["enabled"])
        for rule in ordered[:12]:
            line(self.table)
            row = frame(self.table, pad=(0, 6, 0, 6), gap=12)
            title = frame(row, gap=9, stretch=5)
            symbol = label(title, "")
            symbol.setFixedSize(32, 32)
            symbol.setAlignment(Qt.AlignCenter)
            metric = rule["conditions"][0][0]
            glyph = {
                "cards": "gpu",
                "vram": "gpu",
                "rss": "layers",
                "disk": "folder",
            }.get(metric, "chart")
            symbol.setPixmap(icon(glyph, BLUE, 18).pixmap(18, 18))
            symbol.setStyleSheet("background:rgba(83,117,227,22);border-radius:9px")
            name = frame(title, vertical=True, gap=3, stretch=1)
            caption = label(name, tr(rule["name"]), 14, INK, 600)
            caption.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
            caption.setAccessibleName(caption.text())
            caption.setToolTip("<qt>" + escape(caption.text()) + "</qt>")
            caption.setProperty("ruleTitle", True)
            caption.installEventFilter(self)
            scope = tr(domain.SCOPES[rule["scope"]])
            action = tr(domain.ACTIONS[rule["action"]])
            label(
                name,
                scope + " · " + action,
                12,
                RED if rule["action"] == "stop" else GRAY,
                wrap=True,
            )
            condition = domain.describe(rule, tr)
            hold = duration(rule["hold"])
            if compact:
                label(name, condition + " · " + hold, 13, INK, wrap=True)
            else:
                label(row, condition, 13, INK, 500, 6, True)
                label(row, hold, 13, INK, wrap=True).setFixedWidth(86)
                enabled = rule["enabled"]
                label(
                    row,
                    tr("已启用" if enabled else "未启用"),
                    13,
                    TEAL if enabled else GRAY,
                ).setFixedWidth(72)
            actions = frame(row, gap=4)
            actions.parentWidget().setFixedWidth(80)
            RuleToggle(actions, rule, self.toggle)
            button(
                actions,
                "",
                lambda r=rule: self.edit(r),
                "icon",
                "controls",
                tr("规则详情"),
            )
        if len(rules) > 12:
            button(
                self.table,
                tr("查看全部规则"),
                lambda: open_settings(self.w, "管理规则"),
                "link",
                "right",
            )

    def toggle(self, rule):
        from .settings import toggle_rule

        toggle_rule(self.w, rule)
        self.refresh()

    def edit(self, rule):
        from .settings import rule_editor

        def apply(changed):
            if rule in self.engine.rules:
                self.engine.set_rules(
                    [changed if r == rule else r for r in self.engine.rules]
                )
                self.refresh()

        rule_editor(self, rule, apply)
