"""Connection entry, theme switching and live resource cards."""

import ipaddress
from pathlib import Path

from PySide6.QtCore import QStringListModel, Qt
from PySide6.QtGui import QColor, QPalette
from PySide6.QtWidgets import (
    QApplication,
    QCompleter,
    QHeaderView,
    QLabel,
    QMenu,
    QMessageBox,
    QScrollArea,
    QTreeWidget,
    QTreeWidgetItem,
    QWidget,
)

import visual
from dialogs import ServerEditor
from inspector import host_panel, watch_panel
from preferences import settings, split_layout
from visual import (
    BLUE,
    GRAY,
    INK,
    RED,
    TEAL,
    VIOLET,
    Plot,
    badge,
    button,
    frame,
    icon,
    label,
    layout,
    line,
)

PAGES = [
    ("资源监视", "gpu"),
    ("TensorBoard", "chart"),
    ("进程监视", "tasks"),
    ("终端", "terminal"),
    ("文件传输助手", "files"),
]
EXTRA_CSS = """
QTreeWidget {background:#FFFFFF;alternate-background-color:#F6F8FC;border:0;outline:0;}
QTreeWidget::item{min-height:30px;padding:0 3px;}
QTreeWidget::item:selected{background:#DFE8FF;color:#173999;}
QHeaderView::section{background:#EFF3FA;color:#607490;text-align:left;border:0;padding:7px;}
QProgressBar{border:none;background:#E8EDF6;border-radius:3px;}
QProgressBar::chunk{background:#3853D9;border-radius:3px;}
QFrame#entry {background:#FFFFFF;border:1px solid #DFE5EF;border-radius:16px;}
QDialog#embedded {background:transparent;}
QPushButton#nav,QPushButton#selected {min-height:38px;}
"""
DARK_MAP = {
    "#192842": "#E1E8F6",
    "#F4F6FA": "#101726",
    "#DFE5EF": "#304158",
    "#DEE5F0": "#29394E",
    "#E7EBF2": "#31425B",
    "#FFFFFF": "#192438",
    "white;": "#192438;",
    "#D9E0EC": "#3A4C64",
    "#F3F6FC": "#283951",
    "#E0E7FD": "#374569",
    "#EDF2FF": "#273957",
    "#F3F6FB": "#25354B",
    "#E9EFFF": "#283F70",
    "#304EC4": "#ADC5FF",
    "#EDF2FB": "#253D5B",
    "#AE3540": "#FF939F",
    "#F0F3F8": "#29384D",
    "#E1E6EF": "#29384D",
    "#CCD6E4": "#40516D",
    "#F1F4F9": "#1D2A40",
    "#DDE4F1": "#394868",
    "#CDD6E5": "#485A77",
    "#F6F8FC": "#1D2A40",
    "#EFF3FA": "#26354D",
    "#607490": "#C2CEE0",
    "#DFE8FF": "#334D7E",
    "#173999": "#D1E0FF",
    "#E8EDF6": "#34435C",
    "color:#3759DB": "color:#A6BDFF",
    "color:#192438;": "color:#F7F9FF;",
}


def theme(mode):
    app = QApplication.instance()
    visual.DARK = mode == "深夜"
    css = visual.CSS + EXTRA_CSS
    if visual.DARK:
        for key, val in DARK_MAP.items():
            css = css.replace(key, val)
    elif mode == "薄荷":
        css = (
            css.replace("#F4F6FA", "#E7F4F1")
            .replace("#3759DB", "#087968")
            .replace("#E9EFFF", "#D5F1E9")
            .replace("#304EC4", "#007667")
        )
    palette = app.style().standardPalette()
    bg = "#101726" if visual.DARK else "#E7F4F1" if mode == "薄荷" else "#F4F6FA"
    for role, col in [
        (QPalette.Window, bg),
        (QPalette.Base, "#192438" if visual.DARK else "#fff"),
        (QPalette.Text, visual.tone(INK)),
        (QPalette.WindowText, visual.tone(INK)),
        (QPalette.ButtonText, visual.tone(INK)),
        (QPalette.Highlight, BLUE),
    ]:
        palette.setColor(role, QColor(col))
    app.setPalette(palette)
    arrow = Path(__file__).with_name("arrow.svg").as_posix()
    app.setStyleSheet(
        css + f'QComboBox::down-arrow {{image:url("{arrow}"); width:16px;height:16px;}}'
    )
    for w in app.allWidgets():
        if (
            isinstance(w, QLabel)
            and w.property("ink")
            and "background:" not in w.styleSheet()
        ):
            import re

            w.setStyleSheet(
                re.sub(
                    r"color:#[0-9a-fA-F]+",
                    "color:" + visual.tone(w.property("ink")),
                    w.styleSheet(),
                )
            )


