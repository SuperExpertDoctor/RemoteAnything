"""Native pickers and read-only detail sheets for a single run."""

import posixpath
import time

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QTextCursor
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QDialog,
    QLineEdit,
    QPlainTextEdit,
    QSpinBox,
    QStackedWidget,
    QWidget,
)

from i18n import tr
from visual import BLUE, GRAY, INK, TEAL, button, frame, icon, label, layout

from .analysis import pretty
from .controls import cell, choice, combo, scroller, table
from .runstate import signature
from .sampling import request


def moment(t, date=False):
    try:
        if t:
            return time.strftime(
                "%m-%d  %H:%M:%S" if date else "%H:%M:%S", time.localtime(t)
            )
    except (ValueError, OSError, OverflowError):
        pass
    return "—"


def duration(seconds):
    h, r = divmod(int(max(0, seconds)), 3600)
    return f"{h:02d}:{r // 60:02d}:{r % 60:02d}"


def heading(box, name, glyph):
    row = frame(box, gap=6)
    pic = label(row, "")
    pic.setPixmap(icon(glyph, BLUE, 17).pixmap(17, 17))
    label(row, tr(name), 14, INK, 650)
    return row


def sheet(parent, name, width, height):
    d = QDialog(parent)
    d.setWindowTitle(tr(name))
    area = parent.screen().availableGeometry()
    d.resize(min(width, area.width() - 40), min(height, area.height() - 62))
    return d, layout(d, True, 16, 10)


def log_style(edit):
    edit.setReadOnly(True)
    edit.setUndoRedoEnabled(False)
    edit.setLineWrapMode(QPlainTextEdit.NoWrap)
    edit.setAccessibleName(tr("训练日志"))
    edit.setStyleSheet(
        "QPlainTextEdit { background:#121F37; color:#D8E6FA; border:0; border-radius:8px;"
        'padding:8px; selection-background-color:#30519A;font:13px "Cascadia Mono","Consolas","DejaVu Sans Mono",monospace; }'
    )


def present_text(lines):
    last = None
    parts = []
    for _, _, text, rotation in lines:
        if last is not None and last != rotation:
            parts.append("\n──── " + tr("日志文件已更换") + " ────\n")
        parts.append(text)
        last = rotation
    return "".join(parts)


def log_view(parent, state, stamp=None):
    d, box = sheet(parent, "训练日志", 1000, 640)
    row = heading(box, "日志原文", "log")
    label(row, state.cfg["log"], 12, GRAY, stretch=1)
    text = QPlainTextEdit()
    log_style(text)
    tools = frame(box)
    query = QLineEdit()
    query.setClearButtonEnabled(True)
    query.setPlaceholderText(tr("搜索已读内容"))
    tools.addWidget(query, 1)
    info = label(tools, "", 12, GRAY)

    def search():
        if not text.find(query.text()):
            text.moveCursor(QTextCursor.Start)
            if not text.find(query.text()):
                info.setText(tr("未找到"))
                return
        info.setText("")

    query.returnPressed.connect(search)
    button(tools, tr("查找下一个"), search, "", "search")
    box.addWidget(text, 1)
    serial = -1

    def render():
        nonlocal serial
        serial = state.log.serial
        rows = list(state.log.lines)
        text.setPlainText(present_text(rows))
        if stamp and rows:
            nearest = min(range(len(rows)), key=lambda i: abs(rows[i][1] - stamp))
            if abs(rows[nearest][1] - stamp) <= 30:
                offset = present_text(rows[:nearest]).count("\n")
                pos = QTextCursor(text.document().findBlockByNumber(offset))
                pos.select(QTextCursor.LineUnderCursor)
                text.setTextCursor(pos)
                text.centerCursor()
                info.setText(tr("接收时间") + " " + moment(rows[nearest][1]))
                return
            info.setText(tr("该时段没有已读日志"))
        text.moveCursor(QTextCursor.End)

    render()
    foot = frame(box)
    label(foot, tr("仅显示已读片段，按接收时间定位。"), 12, GRAY, stretch=1)
    button(foot, tr("最新"), render, "link", "down")
    button(foot, tr("关闭"), d.accept)
    timer = QTimer(d)

    def follow():
        sb = text.verticalScrollBar()
        if (
            state.log.serial != serial
            and not stamp
            and not query.text()
            and sb.value() == sb.maximum()
            and not text.textCursor().hasSelection()
        ):
            render()

    if not state.offline:
        timer.timeout.connect(follow)
        timer.start(1300)
    d.exec()
    d.deleteLater()


