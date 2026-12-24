"""Resource summaries, per-server process rules and a live fleet-wide GPU table."""

from i18n import tr

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QCheckBox,
    QComboBox,
    QFrame,
    QHeaderView,
    QLineEdit,
    QMessageBox,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
)

from curves import number
from host_charts import HostCharts
from visual import BLUE, GRAY, INK, TEAL, button, frame, label, layout


def alert(w, title, lines, node=None):
    if not lines or w.closing:
        return
    text = title + "\n" + "\n".join(lines[:10])
    if len(lines) > 10:
        text += tr("\n另有 {0} 条").format(len(lines) - 10)
    w.log(tr("提醒"), text, node)
    if w.tray and not w.isVisible():
        w.tray.showMessage(title, "\n".join(lines[:5]))
        return
    if w.notice is None:
        box = QMessageBox(
            QMessageBox.Information,
            tr("RemoteAnything · 监视提醒"),
            "",
            QMessageBox.Ok,
            w,
        )
        box.setTextFormat(Qt.PlainText)
        box.setWindowModality(Qt.NonModal)
        box.setAttribute(Qt.WA_DeleteOnClose)
        box.finished.connect(lambda *_: setattr(w, "notice", None))
        w.notice = box
    w.notice.setText((text + "\n\n" + w.notice.text()).strip()[:1300])
    w.notice.show()
    w.notice.raise_()
    QApplication.alert(w, 5000)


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


class RadarView(QFrame):
    def __init__(self, w):
        super().__init__()
        self.w = w
        self.changed = False
        self.targets = []
        box = layout(self, True, gap=14)
        controls = frame(box, "card", True, 16, 12)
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
        self.status.addItems([tr("全部状态"), tr("空闲"), tr("占用")])
        self.status.setCurrentIndex(f["status"])
        top.addWidget(self.status)
        sub = frame(controls)
        self.util = spin(sub, tr("空闲条件    利用率 ≤"), "util", " %", 100)
        self.used = spin(sub, tr("已用显存 ≤"), "used", " GiB", 999)
        sub.addStretch()
        self.notify = QCheckBox(tr("GPU 空闲通知"))
        self.notify.setChecked(f["notify"])
        sub.addWidget(self.notify)
        self.model.textChanged.connect(self.apply)
        self.status.currentIndexChanged.connect(self.apply)
        self.notify.toggled.connect(self.apply)
        self.summary = label(box, "", 14, INK, 600)
        self.table = t = QTableWidget(0, 7)
        t.setHorizontalHeaderLabels(
            [
                tr("服务器 / 端口"),
                "GPU",
                tr("型号"),
                tr("利用率"),
                tr("可用 GiB"),
                tr("总量 GiB"),
                tr("状态"),
            ]
        )
        t.verticalHeader().hide()
        t.setAlternatingRowColors(True)
        t.setShowGrid(False)
        t.setEditTriggers(QAbstractItemView.NoEditTriggers)
        t.setSelectionBehavior(QAbstractItemView.SelectRows)
        t.setSelectionMode(QAbstractItemView.SingleSelection)
        t.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        for col in (0, 2):
            t.horizontalHeader().setSectionResizeMode(col, QHeaderView.Stretch)
        t.cellDoubleClicked.connect(self.open_node)
        box.addWidget(t, 1)
        label(
            box,
            tr(
                "连续两次满足条件后弹窗。通知覆盖所有在线服务器，应用型号和可用显存筛选。"
            ),
            12,
            GRAY,
            wrap=True,
        )
        self.update_data()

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
                )
            )
        except OSError as e:
            self.w.log(tr("雷达"), str(e))
        self.update_data()

    def open_node(self, row, _column):
        if row < len(self.targets):
            self.w.activate(self.targets[row], 0)

    def update_data(self):
        w = self.w
        devices = [
            (n, i, d)
            for n in w.visible()
            if n.active and not n.issue
            for i, d in n.devices.items()
        ]
        view = [(n, i, d) for n, i, d in devices if w.radar.matches(d.row)]
        self.summary.setText(
            tr("匹配 {0} / {1} 张 GPU     ·     {2} 张空闲").format(
                len(view),
                len(devices),
                sum((w.radar.data(d.row)[0] is True for _, _, d in view)),
            )
        )
        self.targets = [n for n, _, _ in view]
        self.table.setRowCount(len(view))
        for k, (n, i, d) in enumerate(view):
            row = d.row
            idle, free = w.radar.data(row)
            text = [
                n.server.display,
                i,
                row[1],
                row[2] + "%" if number(row[2]) is not None else "—",
                f"{free:.1f}" if free is not None else "—",
                f"{float(row[4]) / 1024:.1f}" if number(row[4]) else "—",
                tr("未知") if idle is None else tr("空闲") if idle else tr("占用"),
            ]
            for c, x in enumerate(text):
                item = self.table.item(k, c)
                if not item:
                    item = QTableWidgetItem()
                    self.table.setItem(k, c, item)
                if item.text() != x:
                    item.setText(x)
                    item.setToolTip(x)
                if c == 6:
                    item.setForeground(
                        QColor(TEAL if idle else GRAY if idle is None else BLUE)
                    )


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
    w.hint.setText(tr("双击 GPU 查看服务器详情。利用率或显存未知时不会触发通知。"))
