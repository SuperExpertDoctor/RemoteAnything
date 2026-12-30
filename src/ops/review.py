"""Incident investigation. The list, timeline and action footer refer to a stable event ID."""

import time

from PySide6.QtCore import QEvent, QPointF, QRectF, QSize, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QLinearGradient, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QBoxLayout,
    QFrame,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPlainTextEdit,
    QScrollArea,
    QSizePolicy,
    QSplitter,
    QStyle,
    QStyledItemDelegate,
    QWidget,
)
from shiboken6 import isValid

import visual as ui
from i18n import tr
from visual import (
    BLUE,
    GRAY,
    INK,
    RED,
    TEAL,
    VIOLET,
    badge,
    button,
    frame,
    label,
    layout,
    line,
    tone,
)

from . import domain, store
from .overview import Overview
from .views import (
    combo,
    dialog,
    duration,
    live_detail,
    open_settings,
    outcome_text,
    run_dialog,
    ts,
)

PENDING = store.PENDING
AMBER = "#CE7C15"


def ink(status):
    if status == "等待退出":
        return RED
    if status in PENDING:
        return "#F0A634" if ui.DARK else "#AF600D"
    return TEAL if status in ("已恢复", "已结束", "已复核") else GRAY


def summary(e, idx=0):
    r = e["rules"][idx]
    facts = e.get("proof", {}).get(r["id"], e)
    metric, op, bound = next(
        (
            v
            for v in r["conditions"]
            if facts["data"].get(v[0]) is not None
            and domain.OPS[v[1]](facts["data"][v[0]], v[2])
        ),
        r["conditions"][0],
    )
    value = facts["data"].get(metric)
    series = (
        facts.get("trend", [])
        if facts.get("metric", r["conditions"][0][0]) == metric
        else []
    )
    return facts, metric, op, bound, value, series


def number(v):
    return "—" if v is None else f"{v:,.2f}".rstrip("0").rstrip(".")


def pill(row, s):
    w = badge(row, s, 0)
    color = QColor(tone(ink(s)))
    w.setStyleSheet(
        f"color:{color.name()};font-size:12px;font-weight:600;background:rgba({color.red()},{color.green()},{color.blue()},24);border-radius:6px;padding:4px 9px"
    )
    return w


class EventDelegate(QStyledItemDelegate):
    """Paint only visible event rows, without a QObject tree per event."""

    def sizeHint(self, opt, index):
        return QSize(200, 92)

    def paint(self, p, opt, index):
        e = index.data(Qt.UserRole)
        if not e:
            return
        p.save()
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(opt.rect).adjusted(1, 2, -2, -3)
        width = r.width()
        left, top = r.left(), r.top()
        active = bool(opt.state & QStyle.State_Selected)
        if active or opt.state & QStyle.State_MouseOver:
            p.setBrush(QColor(74, 117, 246, 26 if active else 12))
            p.setPen(QPen(QColor(84, 124, 247, 166 if active else 0), 1))
            p.drawRoundedRect(r, 9, 9)

        def write(txt, x, y, w, c=INK, sz=13, bold=False, align=Qt.AlignLeft):
            font = QFont(opt.font)
            font.setPixelSize(sz)
            font.setWeight(QFont.DemiBold if bold else QFont.Normal)
            p.setFont(font)
            p.setPen(QColor(tone(c)))
            txt = p.fontMetrics().elidedText(txt, Qt.ElideRight, max(4, int(w)))
            p.drawText(QRectF(left + x, top + y, w, 21), align | Qt.AlignVCenter, txt)

        c = ink(e["status"])
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(tone(c)))
        p.drawEllipse(QPointF(left + 14, top + 20), 3.6, 3.6)
        write(tr(e["title"]), 25, 9, width - 79, INK, 13, True)
        write(
            time.strftime("%H:%M", time.localtime(e["stamp"])),
            width - 50,
            9,
            40,
            GRAY,
            11,
            False,
            Qt.AlignRight,
        )
        write(e["task"] + "  ·  " + tr(e["member"]), 13, 32, width - 26, GRAY, 12)
        _, metric, _, _, value, series = summary(e)
        unit = tr(domain.METRICS[metric][1])
        write(number(value) + " " + unit, 13, 55, min(106, width - 107), BLUE, 13, True)
        text = tr(e["status"])
        badge_width = min(99, max(57, p.fontMetrics().horizontalAdvance(text) + 16))
        xx = width - badge_width - 11
        if len(series) >= 2 and xx > 165:
            values = [v for _, v in series if v is not None]
            if len(values) > 1:
                lo, hi = min(values), max(values)
                path = QPainterPath()
                gap = True
                for t, v in series:
                    if v is None:
                        gap = True
                        continue
                    x = (
                        left
                        + 118
                        + (xx - 131)
                        * (t - series[0][0])
                        / max(1, series[-1][0] - series[0][0])
                    )
                    y = (
                        top
                        + 66
                        - (0 if hi == lo else 16 * ((v - lo) / (hi - lo) - 0.5))
                    )
                    (path.moveTo if gap else path.lineTo)(x, y)
                    gap = False
                p.strokePath(path, QPen(QColor(tone(BLUE)), 1.45))
        color = QColor(tone(c))
        color.setAlpha(28)
        p.setPen(Qt.NoPen)
        p.setBrush(color)
        p.drawRoundedRect(QRectF(left + xx, top + 55, badge_width, 22), 6, 6)
        write(text, xx, 55, badge_width, c, 12, True, Qt.AlignHCenter)
        p.restore()