def parameters(parent, state, version=None):
    d, box = sheet(parent, "超参数快照", 730, 525)
    versions = list(reversed(state.versions))
    if version:
        versions = [version] + [
            v for v in versions if v["version"] != version["version"]
        ]
    head = heading(box, "超参数快照", "controls")
    source = label(box, "", 12, GRAY, wrap=True)
    t = table(box, [tr("参数"), tr("当前值"), tr("上个版本")], 1, 37)
    t.setColumnWidth(0, 235)
    t.setColumnWidth(2, 154)

    def show(i):
        v = versions[i]
        old = next(
            (x["values"] for x in versions if x["version"] == v["version"] - 1), {}
        )
        source.setText(tr("参数来源") + "  " + v["source"])
        keys = sorted(set(old) | set(v["values"]))
        t.setRowCount(len(keys))
        for j, k in enumerate(keys):
            val = v["values"].get(k)
            cell(t, j, 0, k)
            cell(t, j, 1, pretty(val), BLUE if old and old.get(k) != val else INK, True)
            cell(t, j, 2, pretty(old.get(k)), GRAY)

    if versions:
        combo(
            head,
            [
                (i, "v" + str(v["version"]) + "   ·   " + moment(v["stamp"], True))
                for i, v in enumerate(versions)
            ],
            0,
            show,
            name="超参数版本",
        )
        show(0)
    else:
        source.setText(tr("尚未读取超参数。可选择配置文件或使用 TensorBoard HParams。"))
    button(box, tr("关闭"), d.accept)
    d.exec()
    d.deleteLater()


def details(parent, state):
    d, box = sheet(parent, "进程资源", 904, 442)
    head = heading(box, "关联进程", "tasks")
    label(head, tr("最近采样") + "  " + moment(state.last, True), 12, GRAY, stretch=1)
    t = table(
        box,
        [
            "PID",
            tr("进程名"),
            tr("状态"),
            "CPU %",
            "RSS MiB",
            tr("GPU 编号"),
            tr("显存占用 (MiB)"),
        ],
        6,
    )
    for i, width in enumerate([84, 120, 93, 72, 96, 102]):
        t.setColumnWidth(i, width)
    rows = {r["pid"]: r for r in state.current.get("rows", [])}
    t.setRowCount(len(state.cfg["items"]))
    for i, p in enumerate(state.cfg["items"]):
        r = rows.get(p["pid"], {})
        status = {"alive": "运行中", "replaced": "PID 已复用", "gone": "已退出"}.get(
            r.get("state"), "未知"
        )
        gpu = r.get("gpu") or {}
        values = [
            p["pid"],
            p["name"],
            tr(status),
            pretty(r.get("cpu")),
            pretty(r.get("rss")),
            " / ".join(gpu) or "—",
            " / ".join(pretty(v[0]) for v in gpu.values()) or "—",
        ]
        for j, v in enumerate(values):
            cell(t, i, j, v, TEAL if j == 2 and status == "运行中" else INK)
    info = label(box, "", 13, INK, wrap=True)
    info.setTextInteractionFlags(Qt.TextSelectableByMouse)

    def selected():
        i = t.currentRow()
        if 0 <= i < len(state.cfg["items"]):
            info.setText(tr("工作目录") + "  " + state.cfg["items"][i]["cwd"])

    t.itemSelectionChanged.connect(selected)
    if t.rowCount():
        t.selectRow(0)
    label(
        box,
        tr("CPU 以单核 100% 计，RSS 合计可能包含共享页。显存顺序与 GPU 编号一致。"),
        12,
        GRAY,
        wrap=True,
    )
    button(box, tr("关闭"), d.accept)
    d.exec()
    d.deleteLater()