def switch_theme(w, btn):
    menu = QMenu(w)
    modes = ["云白", "深夜", "薄荷"]
    for title in modes:
        menu.addAction(title)
    action = menu.exec(btn.mapToGlobal(btn.rect().bottomLeft()))
    if action:
        set_theme(w, action.text())
    menu.deleteLater()


def set_theme(w, mode):
    theme(mode)
    try:
        w.theme_file.write_text(mode, encoding="utf8")
    except OSError as err:
        w.log("主题", str(err))
    w.render()


def endpoint(host, port):
    host = host.strip().casefold().rstrip(".")
    try:
        host = ipaddress.ip_address(host).compressed
    except ValueError:
        try:
            host = host.encode("idna").decode()
        except UnicodeError:
            pass
    return (host, port)


def identity(server):
    return endpoint(server.host, server.ssh), server.user


class EntryForm(ServerEditor):
    def __init__(self, w):
        super().__init__(w, [])
        self.w = w
        self.setWindowFlags(Qt.Widget)
        self.setObjectName("embedded")
        self.box.itemAt(0).widget().setText("连接服务器")
        self.box.itemAt(1).widget().setText("输入 SSH 信息。已连接的服务器会直接打开。")
        self.auto.hide()
        self.box.setSpacing(10)
        self.form.setVerticalSpacing(8)
        self.box.insertStretch(self.box.count() - 2, 1)
        action = self.box.itemAt(self.box.count() - 1).layout()
        action.itemAt(1).widget().setText("返回工作区")
        action.itemAt(2).widget().setText("连接服务器")
        self.setMinimumWidth(440)
        self.model = QStringListModel(self)
        self.suggestions = {}
        for field in (self.host, self.name, self.user):
            completer = QCompleter(self.model, field)
            completer.setCaseSensitivity(Qt.CaseInsensitive)
            completer.setFilterMode(Qt.MatchContains)
            completer.setCompletionMode(QCompleter.PopupCompletion)
            field.setCompleter(completer)
            # QLineEdit inserts the display string during activation. Apply the
            # individual values after that insertion, including after refocus.
            completer.activated[str].connect(self.fill_profile, Qt.QueuedConnection)

    def suggest(self):
        self.suggestions = {
            f"{n.server.name}    ·    {n.server.user}@{n.server.host}:{n.server.ssh}": n
            for n in self.w.nodes
            if n.archived
        }
        if list(self.suggestions) != self.model.stringList():
            self.model.setStringList(list(self.suggestions))

    def fill_profile(self, title):
        n = self.suggestions.get(title)
        if n is None:
            return
        self.load_server(n)

    def load_server(self, n):
        self.clear_secrets()
        s = n.server
        self.host.setText(s.host)
        self.user.setText(s.user)
        self.name.setText("" if s.name == s.default_name else s.name)
        self.ssh.setValue(s.ssh)
        self.key.setText(s.key)
        self.auth.setCurrentIndex(max(0, self.auth.findData(s.auth)))
        self.interval.setValue(s.interval)

    def open_saved(self, n):
        if n.conn or n.retry_at or n.server.auth in ("agent", "key"):
            self.w.enter(n)
            return
        self.load_server(n)
        (self.password if n.server.auth == "password" else self.inline_key).setFocus()

    def clear_fields(self):
        self.clear_secrets()
        for field in (
            self.name,
            self.host,
            self.user,
            self.key,
        ):
            field.clear()
        self.ssh.setValue(22)
        self.auth.setCurrentIndex(0)
        self.interval.setValue(3)

    def reject(self):
        self.w.home(False)

    def submit(self):
        key = endpoint(self.host.text(), self.ssh.value()), self.user.text().strip()
        same = next(
            (n for n in self.w.nodes if identity(n.server) == key),
            None,
        )
        if same and (same.conn or same.retry_at):
            self.clear_fields()
            self.w.enter(same)
            return
        try:
            s = self.read()
            secret = self.form_secret()
            if same:
                s.conda = same.server.conda
                s.boards = same.server.boards
                s.watches = same.server.watches
                if (
                    same.archived
                    and same.server != s
                    and not self.w.ask("是否更新这台服务器的 SSH 存档？")
                ):
                    return
                same.server = s
                node = same
            else:
                node = self.w.new_node(s)
                choice = QMessageBox.question(
                    self,
                    "保存 SSH 存档",
                    f"是否保存 {s.display} 的连接配置？",
                    QMessageBox.Yes | QMessageBox.No | QMessageBox.Cancel,
                    QMessageBox.No,
                )
                if choice == QMessageBox.Cancel:
                    return
                node.archived = choice == QMessageBox.Yes
                self.w.nodes.append(node)
            self.clear_fields()
            self.w.save()
            self.w.enter(node, secret)
        except InterruptedError:
            return
        except ValueError as exc:
            QMessageBox.warning(self, "检查连接信息", str(exc))


