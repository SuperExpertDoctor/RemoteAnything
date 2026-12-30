"""Connection entry, theme switching and live resource cards."""

import ipaddress
import time
from pathlib import Path

from PySide6.QtCore import QStringListModel, Qt
from PySide6.QtGui import QColor, QPalette
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QCompleter,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMenu,
    QMessageBox,
    QTreeWidget,
    QTreeWidgetItem,
)

import visual
from dialogs import ServerEditor
from i18n import tr
from inspector import host_panel
from preferences import split_layout
from tasks.process_watch import WatchPanel, add_rule
from visual import (
    BLUE,
    GRAY,
    INK,
    TEAL,
    VIOLET,
    Plot,
    badge,
    frame,
    label,
    line,
)

PAGES = {
    0: ("资源监视", "gpu"),
    1: ("TensorBoard", "chart"),
    10: ("科研工具", "research"),
    6: ("GPU 资源雷达", "radar"),
    2: ("进程管理", "tasks"),
    11: ("用户管理", "user"),
    12: ("进程历史", "clock"),
    13: ("异常事件", "bell"),
    14: ("处置记录", "log"),
    3: ("终端", "terminal"),
    4: ("文件传输助手", "files"),
    9: ("Git Graph", "git"),
    8: ("Prompt Template", "copy"),
}
EXTRA_CSS = """
QPushButton#sessionToggle {min-height:26px;padding:0 8px;font-size:13px;border-radius:6px;color:#304EC4;background:#EDF2FF;border-color:#D9E0EC;}
QPushButton#sessionToggle:hover {background:#DFE8FF;}
QPushButton#sessionToggle:checked {color:#AE3540;background:#FFFFFF;border-color:#D9E0EC;}
QPushButton#sessionToggle:checked:hover {border-color:#BB3D49;}
QPushButton#sessionToggle:disabled {background:#F0F3F8;color:#8B9BB2;border-color:#E1E6EF;}
QPushButton#rename {text-align:left;background:transparent;border:none;font-size:14px;font-weight:650;min-height:23px;padding:0 3px;}
QPushButton#rename:hover {color:#304EC4;background:#E9EFFF;}
QToolButton#tabClose {border:0;background:transparent;color:#607490;font-size:17px;border-radius:6px;}
QToolButton#tabClose:hover {background:#D9E0EC;color:#192842;}
QPushButton#manager {padding:0 14px; font-size:14px; border:0; background:transparent; min-height:36px;}
QPushButton#manager:hover,QPushButton#manager:checked {color:#304EC4; background:#E9EFFF;font-weight:650;}
QCheckBox#branch {padding-left:10px; spacing:7px;border:1px solid #D9E0EC; border-radius:9px; background:#FFFFFF;font-size:13px;font-weight:550;}
QCheckBox#branch:checked,QCheckBox#branch:indeterminate {border:1px solid #5474E9; color:#304EC4; background:#EDF2FF;}
QCheckBox#branch:hover,QCheckBox#branch:focus {border:1px solid #3759DB; background:#E9EFFF;}
QTabBar::tab {min-width:105px;max-width:232px; padding:0 10px 0 14px; height:38px; margin-right:6px; border-radius:7px; background:#F3F6FB;}
QTabBar::tab:selected {background:#E9EFFF;color:#304EC4;font-weight:650;}
QTabBar[paused="true"]::tab:selected {background:#F3F6FB;color:#607490;font-weight:400;}
QTabBar::tab:hover {background:#EDF2FF;}
QTreeWidget {background:#FFFFFF;alternate-background-color:#F6F8FC;border:0;outline:0;}
QTreeWidget::item{min-height:30px;padding:0 3px;}
QTreeWidget#folderPicker::item{min-height:36px;padding:0 6px;}
QTreeWidget#folderPicker::item:hover:!selected{background:#EDF2FF;}
QTreeWidget#connections::item {min-height:66px;padding:2px 0;border:none;}
QTreeWidget::item:selected{background:#DFE8FF;color:#173999;}
QHeaderView::section{background:#EFF3FA;color:#607490;text-align:left;border:0;padding:7px;}
QProgressBar{border:none;background:#E8EDF6;border-radius:3px;}
QProgressBar::chunk{background:#3853D9;border-radius:3px;}
QFrame#entry {background:#FFFFFF;border:1px solid #DFE5EF;border-radius:16px;}
QDialog#embedded {background:transparent;}
QPushButton#nav,QPushButton#selected {min-height:38px;}
QPushButton#researchTab {background:transparent;border:1px solid transparent;padding:0 2px;min-height:34px;color:#607490;}
QPushButton#researchTab:hover {background:#F3F6FB;color:#192842;}
QPushButton#researchTab:checked {background:#E9EFFF;color:#304EC4;font-weight:650;}
QPushButton#researchTab:focus {border-color:#5474E9;}
QLabel#researchMarker {color:#304EC4;}
QLabel#researchHint {color:#607490;font-size:12px;}
QLabel#researchSymbol {background:#E9EFFF;border-radius:13px;}
QListWidget#researchHistory,QTreeWidget#researchTable {background:transparent;border:0;outline:0;}
QListWidget#researchHistory::item {padding:8px;border-radius:7px;}
QListWidget#researchHistory::item:hover {background:#F3F6FC;}
QListWidget#researchHistory::item:selected {background:#E9EFFF;color:#304EC4;}
QTreeWidget#researchTable::item {min-height:34px;padding:0 7px;}
QTreeWidget#researchTable::item:hover {background:#EDF2FF;}
QTreeWidget#researchTable::item:selected {background:#DFE8FF;color:#173999;}
QTreeWidget#researchTable QHeaderView::section {background:#EFF3FA;font-size:12px;padding:8px 7px;color:#607490;}
QDateTimeEdit#researchTime {border:1px solid #CCD6E4;border-radius:7px;background:#FFFFFF;min-height:32px;padding:0 7px;}
QDateTimeEdit#researchTime:focus {border-color:#5474E9;}
QDateTimeEdit#researchTime::drop-down {border:none;width:22px;}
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


def theme(mode, prefs=None):
    visual.icon.cache_clear()
    app = QApplication.instance()
    visual.DARK = mode == "深夜"
    css = visual.CSS + EXTRA_CSS
    if prefs:
        from ui_fonts import family_css

        css = css.replace("font-family:", "font-family:" + family_css(prefs), 1)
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
    css += (
        visual.check_style("QCheckBox")
        + visual.check_style("QTreeWidget")
        + visual.badge_style()
    )
    palette = app.style().standardPalette()
    bg = "#101726" if visual.DARK else "#E7F4F1" if mode == "薄荷" else "#F4F6FA"
    for role, col in [
        (QPalette.Window, bg),
        (QPalette.Base, "#192438" if visual.DARK else "#fff"),
        (QPalette.Text, visual.tone(INK)),
        (QPalette.WindowText, visual.tone(INK)),
        (QPalette.ButtonText, visual.tone(INK)),
        (QPalette.Button, "#26354D" if visual.DARK else "#EFF3FA"),
        (QPalette.Highlight, BLUE),
    ]:
        palette.setColor(role, QColor(col))
    arrow = Path(__file__).with_name("arrow.svg").as_posix()
    css += f'QComboBox::down-arrow,QDateTimeEdit#researchTime::down-arrow {{image:url("{arrow}"); width:16px;height:16px;}}'
    if app.styleSheet() == css and app.palette().color(
        QPalette.Window
    ) == palette.color(QPalette.Window):
        return
    app.setPalette(palette)
    app.setStyleSheet(css)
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
        menu.addAction(tr(title)).setData(title)
    action = menu.exec(btn.mapToGlobal(btn.rect().bottomLeft()))
    if action:
        set_theme(w, action.data())
    menu.deleteLater()


def set_theme(w, mode):
    w.theme = mode
    theme(mode, w.preferences)
    w.paper.apply_style()
    w.notice.refresh()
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


class ProfileCompleter(QCompleter):
    def splitPath(self, text):
        # QLineEdit asks for completions on every edit, including backspace.
        return [text.strip() if len(text.strip()) > 3 else "\uffff"]


class EntryForm(ServerEditor):
    def resizeEvent(self, event):
        super().resizeEvent(event)
        if not hasattr(self, "form"):
            return
        tight = self.width() < 465 or self.height() < 625
        self.compact(tight)

    def compact(self, tight):
        if getattr(self, "dense", None) == tight:
            return
        self.dense = tight
        pad = 12 if tight else 21
        self.box.setContentsMargins(pad, pad, pad, pad)
        self.box.setSpacing(6 if tight else 10)
        self.form.setVerticalSpacing(5 if tight else 8)
        self.form.setHorizontalSpacing(10 if tight else 18)
        self.box.itemAt(1).widget().setVisible(not tight)

    def __init__(self, w):
        super().__init__(w, [])
        self.w = w
        self.setWindowFlags(Qt.Widget)
        self.setObjectName("embedded")
        self.box.itemAt(0).widget().setText(tr("连接服务器"))
        self.box.itemAt(1).widget().setText(
            tr("输入 SSH 信息。已连接的服务器会直接打开。")
        )
        self.auto.hide()
        self.box.setSpacing(10)
        self.form.setVerticalSpacing(8)
        self.box.insertStretch(self.box.count() - 2, 1)
        action = self.box.itemAt(self.box.count() - 1).layout()
        action.itemAt(1).widget().setText(tr("清空"))
        action.itemAt(2).widget().setText(tr("连接服务器"))
        self.setMinimumWidth(316)
        self.model = QStringListModel(self)
        self.suggestions = {}
        self.paths = QStringListModel(self)
        for field in (self.host, self.name, self.user, self.key, self.ssh.lineEdit()):
            completer = ProfileCompleter(
                self.paths if field is self.key else self.model, field
            )
            completer.setMaxVisibleItems(7)
            completer.setCaseSensitivity(Qt.CaseInsensitive)
            completer.setFilterMode(Qt.MatchContains)
            completer.setCompletionMode(QCompleter.PopupCompletion)
            if field is self.ssh.lineEdit():
                # A spin box accepts only numeric text. Keep the display label
                # out of its editor and apply the selected profile ourselves.
                self.port_matches = completer
                completer.setWidget(field)
                field.textEdited.connect(self.suggest_port)
            else:
                field.setCompleter(completer)
            # QLineEdit inserts the display string during activation. Apply the
            # individual values after that insertion, including after refocus.
            completer.activated[str].connect(self.fill_profile, Qt.QueuedConnection)

    def suggest_port(self, text):
        self.port_matches.setCompletionPrefix(text)
        self.port_matches.complete()

    def suggest(self):
        self.suggestions = {
            f"{n.server.name}    ·    {n.server.user}@{n.server.host}:{n.server.ssh}": n
            for n in self.w.nodes
            if n.archived
        }
        if list(self.suggestions) != self.model.stringList():
            self.model.setStringList(list(self.suggestions))
        self.key_suggestions = {
            f"{title}    ·    {n.server.key}": n
            for title, n in self.suggestions.items()
            if n.server.auth == "key" and n.server.key
        }
        if list(self.key_suggestions) != self.paths.stringList():
            self.paths.setStringList(list(self.key_suggestions))

    def fill_profile(self, title):
        n = self.suggestions.get(title) or self.key_suggestions.get(title)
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
        self.fill_secrets(n)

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
        self.clear_fields()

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
                    and not self.w.ask(tr("是否更新这台服务器的 SSH 存档？"))
                ):
                    return
                if not self.w.replace_server(same, s):
                    return
                node = same
            else:
                node = self.w.new_node(s)
                choice = QMessageBox.question(
                    self,
                    tr("保存 SSH 存档"),
                    (
                        tr(
                            "是否保存 {0} 的连接配置，并在登录成功后记住密码或私钥凭据？"
                        ).format(s.display)
                        if self.w.vault_enabled
                        else tr(
                            "是否保存 {0} 的连接配置？密码库已关闭，不保存密码和私钥。"
                        ).format(s.display)
                    )
                    + tr("\n选择「否」仅本次使用。"),
                    QMessageBox.Yes | QMessageBox.No | QMessageBox.Cancel,
                    QMessageBox.Yes,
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
            QMessageBox.warning(self, tr("检查连接信息"), str(exc))


def cpu_card(w, n, box):
    line(box)
    row = frame(box)
    badge(row, "CPU", 2)
    label(row, tr("{0} 个逻辑核心").format(n.cpu.cores), 14, INK, 600, 1)
    charts = frame(box, gap=24)
    parts = []
    for title, col in [(tr("CPU 利用率"), TEAL), (tr("系统内存"), VIOLET)]:
        side = frame(charts, vertical=True, stretch=1)
        top = frame(side)
        label(top, title, 13, GRAY, 600)
        top.addStretch()
        val = label(top, "", 18, col, 650)
        plot = Plot(col)
        plot.setFixedHeight(125)
        side.addWidget(plot)
        parts.append((val, plot))
    split_layout(w, "cpu", charts, [460, 460])
    w.series[n.cpu] = (n, parts)
    refresh_pair(w, n.cpu)


def refresh_pair(w, target):
    n, parts = w.series[target]
    for idx, (val, plot) in enumerate(parts, 1):
        data = target.samples
        latest = data[-1][idx]
        val.setText(
            "—"
            if latest is None
            else (
                f"{latest:.1f}%"
                if idx == 1
                else f"{latest:.2f} / {target.total:.1f} GiB"
            )
        )
        plot.series(
            data,
            idx,
            max(5, n.server.interval * 2.6),
            w.seconds,
            100 if idx == 1 else target.total,
            "%" if idx == 1 else " GiB",
        )


class ProcessTable(QTreeWidget):
    """Update individual PID rows without replacing the form or losing the selection."""

    def __init__(self, box, w, node):
        super().__init__()
        self.node = node
        self.ops = getattr(w, "ops", None)
        self.items = {}
        self.processes = {}
        self.setAccessibleName(tr("GPU 进程"))
        row = frame(box, gap=8)
        label(row, tr("GPU 进程"), 16, INK, 650)
        self.total = label(row, "")
        self.total.setStyleSheet(
            "color:"
            + visual.tone(BLUE)
            + ";background:rgba(67,110,245,0.10);padding:3px 9px;border-radius:6px;font-weight:600;"
        )
        self.when = label(row, "", 12, GRAY, 500, 1)
        self.query = QLineEdit(getattr(node.history, "query", ""))
        self.query.setMaximumWidth(215)
        self.query.setMinimumWidth(80)
        self.query.setPlaceholderText(tr("搜索 PID 或进程名"))
        self.query.setAccessibleName(self.query.placeholderText())
        self.query.addAction(visual.icon("search", GRAY), QLineEdit.LeadingPosition)
        self.query.setClearButtonEnabled(True)
        row.addWidget(self.query)
        self.watch = visual.button(
            row, tr("监视进程"), lambda: self.follow(w), "", "add", color=BLUE
        )
        self.watch.setEnabled(False)
        self.query.textChanged.connect(self.filter_rows)
        self.itemSelectionChanged.connect(self.update_button)
        self.itemDoubleClicked.connect(lambda item, _: self.follow(w, item))
        self.setRootIsDecorated(False)
        self.setUniformRowHeights(True)
        self.setSelectionMode(QAbstractItemView.SingleSelection)
        self.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.setAlternatingRowColors(True)
        self.setHeaderLabels(
            [
                "PID",
                tr("进程名"),
                tr("GPU 编号"),
                tr("显存占用 (MiB)"),
                tr("内存 RSS (MiB)"),
                tr("启动方式"),
            ]
        )
        self.setTextElideMode(Qt.ElideMiddle)
        header = self.header()
        header.setStretchLastSection(False)
        header.setMinimumSectionSize(76)
        for col in (0, 2, 3, 4, 5):
            header.setSectionResizeMode(col, QHeaderView.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.Stretch)
        self.setStyleSheet(
            "QTreeWidget{border:none;alternate-background-color:rgba(125,148,196,0.055);background:transparent;}"
            "QTreeWidget::item{height:36px;padding:0 8px;border:none;}"
            "QTreeWidget::item:selected {background:rgba(72,113,241,0.13);color:"
            + visual.tone(BLUE)
            + ";}"
            "QHeaderView::section{border:0;padding:8px;font-weight:500;}"
        )
        self.headerItem().setTextAlignment(2, Qt.AlignCenter)
        for col in (3, 4):
            self.headerItem().setTextAlignment(col, Qt.AlignRight | Qt.AlignVCenter)
        box.addWidget(self)
        self.empty = label(box, "", 13, GRAY, wrap=True)
        self.empty.setAlignment(Qt.AlignCenter)
        self.empty.setMinimumHeight(42)

    def follow(self, w, item=None):
        if item is None:
            item = next(iter(self.selectedItems()), None)
        if (
            item is not None
            and not item.isHidden()
            and int(item.text(0)) in self.processes
        ):
            add_rule(w, self.node, "pid", item.text(0))

    def update_button(self):
        self.watch.setEnabled(any(not row.isHidden() for row in self.selectedItems()))

    def filter_rows(self):
        text = self.query.text().strip().casefold()
        self.node.history.query = self.query.text()
        count = 0
        for pid, proc in self.processes.items():
            visible = not text or text in str(pid) or text in proc.name.casefold()
            item = self.items[pid]
            if item.isHidden() == visible:
                item.setHidden(not visible)
            count += int(visible)
        self.total.setText(str(count) if not text else f"{count} / {len(self.items)}")
        self.update_button()
        self.setVisible(bool(count))
        self.empty.setVisible(not count)
        if count:
            row = max(36, self.sizeHintForRow(0))
            self.setFixedHeight(
                self.header().sizeHint().height() + min(count, 9) * row + 2
            )
        elif self.node.proc_error:
            self.empty.setText(self.node.proc_error)
        else:
            self.empty.setText(
                tr("没有匹配的进程")
                if self.items
                else (
                    tr("暂无 GPU 进程。")
                    if self.node.cpu.samples
                    else tr("正在采集进程…")
                )
            )

    def refresh(self, processes, stamp):
        self.when.setText(
            tr("最近采样  ") + time.strftime("%H:%M:%S", time.localtime(stamp))
            if stamp
            else ""
        )
        self.processes = processes
        self.setUpdatesEnabled(False)
        try:
            for pid in self.items.keys() - processes.keys():
                item = self.items.pop(pid)
                self.takeTopLevelItem(self.indexOfTopLevelItem(item))
            for pos, pid in enumerate(sorted(processes)):
                proc = processes[pid]
                item = self.items.get(pid)
                if item is None:
                    item = QTreeWidgetItem()
                    self.items[pid] = item
                    self.insertTopLevelItem(pos, item)
                    for col in (3, 4):
                        item.setTextAlignment(col, Qt.AlignRight | Qt.AlignVCenter)
                    item.setTextAlignment(2, Qt.AlignCenter)
                    item.setForeground(2, QColor(visual.tone(BLUE)))
                if self.ops:
                    from ops.views import origin

                    row = next(
                        (
                            v
                            for v in self.ops.state(self.node).last.values()
                            if v["pid"] == pid
                        ),
                        None,
                    )
                    item.setText(5, origin(row) if row else "—")
                    item.setForeground(5, QColor(visual.tone(TEAL if row else GRAY)))
                for col, text in enumerate(proc.cells()):
                    if col in (3, 4):
                        text = text.replace(" MiB", "").replace("/", " / ")
                    if col == 1 and text == "—":
                        text = tr("名称不可用")
                    if item.text(col) != text:
                        item.setText(col, text)
                        item.setData(
                            col,
                            Qt.AccessibleDescriptionRole,
                            proc.name if col == 1 else text,
                        )
            self.filter_rows()
        finally:
            self.setUpdatesEnabled(True)


def monitoring(w, n, card):
    if w.page == 0:
        if n.active:
            host_panel(w, n, card)
        elif n is w.filter:
            from host_charts import offline_network

            offline_network(card, n.state)
        if n.cpu.samples:
            cpu_card(w, n, card)
        elif n.proc_error:
            label(card, n.proc_error, 13, GRAY, wrap=True)
        return
    if n.active:
        table = ProcessTable(card, w, n)
        w.process_tables[n] = table
        table.refresh(n.processes, n.process_time)
    else:
        label(card, tr("连接后显示 GPU 进程及其内存曲线。"), 13, GRAY)
    if w.filter:
        card = frame(w.stack, "card", True, (20, 16, 20, 16), 12, 1)
    else:
        line(card)
    w.watch_fields[n] = WatchPanel(w, n, card)