class Trend(QWidget):
    """Time-scaled evidence and threshold. Missing samples never become zeroes."""

    def __init__(self, series, bound, unit, parent=None):
        super().__init__(parent)
        self.setMinimumHeight(130)
        self.setMaximumHeight(208)
        self.setMouseTracking(True)
        self.series = series[-48:]
        self.bound = bound
        self.unit = unit
        self.at = None
        self.setAccessibleName(tr("触发前采样趋势"))

    def mouseMoveEvent(self, e):
        self.at = e.position().x()
        self.update()

    def leaveEvent(self, e):
        self.at = None
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        font = p.font()
        font.setPixelSize(11)
        p.setFont(font)
        right = self.width() - 14
        bottom = self.height() - 25
        left, top = 55, 14
        times = [s[0] for s in self.series]
        data = [v for _, v in self.series if v is not None] + [self.bound]
        delta = max(max(data) - min(data), max(data) * 0.12, 0.5)
        lo = max(0, min(data) - delta * 0.20)
        hi = max(data) + delta * 0.20

        def x(t):
            return left + (right - left) * (t - times[0]) / max(1, times[-1] - times[0])

        def y(v):
            return bottom - (bottom - top) * (v - lo) / (hi - lo)

        for i in range(4):
            v = hi - (hi - lo) * i / 3
            a = y(v)
            p.setPen(QPen(QColor(113, 138, 180, 62), 1, Qt.DashLine))
            p.drawLine(QPointF(left, a), QPointF(right, a))
            p.setPen(QColor(tone(GRAY)))
            p.drawText(
                QRectF(0, a - 9, left - 9, 18),
                Qt.AlignRight | Qt.AlignVCenter,
                f"{v:.3g}",
            )
        for i in range(3):
            pos = (times[-1] - times[0]) * i / 2 + times[0]
            txt = time.strftime("%H:%M:%S", time.localtime(pos))
            p.drawText(
                QRectF(x(pos) - i * 34, bottom + 3, 73, 20),
                [Qt.AlignLeft, Qt.AlignHCenter, Qt.AlignRight][i],
                txt,
            )
        p.setPen(QPen(QColor(AMBER), 1.5, Qt.DashLine))
        p.drawLine(QPointF(left, y(self.bound)), QPointF(right, y(self.bound)))
        color = QColor(tone(BLUE))
        grad = QLinearGradient(0, top, 0, bottom)
        grad.setColorAt(0, QColor(color.red(), color.green(), color.blue(), 63))
        grad.setColorAt(1, QColor(color.red(), color.green(), color.blue(), 3))

        def paint_segment(pts):
            if not pts:
                return
            edge = QPainterPath(pts[0])
            for point in pts[1:]:
                edge.lineTo(point)
            fill = QPainterPath(edge)
            fill.lineTo(pts[-1].x(), bottom)
            fill.lineTo(pts[0].x(), bottom)
            fill.closeSubpath()
            p.fillPath(fill, grad)
            p.strokePath(edge, QPen(color, 2))
            p.setBrush(color)
            p.setPen(QPen(QColor("#FFFFFF"), 1.2))
            p.drawEllipse(pts[-1], 3.5, 3.5)

        pts = []
        for t, v in self.series:
            if v is None:
                paint_segment(pts)
                pts = []
            else:
                pts.append(QPointF(x(t), y(v)))
        paint_segment(pts)
        if self.at is not None:
            t, v = min(self.series, key=lambda z: abs(x(z[0]) - self.at))
            p.setPen(QPen(color, 1, Qt.DotLine))
            p.drawLine(QPointF(x(t), top), QPointF(x(t), bottom))
            r = QRectF(min(max(left, x(t) - 76), right - 158), 3, 158, 23)
            p.setBrush(QColor("#253451" if ui.DARK else "#EFF4FF"))
            p.setPen(Qt.NoPen)
            p.drawRoundedRect(r, 6, 6)
            p.setPen(color)
            p.drawText(
                r,
                Qt.AlignCenter,
                time.strftime("%H:%M:%S", time.localtime(t))
                + "    "
                + number(v)
                + " "
                + self.unit,
            )
        p.end()