def entry(w):
    page = QWidget()
    outer = layout(page, True, (36, 20, 36, 22), 14)
    top = frame(outer)
    label(top, "").setPixmap(w.windowIcon().pixmap(40, 40))
    label(top, "RemoteAnything", 23, INK, 750)
    top.addStretch()
    theme_btn = button(top, "主题", lambda: switch_theme(w, theme_btn), "", "theme")
    row = frame(outer, gap=22, stretch=1)
    side = frame(row, "entry", True, 20, 12, stretch=4)
    label(side, "我的服务器", 19, INK, 700)
    label(side, "选择已保存的服务器，或添加新的连接。", 13, GRAY, wrap=True)
    w.saved_empty = label(
        side, "还没有连接记录，连接时可选择存档。", 13, GRAY, wrap=True
    )
    w.saved_tree = ServerTree(w, True)
    side.addWidget(w.saved_tree, 1)
    bottom = frame(side)
    button(bottom, "设置", lambda: settings(w), "link", "settings")
    bottom.addStretch()
    button(bottom, "进入全部服务器", lambda: w.enter(None), "", "all")
    form = frame(row, "entry", True, gap=0, stretch=6)
    scroll = QScrollArea()
    scroll.setWidgetResizable(True)
    scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
    w.form = EntryForm(w)
    scroll.setWidget(w.form)
    form.addWidget(scroll, 1)
    w.entry_split = split_layout(w, "entry", row, [440, 690])
    return page