class RemoteDialog(QDialog):
    def __init__(self, page, title, w=770, h=570):
        super().__init__(page)
        self.page = page
        self.w = page.lab.w
        self.n = page.lab.live[page.key][0]
        self.transport = getattr(self.n.conn, "transport", None)
        self.generation = self.n.generation
        self.setWindowTitle(tr(title))
        area = self.screen().availableGeometry()
        self.resize(min(w, area.width() - 40), min(h, area.height() - 56))
        self.box = layout(self, True, 16, 10)
        self.ticket = 0
        self.status = None

    def call(self, payload, success, failed):
        self.ticket += 1
        ticket = self.ticket
        trn = self.transport

        def finish(data):
            if self.ticket != ticket:
                return
            if (
                not self.n.active
                or not self.n.conn
                or self.n.generation != self.generation
                or trn is not self.n.conn.transport
            ):
                failed(tr("连接已变化，请重新操作"))
            else:
                success(data)

        def problem(msg):
            if self.ticket == ticket:
                failed(tr(msg))

        if not trn or not self.w.ops.submit(
            ("lab-pick", id(self), ticket),
            lambda: request(trn, payload),
            finish,
            problem,
            owner=self,
        ):
            failed(tr("连接不可用"))


class Picker(RemoteDialog):
    def __init__(self, page, path, config=False):
        super().__init__(page, "选择超参数文件" if config else "选择训练日志")
        self.picked = ""
        self.dir = ""
        self.entries = []
        self.config = config
        head = heading(self.box, "远端目录", "folder")
        self.path = QLineEdit(path or "~")
        self.path.setAccessibleName(tr("远端目录"))
        self.path.returnPressed.connect(self.load)
        head.addWidget(self.path, 1)
        button(head, "~", lambda: self.load("~"), "link")
        button(
            head,
            "",
            lambda: self.load(posixpath.dirname(self.dir) or "/"),
            "icon",
            "up",
            tr("上一级"),
        )
        button(head, "", self.load, "icon", "refresh", tr("刷新"))
        self.query = QLineEdit()
        self.query.setPlaceholderText(tr("筛选当前目录中的文件"))
        self.query.setClearButtonEnabled(True)
        self.query.textChanged.connect(self.filter)
        self.box.addWidget(self.query)
        self.list = table(self.box, [tr("名称"), tr("大小")], 0, 36)
        self.list.cellDoubleClicked.connect(self.choose)
        self.list.itemSelectionChanged.connect(self.select)
        footer = frame(self.box)
        self.status = label(footer, "", 12, GRAY, stretch=1, wrap=True)
        button(footer, tr("取消"), self.reject)
        self.ok = button(footer, tr("确定"), self.choose, "primary")
        self.ok.setEnabled(False)
        for btn in self.findChildren(type(self.ok)):
            btn.setDefault(False)
            btn.setAutoDefault(False)
        QTimer.singleShot(0, self, self.load)

    def select(self):
        i = self.list.currentRow()
        if 0 <= i < len(self.entries):
            name, folder, _ = self.entries[i]
            self.ok.setText(tr("打开目录") if folder else tr("选择文件"))
            self.ok.setEnabled(True)
            self.status.setText(name)

    def choose(self, *args):
        i = self.list.currentRow()
        if 0 <= i < len(self.entries):
            name, folder, _ = self.entries[i]
            path = posixpath.join(self.dir, name)
            if folder:
                self.load(path)
            else:
                self.picked = path
                self.accept()

    def filter(self):
        from .settings import size

        q = self.query.text().strip().casefold()
        self.entries = [
            row for row in getattr(self, "rows", []) if q in row[0].casefold()
        ]
        self.list.setRowCount(0)
        self.list.setRowCount(len(self.entries))
        self.ok.setEnabled(False)
        for i, (name, folder, n) in enumerate(self.entries):
            item = cell(self.list, i, 0, name, INK)
            item.setIcon(icon("folder" if folder else "log", BLUE if folder else GRAY))
            cell(self.list, i, 1, "—" if folder else size(n), GRAY)

    def load(self, path=None):
        self.status.setText(tr("正在读取目录…"))
        self.rows = []
        self.filter()

        def ready(data):
            self.dir = data["path"]
            self.path.setText(self.dir)
            self.query.clear()
            self.rows = data["rows"]
            self.filter()
            self.status.setText(
                tr("只显示前 768 项，请缩小范围")
                if data["limited"]
                else tr("{0} 项").format(len(self.rows))
            )

        self.call(
            dict(action="browse", path=path or self.path.text().strip()),
            ready,
            self.status.setText,
        )


