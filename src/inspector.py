"""Resource summaries, per-server process rules and a live fleet-wide GPU table."""

from i18n import tr

from PySide6.QtGui import QColor
from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QStyledItemDelegate
import time
import visual
from i18n import language
from telemetry import Radar
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QFrame,
    QHeaderView,
    QLineEdit,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
)

from curves import number
from host_charts import HostCharts
from visual import BLUE, GRAY, INK, TEAL, button, frame, label, layout


def host_panel(w, n, card):
    w.host_fields[n] = HostCharts(card, w)
    refresh_host(w, n)


def refresh_host(w, n):
    if n in w.host_fields and w.screens.currentWidget() is w.root and n.active:
        h = n.host
        status = tr("SSH 在线")
        if h.latency is not None:
            status += f"  ·  {h.latency:.0f} ms"
        if not h.network:
            status += tr("  ·  正在采样")
        w.host_fields[n].refresh(
            h.network, h.disks, status, n.server.interval, w.seconds
        )


def refresh_watch(w, n):
    if (
        n in w.watch_fields
        and w.screens.currentWidget() is w.root
        and w.page == 2
        and not w.isMinimized()
        and w.isVisible()
    ):
        w.watch_fields[n].refresh()


def current(n):
    return (
        n.active
        and not n.issue
        and n.devices
        and (not n.last or time.time() - n.last <= max(30, n.server.interval * 4))
    )


def available_text(n):
    if not current(n):
        return tr("可用 GPU  —")
    count = sum(Radar.valid(d.row) for d in n.devices.values())
    if not count:
        return tr("可用 GPU  —")
    return tr("可用 GPU  {0} 张").format(count)


class Meter(QStyledItemDelegate):
    def paint(self, painter, option, index):
        ratio = index.data(Qt.UserRole)
        if ratio is None or option.rect.width() < 112:
            return super().paint(painter, option, index)
        super().paint(painter, option, index)
        rect = option.rect
        space = (
            rect.width() - option.fontMetrics.horizontalAdvance(str(index.data())) - 30
        )
        if space < 24:
            return
        painter.save()
        painter.setRenderHint(painter.RenderHint.Antialiasing)
        painter.setPen(Qt.NoPen)
        x, y = rect.left() + 10, rect.center().y() - 3
        painter.setBrush(QColor("#3C506C" if visual.DARK else "#E4EBF5"))
        painter.drawRoundedRect(x, y, space, 6, 3, 3)
        painter.setBrush(QColor(visual.tone(BLUE if index.column() == 3 else TEAL)))
        painter.drawRoundedRect(x, y, round(space * ratio), 6, 3, 3)
        painter.restore()