class ServerTree(QTreeWidget):
    """Persistent host / account / port tree, shared by the entry page and sidebar."""

    def __init__(self, window, welcome):
        super().__init__()
        self.w = window
        self.welcome = welcome
        self.signature = None
        self.setHeaderHidden(True)
        self.setIndentation(16 if welcome else 12)
        self.setColumnCount(3 if welcome else 2)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setRootIsDecorated(True)
        self.setUniformRowHeights(True)
        self.header().setStretchLastSection(False)
        self.header().setMinimumSectionSize(20)
        self.header().setSectionResizeMode(0, QHeaderView.Stretch)
        self.header().setSectionResizeMode(1, QHeaderView.Fixed)
        self.setColumnWidth(1, 65 if welcome else 50)
        if welcome:
            self.header().setSectionResizeMode(2, QHeaderView.Fixed)
            self.setColumnWidth(2, 34)
        self.itemClicked.connect(self.activate_node)
        self.itemActivated.connect(self.keyboard_select)
        self.setExpandsOnDoubleClick(False)
        self.setStyleSheet(
            "QTreeWidget{border:none;background:transparent;} QTreeWidget::item{min-height:34px; padding:0px;}"
        )
        self.menu_buttons = {}

    def keyboard_select(self, item, col):
        if self.hasFocus() and not QApplication.mouseButtons():
            self.activate_node(item, col)

    def activate_node(self, item, col):
        node = item.data(0, Qt.UserRole)
        if node is None:
            item.setExpanded(not item.isExpanded())
        elif self.welcome:
            self.w.form.open_saved(node)
        else:
            self.w.select(node)

    def sync(self):
        w = self.w
        sig = (
            visual.DARK,
            tuple(
                (n, identity(n.server), n.server.name, n.state, n.archived)
                for n in w.nodes
            ),
        )
        if sig != self.signature:
            scroll = self.verticalScrollBar().value()
            collapsed = set()
            for i in range(self.topLevelItemCount()):
                host = self.topLevelItem(i)
                if not host.isExpanded():
                    collapsed.add((host.text(0),))
                for j in range(host.childCount()):
                    user = host.child(j)
                    if not user.isExpanded():
                        collapsed.add((host.text(0), user.text(0)))
            self.clear()
            self.menu_buttons = {}
            self.leaves = {}
            self.signature = sig
            groups = {}
            for n in w.nodes:
                s = n.server
                host = endpoint(s.host, s.ssh)[0]
                groups.setdefault(host, {}).setdefault(s.user, []).append(n)
            for address, users in sorted(groups.items()):
                host = QTreeWidgetItem(self, [address])
                host.setIcon(0, icon("server", BLUE))
                host.setFirstColumnSpanned(True)
                host.setToolTip(0, address)
                font = host.font(0)
                font.setBold(True)
                host.setFont(0, font)
                for user, nodes in sorted(users.items()):
                    account = QTreeWidgetItem(host, [user])
                    account.setFirstColumnSpanned(True)
                    account.setToolTip(0, user)
                    account.setForeground(0, QColor(visual.tone(BLUE)))
                    for n in sorted(nodes, key=lambda n: n.server.ssh):
                        s = n.server
                        color = (
                            TEAL
                            if n.active
                            else RED
                            if n.error
                            else BLUE
                            if n.conn
                            else GRAY
                        )
                        name = str(s.ssh)
                        if self.welcome or s.name != s.default_name:
                            name += "  ·  " + s.name
                        if not n.archived:
                            name += "  ·  临时"
                        leaf = QTreeWidgetItem(account, [name, n.state])
                        leaf.setData(0, Qt.UserRole, n)
                        leaf.setToolTip(0, s.display)
                        leaf.setForeground(1, QColor(visual.tone(color)))
                        leaf.setTextAlignment(1, Qt.AlignCenter)
                        leaf.setIcon(0, icon("dot", color))
                        self.leaves[n] = leaf
                        if self.welcome:
                            tools = QWidget()
                            box = layout(tools, gap=0)
                            b = button(
                                box,
                                "",
                                lambda n=n: self.w.server_menu(n, self.menu_buttons[n]),
                                "icon",
                                "more",
                                "管理服务器",
                            )
                            self.menu_buttons[n] = b
                            self.setItemWidget(leaf, 2, tools)
                    account.setExpanded((address, user) not in collapsed)
                host.setExpanded((address,) not in collapsed)
            self.verticalScrollBar().setValue(scroll)
        if not self.welcome:
            if w.filter in self.leaves:
                target = self.leaves[w.filter]
                if self.currentItem() is not target:
                    self.setCurrentItem(target)
            else:
                self.clearSelection()


def saved_rows(w):
    w.form.suggest()
    w.saved_empty.setVisible(not w.nodes)
    w.saved_tree.sync()


def pair_card(w, n, box, target, key=None):
    line(box)
    row = frame(box)
    if key:
        gpu, pid, start, name = key
        badge(row, f"GPU {gpu}", 2)
        label(row, name, 14, INK, 600, 1)
        label(row, f"PID  {pid}", 13, GRAY, 600)
        titles = ["GPU 显存", "CPU 内存 · RSS"]
    else:
        badge(row, "CPU", 2)
        label(row, f"{target.cores} 个逻辑核心", 14, INK, 600, 1)
        titles = ["CPU 利用率", "系统内存"]
    charts = frame(box, gap=24)
    parts = []
    for title, col in zip(titles, [TEAL, VIOLET]):
        side = frame(charts, vertical=True, stretch=1)
        top = frame(side)
        label(top, title, 13, GRAY, 600)
        top.addStretch()
        val = label(top, "", 18, col, 650)
        plot = Plot(col)
        plot.setFixedHeight(125)
        side.addWidget(plot)
        parts.append((val, plot))
    split_layout(w, "process" if key else "cpu", charts, [460, 460])
    w.series[target] = (n, parts, key is not None)
    refresh_pair(w, target)


