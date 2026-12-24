"""Resource summaries, per-server process rules and a live fleet-wide GPU table."""

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QCheckBox,
    QComboBox,
    QFrame,
    QHeaderView,
    QInputDialog,
    QLineEdit,
    QMessageBox,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
)

from curves import number
from visual import BLUE, GRAY, INK, TEAL, badge, button, frame, label, layout, line


def alert(w, title, lines):
    if not lines or w.closing:
        return
    text = title + "\n" + "\n".join(lines[:10])
    if len(lines) > 10:
        text += f"\n另有 {len(lines) - 10} 条"
    w.log("提醒", text)
    if w.notice is None:
        box = QMessageBox(
            QMessageBox.Information, "RemoteAnything · 监视提醒", "", QMessageBox.Ok, w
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
    line(card)
    row = frame(card)
    badge(row, "网络", 2)
    status = label(row, "", 13, TEAL, 600)
    speed = label(row, "", 13, INK, 600, 1)
    speed.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
    row = frame(card)
    badge(row, "存储", 2)
    label(row, "可用 / 总量", 13, GRAY)
    disk = label(row, "", 13, INK, 600, 1)
    disk.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
    w.host_fields[n] = (status, speed, disk)
    refresh_host(w, n)


def refresh_host(w, n):
    for cell, text in zip(w.host_fields.get(n, ()), n.host.summary()):
        cell.setText(text)
        cell.setToolTip(text)


def change_rules(w, n, remove=None):
    rules = n.server.watches
    if remove is not None:
        if not w.ask("删除此条进程监视规则？正在运行的进程不受影响。"):
            return
        rules.pop(remove)
    else:
        if len(rules) >= 16:
            QMessageBox.information(w, "监视规则", "每台服务器最多 16 条规则。")
            return
        mode, ok = QInputDialog.getItem(
            w,
            "添加进程监视",
            "匹配当前 SSH 用户的进程",
            ["进程名或脚本名", "工作目录及子目录"],
            0,
            False,
        )
        if not ok:
            return
        cwd = mode.startswith("工作")
        value, ok = QInputDialog.getText(
            w,
            "添加进程监视",
            "远端工作目录，例如 ~/projects/model"
            if cwd
            else "名称包含，例如 train.py 或 python",
        )
        value = value.strip()
        if not ok or not value:
            return
        if len(value) > 256 or (cwd and not value.startswith(("/", "~/"))):
            QMessageBox.warning(
                w, "检查规则", "规则最多 256 字符，工作目录以 / 或 ~/ 开头。"
            )
            return
        rule = ["cwd" if cwd else "name", value]
        if rule in rules:
            return
        rules.append(rule)
    n.host.tracked.clear()
    if n.conn:
        n.conn.rules = tuple(rules)
        n.conn.refresh.set()
    w.save()


def watch_panel(w, n, card):
    line(card)
    r = frame(card)
    label(r, "进程存活监视", 15, INK, 650)
    label(r, "当前用户  ·  连续两次确认退出后提醒", 12, GRAY, 400, 1)
    button(r, "添加监视", lambda: change_rules(w, n), "link", "add")
    for i, (mode, pattern) in enumerate(n.server.watches):
        r = frame(card)
        badge(r, "目录" if mode == "cwd" else "名称", 2)
        label(r, pattern, 13, INK, 600, 1)
        button(r, "移除", lambda i=i: change_rules(w, n, i), "link")
        w.watch_fields[n, i] = label(card, "", 13, GRAY, wrap=True)
    refresh_watch(w, n)


def refresh_watch(w, n):
    for i in range(len(n.server.watches)):
        cell = w.watch_fields.get((n, i))
        if cell is not None:
            cell.setText(
                "离线 · 暂停监视"
                if not n.active
                else "采集暂停"
                if n.host.updated is None
                else n.host.detail(i)
            )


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
        label(top, "型号", 13, GRAY)
        self.model = QLineEdit(f["model"])
        self.model.setPlaceholderText("全部型号")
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

        self.free = spin(top, "可用显存 ≥", "free", " GiB", 999)
        self.status = QComboBox()
        self.status.addItems(["全部状态", "空闲", "占用"])
        self.status.setCurrentIndex(f["status"])
        top.addWidget(self.status)
        sub = frame(controls)
        self.util = spin(sub, "空闲条件    利用率 ≤", "util", " %", 100)
        self.used = spin(sub, "已用显存 ≤", "used", " GiB", 999)
        sub.addStretch()
        self.notify = QCheckBox("GPU 空闲通知")
        self.notify.setChecked(f["notify"])
        sub.addWidget(self.notify)
        self.model.textChanged.connect(self.apply)
        self.status.currentIndexChanged.connect(self.apply)
        self.notify.toggled.connect(self.apply)
        self.summary = label(box, "", 14, INK, 600)
        self.table = t = QTableWidget(0, 7)
        t.setHorizontalHeaderLabels(
            ["分组 / 别名", "GPU", "型号", "利用率", "可用 GiB", "总量 GiB", "状态"]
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
            "连续两次满足条件后弹窗。通知覆盖所有在线服务器，应用型号和可用显存筛选。",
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
            self.w.log("雷达", str(e))
        self.update_data()

    def open_node(self, row, _column):
        if row < len(self.targets):
            self.w.filter = self.targets[row]
            self.w.view(0)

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
            f"匹配 {len(view)} / {len(devices)} 张 GPU     ·     {sum(w.radar.data(d.row)[0] is True for _, _, d in view)} 张空闲"
        )
        self.targets = [n for n, _, _ in view]
        self.table.setRowCount(len(view))
        for k, (n, i, d) in enumerate(view):
            row = d.row
            idle, free = w.radar.data(row)
            text = [
                (n.server.group or "未分组") + " / " + n.server.name,
                i,
                row[1],
                row[2] + "%" if number(row[2]) is not None else "—",
                f"{free:.1f}" if free is not None else "—",
                f"{float(row[4]) / 1024:.1f}" if number(row[4]) else "—",
                "未知" if idle is None else "空闲" if idle else "占用",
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
        w.overview, w.filter.server.name if w.filter else "全部服务器", 14, INK, 600, 1
    )
    label(w.overview, f"{sum(n.active for n in w.visible())} 台在线", 13, TEAL)
    button(w.top, "立即采集", w.refresh, "", "refresh")
    w.hint.setText("双击 GPU 查看服务器详情。利用率或显存未知时不会触发通知。")