class RadarView(QFrame):
    def __init__(self, w):
        super().__init__()
        self.w = w
        self.signature = None
        self.delay = QTimer(self)
        self.delay.setSingleShot(True)
        self.delay.timeout.connect(self.persist)
        self.targets = []
        box = layout(self, True, gap=14)
        controls = frame(box, "card", True, 16, 12)
        self.controls = controls.parentWidget()
        f = w.radar.filters
        top = frame(controls)
        label(top, tr("型号"), 13, GRAY)
        self.model = QLineEdit(f["model"])
        self.model.setPlaceholderText(tr("全部型号"))
        self.model.setMaxLength(100)
        top.addWidget(self.model, 1)

        def spin(row, title, key, unit, limit):
            label(row, title, 12, GRAY)
            edit = QSpinBox()
            edit.setRange(0, limit)
            edit.setValue(f[key])
            edit.setSuffix(unit)
            row.addWidget(edit)
            edit.valueChanged.connect(self.apply)
            return edit

        self.free = spin(top, tr("可用显存 ≥"), "free", " GiB", 999)
        self.status = QComboBox()
        self.status.addItems([tr("全部状态"), tr("空闲"), tr("占用"), tr("未知")])
        self.status.setCurrentIndex(f["status"])
        top.addWidget(self.status)
        button(top, tr("重置筛选"), self.reset_filters, "link")
        visual.line(controls)
        sub = frame(controls)
        self.util = spin(sub, tr("空闲条件    利用率 ≤"), "util", " %", 100)
        self.used = spin(sub, tr("已用显存 ≤"), "used", " GiB", 999)
        sub.addStretch()
        self.notify = QCheckBox(tr("记录 GPU 空闲事件"))
        self.notify.setChecked(f["notify"])
        sub.addWidget(self.notify)
        self.model.textChanged.connect(self.apply)
        self.status.currentIndexChanged.connect(self.apply)
        self.notify.toggled.connect(self.apply)
        content = frame(box, "card", True, 14, 12, 1)
        row = frame(content)
        label(row, tr("GPU 列表"), 16, INK, 650)
        self.summary = label(row, "", 14, GRAY, 500, 1)
        self.idle = label(row, "", 14, TEAL, 650)
        self.busy = label(row, "", 14, BLUE, 600)
        self.table = t = QTableWidget(0, 6)
        self.table_max_height = t.maximumHeight()
        self.table_title = row.parentWidget()
        t.setHorizontalHeaderLabels(
            [
                tr("服务器 / 端口"),
                "GPU",
                tr("型号"),
                tr("利用率"),
                tr("可用 / 总显存 (GiB)"),
                tr("状态"),
            ]
        )
        t.verticalHeader().hide()
        t.verticalHeader().setMinimumSectionSize(40)
        t.verticalHeader().setSectionResizeMode(QHeaderView.Stretch)
        t.setFrameShape(QFrame.NoFrame)
        t.setShowGrid(False)
        t.setEditTriggers(QAbstractItemView.NoEditTriggers)
        t.setSelectionBehavior(QAbstractItemView.SelectRows)
        t.setSelectionMode(QAbstractItemView.SingleSelection)
        t.setItemDelegate(Meter(t))
        header = t.horizontalHeader()
        header.setMinimumSectionSize(65)
        for c, v in enumerate((170, 76, 220, 160, 210, 72)):
            t.setColumnWidth(c, v)
        header.setSectionResizeMode(2, QHeaderView.Stretch)
        t.cellDoubleClicked.connect(self.open_node)
        content.addWidget(t, 1)
        self.empty = label(content, "", 14, GRAY, stretch=1)
        self.empty.setAlignment(Qt.AlignCenter)
        self.trends = frame(content, gap=16, stretch=1)
        self.plots = []
        for title, color in ((tr("GPU 利用率"), BLUE), (tr("显存占用"), TEAL)):
            side = frame(self.trends, vertical=True, stretch=1)
            caption = label(side, title, 13, INK, 600)
            plot = visual.Plot(color)
            side.addWidget(plot, 1)
            self.plots.append((caption, plot))
        self.trends.parentWidget().hide()
        t.currentCellChanged.connect(self.update_trends)
        self.update_data()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.fit_rows()

    def fit_rows(self):
        # A short filtered list leaves space for existing samples, without another SSH poll.
        count = len(self.targets)
        trends = self.trends.parentWidget()
        box = self.table.parentWidget().layout()
        margins = box.contentsMargins()
        header = self.table.horizontalHeader().sizeHint().height()
        room = (
            self.height() - self.controls.sizeHint().height() - self.layout().spacing()
            - margins.top() - margins.bottom() - self.table_title.sizeHint().height()
            - box.spacing() - header
        )
        show = (
            count > 0
            and room > 90 * count
            and room >= 44 * count + box.spacing() + trends.minimumSizeHint().height()
        )
        self.table.setMaximumHeight(header + count * 60 if show else self.table_max_height)
        if show and trends.isHidden():
            trends.show()
            self.update_trends()
        elif not show:
            trends.hide()

    def update_trends(self, *_):
        if not self.targets or self.trends.parentWidget().isHidden():
            return
        index = max(0, self.table.currentRow())
        if index >= len(self.targets):
            return
        n, i = self.targets[index]
        dev = n.devices.get(i)
        if dev is None:
            return
        total = number(dev.row[4])
        gap = max(5, n.server.interval * 2.6)
        prefix = (n.server.name + "   ·   " if not self.w.filter else "") + "GPU " + i
        for col, (caption, plot) in enumerate(self.plots, 1):
            title = tr("GPU 利用率") if col == 1 else tr("显存占用")
            caption.setText(prefix + "   ·   " + title)
            top = 100 if col == 1 else (total or 1024) / 1024
            plot.series(
                dev.samples, col, gap, self.w.seconds, top, "%" if col == 1 else " GiB"
            )

    def reset_filters(self):
        self.model.clear()
        self.free.setValue(0)
        self.status.setCurrentIndex(0)

    def persist(self):
        self.delay.stop()
        try:
            self.w.radar.save()
        except OSError as exc:
            self.w.log(tr("雷达"), str(exc))

    def apply(self, *_):
        try:
            self.w.radar.configure(
                dict(
                    model=self.model.text().strip(),
                    free=self.free.value(),
                    status=self.status.currentIndex(),
                    util=self.util.value(),
                    used=self.used.value(),
                    notify=self.notify.isChecked(),
                ),
                save=False,
            )
            self.delay.start(250)
        except OSError as e:
            self.w.log(tr("雷达"), str(e))
        self.update_data()

    def open_node(self, row, _column):
        if 0 <= row < len(self.targets):
            self.w.activate(self.targets[row][0], 0)

    def update_data(self):
        w = self.w
        nodes = w.visible()
        signature = (
            w.filter,
            language(),
            visual.DARK,
            tuple(w.radar.filters.values()),
            tuple(
                (
                    n,
                    n.last,
                    n.server.name,
                    bool(current(n)),
                    tuple(tuple(d.row) for d in n.devices.values()),
                )
                for n in nodes
            ),
        )
        if signature == self.signature:
            return
        self.signature = signature
        self.table.setColumnHidden(0, w.filter is not None)
        devices = [(n, i, d) for n in nodes if current(n) for i, d in n.devices.items()]
        view = [(n, i, d) for n, i, d in devices if w.radar.matches(d.row)]
        flags = [w.radar.data(d.row)[0] for _, _, d in view]
        self.summary.setText(tr("匹配 {0} / {1} 张").format(len(view), len(devices)))
        self.idle.setText(
            tr("● 空闲 {0} 张").format(flags.count(True)) if devices else "—"
        )
        self.busy.setText(
            tr("● 占用 {0} 张").format(flags.count(False))
            + (
                tr("  ·  未知 {0} 张").format(flags.count(None))
                if None in flags
                else ""
            )
            if devices
            else "—"
        )
        current_row = self.table.currentRow()
        selected = self.targets[current_row] if 0 <= current_row < len(self.targets) else None
        self.targets = [(n, i) for n, i, _ in view]
        self.table.setRowCount(len(view))
        self.table.setVisible(bool(view))
        self.empty.setVisible(not view)
        self.empty.setText(
            tr("没有符合筛选条件的 GPU") if devices else tr("暂无 GPU 数据")
        )
        for k, (n, i, d) in enumerate(view):
            row = d.row
            idle, free = w.radar.data(row)
            text = [
                n.server.display,
                "GPU " + i,
                row[1],
                row[2] + "%" if number(row[2]) is not None else "—",
                f"{free:.1f} / {float(row[4]) / 1024:.1f}" if free is not None else "—",
                tr("未知") if idle is None else tr("空闲") if idle else tr("占用"),
            ]
            for c, x in enumerate(text):
                item = self.table.item(k, c)
                if not item:
                    item = QTableWidgetItem()
                    self.table.setItem(k, c, item)
                if item.text() != x:
                    item.setText(x)
                if c in (3, 4):
                    item.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                    item.setData(
                        Qt.UserRole,
                        None
                        if idle is None
                        else float(row[2]) / 100
                        if c == 3
                        else free * 1024 / float(row[4]),
                    )
                item.setBackground(
                    QColor(
                        ("#163C3A" if visual.DARK else "#EEFBF7")
                        if idle
                        else "transparent"
                    )
                )
                if c == 5:
                    item.setForeground(
                        QColor(
                            visual.tone(
                                TEAL if idle else GRAY if idle is None else BLUE
                            )
                        )
                    )
        if selected is not None and self.targets:
            index = self.targets.index(selected) if selected in self.targets else 0
            if index != self.table.currentRow():
                self.table.setCurrentCell(index, 1)
        self.fit_rows()
        self.update_trends()


def show_radar(w):
    if w.radar_view is None:
        w.radar_view = RadarView(w)
        w.workspaces.addWidget(w.radar_view)
    w.scroll.hide()
    w.workspaces.show()
    w.workspaces.setCurrentWidget(w.radar_view)
    w.radar_view.update_data()
    label(
        w.overview,
        w.filter.server.name if w.filter else tr("全部服务器"),
        14,
        INK,
        600,
        1,
    )
    label(
        w.overview,
        tr("{0} 台在线").format(sum((n.active for n in w.visible()))),
        13,
        TEAL,
    )
    button(w.top, tr("立即采集"), w.refresh, "", "refresh")
    w.hint.clear()