class Config(RemoteDialog):
    def __init__(self, page, section=0):
        super().__init__(page, "监控配置", 810, 632)
        self.state = page.state
        self.cfg = self.state.cfg
        self.changed = False
        self.rows = []
        self.items = {r["pid"]: r for r in self.cfg["items"]}
        top = heading(self.box, "监控配置", "controls")
        label(top, page.title + "  /  " + self.state.name, 13, GRAY, stretch=1)
        self.enabled = QCheckBox(tr("持续监控"))
        self.enabled.setChecked(self.cfg["enabled"])
        top.addWidget(self.enabled)
        nav = frame(self.box, gap=4)
        self.tabs = [
            choice(nav, tr(t), lambda i=i: self.switch(i), i == section)
            for i, t in enumerate(("数据来源", "关联进程", "健康规则"))
        ]
        nav.addStretch()
        self.stack = QStackedWidget()
        self.box.addWidget(self.stack, 1)
        self.inputs = {}
        self.flags = {}
        self.sources()
        self.processes()
        self.rules()
        bottom = frame(self.box)
        self.status = label(bottom, "", 12, GRAY, stretch=1, wrap=True)
        button(bottom, tr("取消"), self.reject)
        self.save_btn = button(bottom, tr("保存配置"), self.save, "primary", "save")
        self.switch(section)
        if section == 0:
            self.resize(self.width(), min(542, self.height()))

    def body(self):
        w = QWidget()
        self.stack.addWidget(w)
        return layout(w, True, gap=8)

    def switch(self, i):
        for j, b in enumerate(self.tabs):
            b.setChecked(i == j)
        self.stack.setCurrentIndex(i)
        if i == 1 and not self.rows:
            self.scan()

    def flag(self, box, key, title):
        check = QCheckBox(tr(title))
        check.setChecked(self.cfg[key])
        box.addWidget(check)
        self.flags[key] = check
        return check

    def sources(self):
        box = self.body()
        _, body = scroller(box)
        src = frame(body, "card", True, 14, 7)
        head = heading(src, "指标来源", "chart")
        label(head, "TensorBoard", 12, BLUE, stretch=1)
        path = label(
            src, self.page.lab.live[self.page.key][1].board.logdir, 13, GRAY, wrap=True
        )
        path.setTextInteractionFlags(Qt.TextSelectableByMouse)
        for key, title, glyph, ph in [
            ("log", "训练日志", "log", "可选，选择远端文本文件"),
            ("config", "超参数", "controls", "留空使用 TensorBoard HParams"),
        ]:
            card = frame(body, "card", True, 14, 7)
            head = heading(card, title, glyph)
            label(
                head,
                ".log / .out / .err / .txt" if key == "log" else "JSON / YAML / TOML",
                12,
                GRAY,
                stretch=1,
            )
            row = frame(card)
            edit = QLineEdit(self.cfg[key])
            edit.setClearButtonEnabled(True)
            edit.setPlaceholderText(tr(ph))
            edit.setAccessibleName(tr(title))
            row.addWidget(edit, 1)
            self.inputs[key] = edit
            button(row, tr("选择文件"), lambda k=key: self.pick(k), "", "folder")
            if key == "log":
                self.flag(card, "archive_log", "归档时保存已读日志片段")
                label(
                    card,
                    tr(
                        "按新增内容读取，最多保留 2,000 行或 2 MiB。默认仅在内存中查看。"
                    ),
                    12,
                    GRAY,
                    wrap=True,
                )
        self.fresh = QCheckBox(tr("开始新的训练批次，重新记录资源与事件"))
        body.addWidget(self.fresh)

    def pick(self, k):
        path = (
            self.inputs[k].text().strip()
            or self.page.lab.live[self.page.key][1].board.logdir
        )
        d = Picker(self.page, posixpath.dirname(path.rstrip("/")) or "~", k == "config")
        if d.exec():
            self.inputs[k].setText(d.picked)
        d.deleteLater()

    def processes(self):
        box = self.body()
        top = frame(box)
        self.query = QLineEdit()
        self.query.setPlaceholderText(tr("搜索 PID、进程名或目录"))
        self.query.setClearButtonEnabled(True)
        self.query.textChanged.connect(self.filter)
        top.addWidget(self.query, 1)
        button(top, tr("清空选择"), self.clear_selection, "link", "closeNotice")
        button(top, tr("重新检测"), self.scan, "", "refresh")
        self.list = table(
            box, ["PID", tr("进程名"), "RSS MiB", tr("工作目录"), tr("匹配依据")], 3
        )
        self.list.setSelectionMode(QAbstractItemView.NoSelection)
        for i, w in [(0, 104), (1, 128), (2, 86), (4, 110)]:
            self.list.setColumnWidth(i, w)
        self.list.itemChanged.connect(self.select)
        self.summary = label(box, "", 12, BLUE, wrap=True)
        self.show_selection()
        label(
            box,
            tr("只列出当前 SSH 用户的进程。多卡或分布式任务可选多个进程。"),
            12,
            GRAY,
            wrap=True,
        )

    def clear_selection(self):
        self.items.clear()
        self.filter()
        self.show_selection()

    def show_selection(self):
        self.summary.setText(
            tr("已选进程") + "  " + (", ".join(map(str, self.items)) or "—")
        )

    def select(self, item):
        if item.column() != 0:
            return
        target = self.visible_rows[item.row()]
        pid = target["pid"]
        if item.checkState() == Qt.Checked:
            if len(self.items) >= 32 and pid not in self.items:
                self.status.setText(tr("最多关联 32 个训练进程"))
                item.setCheckState(Qt.Unchecked)
                return
            self.items[pid] = target
        else:
            self.items.pop(pid, None)
        self.show_selection()

    def filter(self):
        query = self.query.text().lower().strip()
        self.visible_rows = [
            p
            for p in self.rows
            if query in f"{p['pid']} {p['name']} {p['cwd']}".lower()
        ]
        self.list.blockSignals(True)
        self.list.setRowCount(0)
        self.list.setRowCount(len(self.visible_rows))
        for i, p in enumerate(self.visible_rows):
            it = cell(self.list, i, 0, p["pid"])
            it.setFlags(it.flags() | Qt.ItemIsUserCheckable)
            saved = self.items.get(p["pid"])
            it.setCheckState(
                Qt.Checked
                if saved and signature([saved]) == signature([p])
                else Qt.Unchecked
            )
            cell(self.list, i, 1, p["name"])
            cell(self.list, i, 2, pretty(p.get("rss")), GRAY)
            cell(self.list, i, 3, p["cwd"])
            cell(
                self.list,
                i,
                4,
                tr("写入事件文件") if p.get("writer") else "—",
                TEAL if p.get("writer") else GRAY,
            )
        self.list.blockSignals(False)

    def scan(self):
        self.status.setText(tr("正在检查进程…"))

        def ready(reply):
            self.rows = reply["rows"]
            available = {p["pid"] for p in self.rows}
            self.rows.extend(r for pid, r in self.items.items() if pid not in available)
            self.filter()
            self.status.setText(tr("部分进程未列出") if reply["limited"] else "")

        self.call(
            dict(
                action="processes",
                path=self.page.lab.live[self.page.key][1].board.logdir,
                run=self.state.name,
            ),
            ready,
            self.status.setText,
        )

    def rules(self):
        box = self.body()
        _, body = scroller(box)
        card = frame(body, "card", True, 14, 8)
        heading(card, "资源预警", "gpu").addStretch()
        for k, title, lo, hi, suffix in [
            ("interval", "资源采样间隔", 2, 60, " s"),
            ("vram", "单张 GPU 显存占比", 0, 100, " %"),
            ("rss", "进程内存合计", 0, 1048576, " GiB"),
            ("cpu", "进程 CPU 合计", 0, 65535, " %"),
            ("duration", "连续超限时间", 0, 86400, " s"),
        ]:
            self.number(card, k, title, lo, hi, suffix)
        label(
            card,
            tr("资源上限设为 0 时关闭该项。仅在连续有效采样下计时。"),
            12,
            GRAY,
            wrap=True,
        )
        health = frame(body, "card", True, 14, 8)
        heading(health, "训练健康", "bell").addStretch()
        self.number(health, "stall", "训练步数或指标停滞", 0, 86400, " s")
        self.watch = combo(
            health,
            [("", tr("跟踪全部指标"))] + [(s, s) for s in self.page.tags],
            self.cfg["watch_tag"],
            name="目标指标",
            stretch=0,
        )
        flags = frame(health)
        self.flag(flags, "invalid", "NaN / Inf")
        self.flag(flags, "exit", "进程退出")
        self.flag(flags, "notify", "异常通知")
        flags.addStretch()

    def number(self, box, key, title, lo, hi, suffix):
        row = frame(box)
        label(row, tr(title), 13, INK, stretch=1)
        x = QSpinBox()
        x.setAccessibleName(tr(title))
        x.setRange(lo, hi)
        x.setSuffix(suffix)
        x.setValue(self.cfg[key])
        x.setFixedWidth(160)
        row.addWidget(x)
        self.inputs[key] = x

    def save(self):
        if self.state is not self.page.lab.sampling.find(
            self.page.key, self.state.name
        ):
            self.status.setText(tr("训练批次已更改，请重新打开监控配置。"))
            return
        cfg = dict(
            self.cfg,
            items=list(self.items.values()),
            enabled=self.enabled.isChecked(),
            watch_tag=self.watch.currentData(),
        )
        cfg.update({k: x.isChecked() for k, x in self.flags.items()})
        cfg.update(
            {
                k: x.value() if isinstance(x, QSpinBox) else x.text().strip()
                for k, x in self.inputs.items()
            }
        )
        fresh = self.fresh.isChecked()
        if (
            fresh
            or (
                self.cfg["items"]
                and signature(self.cfg["items"]) != sorted(signature(cfg["items"]))
            )
        ) and (self.state.history or self.state.events or self.state.log.lines):
            if not self.w.ask(
                tr(
                    "将开始新的训练批次。仅保留上一批次的事件摘要，需要完整记录请先归档。确定继续？"
                )
            ):
                return

        def complete(data):
            self.save_btn.setEnabled(True)
            for k in ("config", "log"):
                if data.get(k + "Error"):
                    self.status.setText(tr(data[k + "Error"]))
                    return
            if (
                not self.page.lab.sampling.find(self.page.key, self.state.name)
                is self.state
            ):
                self.status.setText(tr("训练批次已更改，请重新打开监控配置。"))
                return
            state = self.page.lab.sampling.configure(self.state, cfg, fresh)
            if cfg["enabled"] and data:
                state.receive(data)
            self.accept()

        data = {
            k: cfg[k] for k in ("config", "log") if cfg[k] and self.cfg[k] != cfg[k]
        }
        if data:
            self.save_btn.setEnabled(False)
            self.status.setText(tr("正在验证远端文件…"))

            def failed(msg):
                self.save_btn.setEnabled(True)
                self.status.setText(msg)

            self.call(dict(action="observe", **data), complete, failed)
        else:
            complete({})