def refresh_pair(w, target):
    n, parts, proc = w.series[target]
    for idx, (val, plot) in enumerate(parts, 1):
        data = target.samples
        latest = data[-1][idx]
        unit = " MiB" if proc else ("%" if idx == 1 else " GiB")
        text = (
            "—"
            if latest is None
            else (
                f"{latest:.1f}" + unit
                if proc or idx == 1
                else f"{latest:.2f} / {target.total:.1f} GiB"
            )
        )
        val.setText(text)
        top = (
            max((s[idx] or 0 for s in data), default=1) * 1.15
            if proc
            else (100 if idx == 1 else target.total)
        )
        plot.series(data, idx, max(5, n.server.interval * 2.6), w.seconds, top, unit)


def monitoring(w, n, card):
    if w.page == 0:
        if n.active:
            host_panel(w, n, card)
        if n.cpu.samples:
            pair_card(w, n, card, n.cpu)
        elif n.proc_error:
            label(card, n.proc_error, 13, GRAY, wrap=True)
        return
    watch_panel(w, n, card)
    if not n.active:
        label(card, "连接后显示 GPU 进程及其内存曲线。", 13, GRAY)
    elif n.proc_error:
        label(card, n.proc_error, 13, GRAY, wrap=True)
    elif not n.processes:
        label(card, "暂无 GPU 进程。" if n.cpu.samples else "正在采集进程…", 13, GRAY)
    else:
        line(card)
        groups = sorted({key[0] for key in n.processes})
        if n.selected_gpu not in groups:
            n.selected_gpu = None
        keys = sorted(
            (
                key
                for key in n.processes
                if n.selected_gpu is None or n.selected_gpu == key[0]
            ),
            key=lambda k: (k[0], k[1]),
        )
        limit = 8
        last = (len(keys) - 1) // limit
        n.proc_page = min(n.proc_page, last)
        row = frame(card)
        label(row, "GPU 进程", 15, INK, 650)

        def page(value):
            n.proc_page = value
            w.render()

        def select(i):
            n.selected_gpu = combo.itemData(i)
            page(0)

        from PySide6.QtWidgets import QComboBox

        combo = QComboBox()
        combo.addItem("全部 GPU", None)
        for gpu in groups:
            combo.addItem(f"GPU {gpu}", gpu)
        combo.setCurrentIndex(
            0 if n.selected_gpu is None else groups.index(n.selected_gpu) + 1
        )
        combo.activated.connect(select)
        row.addWidget(combo)
        row.addStretch()
        if last:
            button(row, "上一页", lambda: page(n.proc_page - 1)).setEnabled(
                n.proc_page > 0
            )
            label(row, f"{n.proc_page + 1} / {last + 1}", 12, GRAY)
            button(row, "下一页", lambda: page(n.proc_page + 1)).setEnabled(
                n.proc_page < last
            )
        visible = keys[n.proc_page * limit : (n.proc_page + 1) * limit]
        for gpu in groups:
            subset = [k for k in visible if k[0] == gpu]
            if not subset:
                continue
            header = frame(card)
            badge(header, f"GPU {gpu}", 2)
            label(header, f"{sum(k[0] == gpu for k in keys)} 个进程", 12, GRAY)
            header.addStretch()
            for key in [None] + subset:
                row = frame(card)
                fields = (
                    ["PID", "Process name", "GPU 显存", "CPU 内存"]
                    if key is None
                    else [str(key[1]), key[3], "", ""]
                )
                cells = []
                for text, width in zip(fields, [82, 0, 120, 120]):
                    cell = label(
                        row,
                        text,
                        13 if key else 12,
                        INK if key else GRAY,
                        500,
                        0 if width else 1,
                    )
                    if width:
                        cell.setFixedWidth(width)
                    cells.append(cell)
                if key:
                    w.process_cells[n.processes[key]] = cells[-2:]
            for key in subset:
                pair_card(w, n, card, n.processes[key], key)