class Review(QFrame):
    def __init__(self, w, n):
        super().__init__()
        self.w, self.n, self.engine = w, n, w.ops
        self.engine.view = self
        self.serial = 0
        self.offset = 0
        self.locate = getattr(n, "review_selected", "")
        self.data = {}
        self.selected = getattr(n, "review_selected", "")
        n.review_selected = ""
        self.focused = bool(self.selected)
        self.current = None
        self.pending_update = False
        self.detail_id = 0
        self.metric_index = 0
        self.deadline = None
        b = layout(self, True, 0, 0)
        self.overview = None
        self.split = QSplitter(Qt.Horizontal)
        b.addWidget(self.split)
        self.split.setChildrenCollapsible(False)
        self.split.setHandleWidth(11)
        self.master = QFrame()
        self.master.setObjectName("card")
        self.master.setMinimumWidth(239)
        self.split.addWidget(self.master)
        m = layout(self.master, True, 13, 9)
        h = frame(m)
        label(h, tr("异常事件"), 15, INK, 650, 1)
        button(h, "", self.update_rows, "icon", "refresh", tr("刷新"))
        button(
            h,
            "",
            lambda: open_settings(w, "管理规则"),
            "icon",
            "controls",
            tr("管理规则"),
        )
        self.find = QLineEdit()
        self.find.setPlaceholderText(tr("搜索任务、成员或规则"))
        self.find.addAction(ui.icon("search"), QLineEdit.LeadingPosition)
        self.find.setClearButtonEnabled(True)
        m.addWidget(self.find)
        self.tabs = []
        bar = frame(m, gap=4)
        for i, name in enumerate(("全部", "待复核", "已处理")):
            btn = button(bar, tr(name), lambda i=i: self.filter(i), "link")
            btn.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
            self.tabs.append(btn)
        self.scope = 0
        self.rows = QListWidget()
        self.rows.setItemDelegate(EventDelegate(self.rows))
        self.rows.setUniformItemSizes(True)
        self.rows.setFrameShape(QFrame.NoFrame)
        self.rows.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.rows.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.rows.setStyleSheet(
            "QListWidget{border:none;background:transparent;padding:0}"
        )
        self.rows.currentItemChanged.connect(self.show_item)
        self.rows.itemClicked.connect(self.open_item)
        self.rows.itemActivated.connect(self.open_item)
        m.addWidget(self.rows, 1)
        self.rows.hide()
        self.note = label(m, tr("正在查询…"), 13, GRAY, wrap=True)
        self.note.setAlignment(Qt.AlignCenter)
        m.setStretch(m.indexOf(self.note), 1)
        self.clear_filter = button(m, tr("清除筛选"), self.unfilter, "link")
        self.clear_filter.hide()
        self.pages = frame(m)
        self.pages.parentWidget().hide()
        self.prev = button(
            self.pages, "", lambda: self.step(-100), "icon", "left", tr("上一页")
        )
        self.page = label(self.pages, "", 12, GRAY, 500, 1)
        self.page.setAlignment(Qt.AlignCenter)
        self.next = button(
            self.pages, "", lambda: self.step(100), "icon", "right", tr("下一页")
        )
        line(m)
        button(m, tr("查看处置记录"), lambda: w.activate(n, 14), "link", "log")
        self.panel = QFrame()
        self.split.addWidget(self.panel)
        body = layout(self.panel, True, 0, 8)
        self.back = button(body, tr("返回事件列表"), self.back_to_list, "link", "left")
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        body.addWidget(self.scroll, 1)
        self.foot = frame(body, "card", pad=(12, 9, 12, 9), gap=6)
        self.panel.installEventFilter(self)
        self.split.setStretchFactor(0, 0)
        self.split.setStretchFactor(1, 1)
        self.split.setSizes([310, 708])
        self.target = None
        self.last_filter = None
        self.query_timer = QTimer(self)
        self.query_timer.setSingleShot(True)
        self.query_timer.timeout.connect(self.update_rows)
        self.find.textChanged.connect(self.schedule)
        self.clock = QTimer(self)
        self.clock.timeout.connect(self.countdown)
        self.layout_for_width()
        self.update_rows()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.layout_for_width()

    def layout_for_width(self):
        compact = self.width() < 835
        self.panel.setMinimumWidth(0 if compact else 430)
        self.master.setVisible(not self.current or not compact or not self.focused)
        self.panel.setVisible(bool(self.current) and (not compact or self.focused))
        self.back.setVisible(compact)

    def eventFilter(self, watched, event):
        if watched is self.panel and event.type() == QEvent.Resize:
            self.foot.setDirection(
                QBoxLayout.TopToBottom
                if event.size().width() < 610
                else QBoxLayout.LeftToRight
            )
        return super().eventFilter(watched, event)

    def unfilter(self):
        self.find.clear()
        self.scope = self.offset = 0
        self.locate = ""
        self.update_rows()

    def back_to_list(self):
        self.focused = False
        self.layout_for_width()

    def open_item(self, _):
        if _ is not None:
            self.show_item(_)
        self.focused = True
        self.layout_for_width()

    def step(self, inc):
        self.offset = max(0, self.offset + inc)
        self.selected = ""
        self.locate = ""
        self.update_rows()

    def schedule(self, *_):
        self.offset = 0
        self.locate = ""
        self.query_timer.start(165)

    def filter(self, idx):
        if idx != self.scope:
            self.scope = idx
            self.offset = 0
            self.locate = ""
            self.update_rows()

    def update_rows(self):
        if self.engine.migrating:
            return
        if ("cases", id(self)) in self.engine.busy:
            self.pending_update = True
            return
        self.query_timer.stop()
        path = self.engine.db(self.n)
        query, scope, off, locate = (
            self.find.text(),
            self.scope,
            self.offset,
            self.locate,
        )

        def retry():
            if self.pending_update or (query, scope, off, locate) != (
                self.find.text(),
                self.scope,
                self.offset,
                self.locate,
            ):
                self.pending_update = False
                self.update_rows()
                return True

        def ready(result):
            if retry():
                return
            data, self.offset, counts = result
            self.pages.parentWidget().setVisible(counts[scope] > 100)
            self.prev.setEnabled(self.offset > 0)
            self.next.setEnabled(self.offset + 100 < counts[scope])
            self.page.setText(
                f"{1 + self.offset // 100}  /  {(counts[scope] + 99) // 100}"
            )
            self.note.hide()
            self.data = {e["id"]: e for e in data}
            self.locate = "" if locate in self.data else locate
            same = self.last_filter == (query, scope, self.offset)
            self.last_filter = (query, scope, self.offset)
            self.render_list(data, counts, same, locate)

        def failed(msg):
            if not retry():
                if self.overview:
                    self.overview.hide()
                self.split.show()
                self.back_to_list()
                self.note.show()
                self.note.setText(msg)

        if not self.engine.submit(
            ("cases", id(self)),
            lambda: store.investigate(path, off, locate, scope, query),
            ready,
            failed,
            self,
        ):
            self.query_timer.start(300)

    def render_list(self, visible, counts, same, locate):
        overview = not counts[0] and not self.find.text().strip()
        self.split.setVisible(not overview)
        if overview:
            if self.overview is None:
                self.overview = Overview(self)
                self.layout().addWidget(self.overview, 1)
            self.overview.warning.setText(tr("原事件已清理或不在当前筛选范围内"))
            self.overview.warning.setVisible(bool(locate))
            self.overview.refresh()
            self.overview.show()
        elif self.overview:
            self.overview.hide()
        for i, (btn, key, count) in enumerate(
            zip(self.tabs, ("全部", "待复核", "已处理"), counts)
        ):
            btn.setText(tr(key) + " " + (str(count) if count <= 999 else "999+"))
            btn.setAccessibleName(f"{tr(key)} {count}")
            btn.setStyleSheet(
                "QPushButton{padding:3px 3px;font-size:12px;"
                + (
                    "background:rgba(78,113,240,.13);font-weight:650;color:"
                    + tone(BLUE)
                    + ";"
                    if i == self.scope
                    else "color:" + tone(GRAY) + ";"
                )
                + "}"
            )
        y = self.rows.verticalScrollBar().value() if same else 0
        self.rows.blockSignals(True)
        self.rows.clear()
        target = 0
        for i, e in enumerate(visible):
            row = QListWidgetItem(
                tr(e["title"]) + " · " + e["task"] + " · " + tr(e["status"])
            )
            row.setData(Qt.UserRole, e)
            self.rows.addItem(row)
            if e["id"] == self.selected:
                target = i
        self.note.setVisible(not visible)
        self.clear_filter.setVisible(not visible and not overview)
        self.note.setText(
            tr("未找到匹配事件")
            if self.find.text().strip() or counts[0]
            else tr("暂无异常事件")
        )
        self.rows.setVisible(bool(visible))
        missing = locate and locate not in self.data
        self.rows.setCurrentRow(-1 if missing else target)
        self.rows.blockSignals(False)
        if visible and not missing:
            if y:
                self.rows.verticalScrollBar().setValue(y)
            else:
                self.rows.scrollToItem(self.rows.currentItem())
            self.show_item(self.rows.currentItem())
        else:
            self.empty()
            self.back_to_list()
        if missing:
            self.note.setText(tr("原事件已清理或不在当前筛选范围内"))
            self.note.show()

    def reset(self):
        self.detail_id += 1
        self.clock.stop()
        self.deadline = None
        ui.clear(self.foot)
        self.foot.parentWidget().setVisible(True)
        child = QFrame()
        old = self.scroll.takeWidget()
        if old:
            old.deleteLater()
        content = layout(child, True, 0, 10)
        self.scroll.setWidget(child)
        child.setAutoFillBackground(False)
        return content

    def empty(self):
        if self.current:
            self.reset()
        self.current = None
        self.target = None
        self.foot.parentWidget().hide()

    def update_target(self):
        if self.overview and self.overview.isVisible():
            self.overview.refresh()
        if self.current:
            e = self.current
            state = self.engine.state(self.n)
            row = self.resolve(e)
            signature = (
                bool(row and not row.get("foreign")),
                e["id"] in state.pending,
                any(st.get("event") == e["id"] for st in state.policy.state.values()),
            )
            if signature != self.target:
                self.clock.stop()
                self.deadline = None
                ui.clear(self.foot)
                self.render_actions(e)
                self.target = signature

    def show_item(self, row, *_):
        if not row:
            return
        self.locate = ""
        self.note.hide()
        item = row.data(Qt.UserRole)
        if self.current == item and self.was_ai == self.engine.config["ai"]:
            self.update_target()
            return
        if self.selected != item["id"] or self.metric_index >= len(item["rules"]):
            self.metric_index = 0
        self.selected = item["id"]
        self.current = item
        self.layout_for_width()
        self.draw(item)

    def draw(self, item):
        self.was_ai = self.engine.config["ai"]
        b = self.reset()
        rid = item["id"]
        serial = self.detail_id
        top = frame(b, "card", True, 18, 10)
        hdr = frame(top)
        label(hdr, tr(item["title"]), 18, INK, 680, 1, True)
        pill(hdr, item["status"])
        if item["scope"] != "member":
            button(hdr, tr("任务详情"), lambda: self.inspect(item), "link", "open")
        self.identity = label(
            top,
            "   ·   ".join(
                str(x)
                for x in (
                    item["task"],
                    tr(item["member"]),
                    ("PID " + str(item["pid"])) if item.get("pid") else None,
                    item.get("origin") if item.get("origin") != "unknown" else None,
                    ts(item["stamp"], True),
                )
                if x
            ),
            12,
            GRAY,
            wrap=True,
        )
        line(top)
        if len(item["rules"]) > 1:
            choose = frame(top)
            label(choose, tr("触发规则"), 13, GRAY)
            sel = combo(
                choose,
                [(i, r["name"]) for i, r in enumerate(item["rules"])],
                self.metric_index,
            )
            choose.setStretch(1, 1)

            def switch(index):
                self.metric_index = index
                self.draw(item)

            sel.currentIndexChanged.connect(switch)
        rule = item["rules"][self.metric_index]
        facts, k, op, limit, value, series = summary(item, self.metric_index)
        unit = tr(domain.METRICS[k][1])
        metric = tr(domain.METRICS[k][0])
        columns = frame(top, gap=16)
        for title, number_text, c, big in (
            (metric, number(value) + " " + unit, BLUE, 22),
            (tr("触发条件"), op + " " + number(limit) + " " + unit, AMBER, 16),
            (tr("已持续"), duration(facts["stamp"] - facts["since"]), INK, 16),
        ):
            block = frame(columns, vertical=True, gap=4, stretch=1)
            label(block, title, 12, GRAY, 500, wrap=True)
            val = label(block, number_text, big, c, 650, wrap=True)
            val.setMinimumHeight(31)
        if len(series) > 1 and any(t[1] is not None for t in series):
            legend = frame(top, gap=16)
            label(legend, tr("触发前采样趋势"), 13, INK, 600, 1)
            label(legend, "●  " + tr("实测"), 12, BLUE)
            label(legend, "┄  " + tr("触发条件"), 12, AMBER)
            top.addWidget(Trend(series, limit, unit), 1)
        else:
            label(top, tr("仅有触发快照，暂无连续样本。"), 12, GRAY)
        proof = frame(top, vertical=True, pad=12, gap=5)
        proof.parentWidget().setStyleSheet(
            "QFrame#proof{background:rgba(86,117,224,.075);border-radius:9px}"
        )
        proof.parentWidget().setObjectName("proof")
        h = frame(proof)
        label(h, tr(rule["name"]), 14, INK, 650, 1, True)
        label(
            h,
            "v"
            + str(rule["version"])
            + "    ·    "
            + tr("全部满足" if rule["join"] == "all" else "任一满足"),
            12,
            GRAY,
        )
        for key, cond, bound in rule["conditions"]:
            v = facts["data"].get(key)
            ok = v is not None and domain.OPS[cond](v, bound)
            unit = tr(domain.METRICS[key][1])
            h = frame(proof)
            label(
                h,
                tr(domain.METRICS[key][0])
                + " "
                + cond
                + " "
                + number(bound)
                + " "
                + unit,
                13,
                INK,
                500,
                1,
                True,
            )
            label(
                h,
                tr("实测") + "  " + number(v) + " " + unit,
                13,
                TEAL if ok else GRAY,
                600,
            )
        label(
            proof,
            tr(domain.SCOPES[rule["scope"]])
            + "    ·    "
            + tr("持续")
            + " "
            + duration(rule["hold"])
            + "    ·    "
            + tr(domain.ACTIONS[rule["action"]]),
            12,
            GRAY,
            wrap=True,
        )
        ai = frame(b, "card", True, 16, 9)
        h = frame(ai)
        label(h, tr("AI 分析"), 15, VIOLET, 650, 1)
        if self.engine.config["ai"]:
            from .ai import MODES

            label(h, tr(MODES[self.engine.config["review_mode"]]), 12, GRAY, 500)

        def run():
            if serial != self.detail_id:
                return
            ask.setEnabled(False)
            description.show()
            analysis_box.parentWidget().hide()
            description.setText(tr("正在分析"))

            def done(text):
                if isValid(description) and serial == self.detail_id:
                    description.setText(text)
                    ask.setEnabled(True)

            self.engine.analyse(self.n, item, done)

        enabled = self.engine.config["ai"] and self.engine.permits_analysis(item)
        if enabled:
            ask = button(
                h,
                tr("重新分析" if item.get("analysis") else "分析事件"),
                run,
                "",
                "bolt",
            )
        elif not self.engine.config["ai"]:
            button(
                h,
                tr("AI 管理"),
                lambda: open_settings(self.w, "AI 管理"),
                "link",
                "settings",
            )
        else:
            badge(h, "规则未授权")
        analysis = item.get("analysis")
        analysis_box = frame(ai, vertical=True, gap=7)
        if analysis:
            for entry in analysis.splitlines()[:7]:
                title, _, body = entry.partition("  ")
                r = frame(analysis_box)
                key = label(r, tr(title) if body else "AI", 12, VIOLET, 600)
                key.setMinimumWidth(60)
                v = label(
                    r,
                    " · ".join(tr(x) for x in (body or entry).split(" · ")),
                    13,
                    INK,
                    500,
                    1,
                    True,
                )
                v.setTextFormat(Qt.PlainText)
                v.setTextInteractionFlags(Qt.TextSelectableByMouse)
        analysis_box.parentWidget().setVisible(bool(analysis))
        description = label(
            ai,
            analysis
            or tr(
                "手动分析仅提供建议。自动审核结果及后续动作会写入处置进度。"
                if enabled
                else "保留规则证据。AI 分析尚未开启或规则未授权。"
            ),
            13,
            INK if analysis else GRAY,
            wrap=True,
        )
        description.setTextFormat(Qt.PlainText)
        description.setTextInteractionFlags(Qt.TextSelectableByMouse)
        description.setVisible(not analysis)
        history = frame(b, "card", True, 16, 8, 1)
        header = frame(history)
        label(header, tr("处置进度"), 14, INK, 650, 1)
        label(header, "#" + rid[:10], 12, GRAY)
        button(
            header,
            "",
            lambda: QApplication.clipboard().setText(rid),
            "icon",
            "copy",
            tr("复制事件编号"),
        )
        path = self.engine.db(self.n)

        def render(rows):
            if serial != self.detail_id:
                return
            if not rows:
                label(history, tr("暂无处置记录"), 13, GRAY)
            for i, v in enumerate(rows):
                r = frame(history)
                label(r, ts(v["t"]), 12, GRAY)
                label(
                    r,
                    tr(v["note"])
                    + (f"    ·    {outcome_text(v)}" if v["outcome"] else ""),
                    13,
                    TEAL if i == 0 else INK,
                    550,
                    1,
                    True,
                )
            history.addStretch()

        self.engine.submit(
            ("timeline", id(self), serial),
            lambda: store.case_log(path, rid),
            render,
            owner=self,
        )
        self.target = None
        self.update_target()

    def resolve(self, e):
        state = self.engine.state(self.n)
        if (
            not self.n.active
            or not state.frame.get("complete")
            or time.time() - state.touched > max(self.engine.config["interval"] * 2, 10)
        ):
            return None
        return next(
            (
                r
                for r in state.last.values()
                if (r["pid"], r["start"], r["boot"], r["uid"])
                == (e["pid"], e["start"], e["boot"], e["uid"])
            ),
            None,
        )

    def inspect(self, e):
        row = self.resolve(e)
        if not row:
            self.identity.setText(tr("没有找到相同的进程实例，请查看进程历史。"))
            return
        target = next(
            (
                x
                for x in self.engine.state(self.n).groups.get("job", ())
                if x["key"] == row["job"]
            ),
            row,
        )
        live_detail(self.w, self.n, target)

    def review(self, item):
        """Confirm a note before submitting to the same writer as exit claims."""
        rid = item["id"]
        path = self.engine.db(self.n)
        p, box, footer = dialog(self, "标记已复核", 530, 415)
        label(box, tr(item["title"]), 15, INK, 650, wrap=True)
        label(
            box,
            self.n.server.display + " · " + item["task"] + " · " + ts(item["stamp"]),
            13,
            GRAY,
            wrap=True,
        )
        label(box, tr("复核备注"), 13, INK, 600)
        note = QPlainTextEdit()
        note.setMaximumHeight(104)
        note.setAccessibleName(tr("复核备注"))
        box.addWidget(note, 1)
        label(
            box,
            tr("仅更新事件状态与备注，不会停止进程或关闭规则。"),
            12,
            GRAY,
            wrap=True,
        )
        error = label(box, "", 12, RED, wrap=True)
        error.hide()

        def failed(message):
            if isValid(p):
                note.setEnabled(True)
                cancel.setEnabled(True)
                save.setEnabled(True)
                error.setText(tr(message))
                error.show()

        def finished(accepted):
            if not accepted:
                failed("事件状态已变化，请刷新")
            else:
                state = self.engine.states.get(self.n)
                if state and any(
                    v.get("event") == rid for v in state.policy.state.values()
                ):
                    state.policy.cancelled.add(rid)
                if isValid(p):
                    p.accept()
            self.engine.refresh(self.n)

        def submit():
            text = note.toPlainText().strip()
            if len(text) > 512:
                return failed("复核备注最多 512 个字符。")
            if (
                self.engine.migrating
                or self.engine.db(self.n) != path
                or self.n not in self.w.nodes
                or self.current != item
                or item["status"] not in store.REVIEWABLE
                or rid in self.engine.state(self.n).pending
            ):
                return failed("事件状态已变化，请刷新")
            note.setEnabled(False)
            cancel.setEnabled(False)
            save.setEnabled(False)
            if not self.engine.submit(
                ("review", path, rid),
                lambda: store.mark_reviewed(path, item, text),
                finished,
                failed,
                pool=self.engine.writer,
            ):
                failed("任务繁忙，请稍后重试")

        footer.addStretch()
        cancel = button(footer, tr("取消"), p.reject)
        save = button(footer, tr("确认复核"), submit, "primary")
        run_dialog(p)

    def render_actions(self, item):
        rid = item["id"]
        state = self.engine.state(self.n)
        active = rid in state.pending
        f = frame(self.foot, gap=6, stretch=1)
        self.outcome = label(
            f, tr(item["status"]), 13, ink(item["status"]), 600, 1, True
        )
        if active:
            self.deadline = rid
            self.clock.start(1000)
            self.countdown()
        if item["status"] == "核验中":
            return
        if active or item["status"] in PENDING:

            def cancel(delay=0):
                current = self.engine.state(self.n)
                self.engine.triage.revoke(rid)
                current.policy.cancelled.add(rid)
                current.pending.pop(rid, None)
                if delay:
                    current.deferred[rid] = (time.time() + delay, item["title"])
                else:
                    current.deferred.pop(rid, None)
                self.engine.record(
                    self.n,
                    rid,
                    "暂缓 10 分钟" if delay else "人工取消处置",
                    status="已暂缓" if delay else "已取消",
                )

            button(
                f,
                tr("取消自动退出" if active else "忽略本次"),
                cancel,
                "primary" if active else "",
            )
            if (
                not active
                and item["status"] == "待复核"
                and any(st.get("event") == rid for st in state.policy.state.values())
            ):
                button(f, tr("暂缓 10 分钟"), lambda: cancel(600))

            def end():
                row = self.resolve(item)
                if not row or row.get("foreign"):
                    self.outcome.setText(tr("请在进程列表重新核实目标与权限"))
                    return
                if self.w.ask(
                    tr("请求此进程正常退出？未保存的内容可能丢失。")
                    + f"\n{self.n.server.display}    PID {row['pid']}   {row['name']}"
                ):
                    if not self.resolve(item) or self.engine.state(self.n) is not state:
                        self.outcome.setText(tr("目标已变化，已取消"))
                        return
                    state.policy.cancelled.add(rid)
                    self.engine.triage.revoke(rid)
                    state.pending.pop(rid, None)
                    self.engine.finish(self.n, rid, row)

            if not active and item["scope"] != "member":
                btn = button(f, tr("请求退出"), end, "stop")
                row = self.resolve(item)
                btn.setEnabled(bool(row and not row.get("foreign")))
            if not active and item["status"] in store.REVIEWABLE:
                button(
                    self.foot,
                    tr("标记已复核"),
                    lambda: self.review(item),
                    "primary",
                )
        else:

            def history():
                self.n.history_filter = (
                    item["member"] if not item.get("pid") else str(item["pid"])
                )
                self.w.activate(self.n, 12)

            button(f, tr("进程历史"), history, "", "clock")

    def countdown(self):
        pending = self.engine.state(self.n).pending.get(self.deadline)
        if not pending:
            self.outcome.setText(tr("正在核验…"))
            self.clock.stop()
            return
        self.outcome.setText(
            tr("退出宽限期") + "  " + duration(pending[0] - time.time())
        )