def batches(parent, state):
    from .runstate import TITLES

    d, box = sheet(parent, "历史批次", 820, 475)
    top = heading(box, "历史批次", "clock")
    label(top, state.name, 13, GRAY, stretch=1)
    info = label(box, "", 13, INK, wrap=True)
    rows = table(box, [tr("时间"), tr("事件"), "PID", tr("触发值"), tr("状态")], 1, 36)
    for j, width in [(0, 140), (2, 148), (3, 112), (4, 112)]:
        rows.setColumnWidth(j, width)

    def display(batch_index):
        b = state.prior[batch_index]
        info.setText(
            "PID "
            + (" / ".join(map(str, b["pids"])) or "—")
            + "    ·    Step "
            + str(b["step"] if b["step"] is not None else "—")
            + "    ·    "
            + tr("最近记录")
            + "  "
            + moment(b["last"], True)
        )
        rows.setRowCount(len(b["events"]))
        for i, e in enumerate(b["events"]):
            k = e["kind"]
            detail = ("GPU " + str(e.get("scope")) + "  " if k == "vram" else "") + tr(
                TITLES[k]
            )
            suffix = {
                "vram": " %",
                "cpu": " %",
                "rss": " GiB",
                "silent": " s",
                "stall": " s",
            }.get(k)
            status = tr(
                "已记录"
                if k == "params"
                else "已复核"
                if e.get("reviewed")
                else "已恢复"
                if e.get("recovered")
                else "未复核"
            )
            for j, v in enumerate(
                (
                    moment(e["stamp"], True),
                    detail,
                    " / ".join(map(str, e.get("pids", []))) or "—",
                    pretty(e.get("value")) + suffix if suffix else "—",
                    status,
                )
            ):
                cell(rows, i, j, v)

    combo(
        top,
        [
            (
                i,
                moment(b["since"], True)
                + "   ·   "
                + tr("事件")
                + " "
                + str(len(b["events"])),
            )
            for i, b in enumerate(state.prior)
        ],
        0,
        display,
        name="历史批次",
    )
    display(0)
    label(
        box,
        tr("仅保留最近 8 个历史批次，每批最多 32 条事件摘要。完整回放需要单独归档。"),
        12,
        GRAY,
        wrap=True,
    )
    button(box, tr("关闭"), d.accept)
    d.exec()
    d.deleteLater()
