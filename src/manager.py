"""Server management with a shared selection across the tree and endpoint list."""

from i18n import tr

from PySide6.QtCore import (
    QEasingCurve,
    QPointF,
    QRectF,
    QSignalBlocker,
    Qt,
    QVariantAnimation,
)
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (
    QAbstractButton,
    QApplication,
    QCheckBox,
    QHeaderView,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QTreeWidget,
    QTreeWidgetItem,
    QWidget,
)

import visual
from dashboard import EntryForm, identity, switch_theme
from feedback import BusyRing
from preferences import settings, split_layout
from visual import BLUE, GRAY, INK, RED, TEAL, button, frame, icon, label, layout, line


def state_color(node):
    if node.active:
        return TEAL
    if node.retry_at or node.state in ("连接中", "断开中"):
        return BLUE
    return RED if node.error else GRAY


class Branch(QCheckBox):
    """A partial check always expands to all descendants on the next click."""

    def __init__(self, tree, title, nodes, depth):
        super().__init__(tree)
        self.nodes = tuple(nodes)
        self.title = title
        self.depth = depth
        self.setObjectName("branch")
        self.setCursor(Qt.PointingHandCursor)
        self.setAccessibleName(title)
        self.setAccessibleDescription(nodes[0].server.display if depth == 3 else title)
        self.clicked.connect(lambda checked: tree.manager.choose(self.nodes, checked))
        self.show()

    def nextCheckState(self):
        self.setCheckState(
            Qt.Unchecked if self.checkState() == Qt.Checked else Qt.Checked
        )

    def hitButton(self, pos):
        return self.rect().contains(pos)

    def mark(self, selected):
        count = sum(n in selected for n in self.nodes)
        self.setCheckState(
            Qt.Unchecked
            if not count
            else Qt.Checked
            if count == len(self.nodes)
            else Qt.PartiallyChecked
        )


class ServerMap(QWidget):
    """Four columns. Each parent spans the rows occupied by its child ports."""

    def __init__(self, manager):
        super().__init__()
        self.manager = manager
        self.branches = {}
        self.leaves = {}
        self.edges = []
        self.setMinimumWidth(736)

    def build(self, ordered):
        for branch in self.branches.values():
            branch.hide()
            branch.deleteLater()
        self.branches.clear()
        self.leaves.clear()
        self.edges.clear()
        groups = {}
        for row, n in enumerate(ordered):
            (host, port), user = identity(n.server)
            key = (host, user, port)
            for i in range(4):
                groups.setdefault(key[:i], []).append((row, n))
        for key, rows in groups.items():
            title = str(key[-1]) if key else tr("服务器")
            item = Branch(self, title, [n for _, n in rows], len(key))
            item.center = (rows[0][0] + rows[-1][0]) / 2
            self.branches[key] = item
            if key:
                self.edges.append((self.branches[key[:-1]], item))
            if len(key) == 3:
                self.leaves[rows[0][1]] = item
        self.setMinimumHeight(35 + len(ordered) * 52)
        self.arrange()

    def arrange(self):
        gap = max(33, min(86, self.width() // 12))
        unit = (self.width() - 3 * gap - 24) / 4
        base = (self.height() - 52 * len(self.leaves) + 28) / 2
        for branch in self.branches.values():
            col = branch.depth
            width = round(unit * [0.81, 1.22, 0.97, 1][col])
            x = round(12 + sum([0.81, 1.22, 0.97][:col]) * unit + gap * col)
            branch.setGeometry(x, round(base + branch.center * 52 + 7), width, 40)
            self.caption(branch)
        self.update()

    def caption(self, branch):
        text = branch.title
        if branch.depth == 3:
            n = branch.nodes[0]
            text += "    " + tr(n.state)
            branch.setIcon(icon("dot", state_color(n), 14))
            branch.setAccessibleDescription(n.server.display + "  ·  " + tr(n.state))
        elif branch.depth == 0:
            branch.setIcon(icon("server", BLUE, 17))
        width = branch.width() - (64 if branch.depth in (0, 3) else 40)
        branch.setText(
            branch.fontMetrics()
            .elidedText(text, Qt.ElideRight, width)
            .replace("&", "&&")
        )

    def resizeEvent(self, event):
        self.arrange()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        for a, b in self.edges:
            start = QPointF(a.x() + a.width(), a.y() + a.height() / 2)
            end = QPointF(b.x(), b.y() + b.height() / 2)
            mid = (start.x() + end.x()) / 2
            path = QPainterPath(start)
            path.cubicTo(mid, start.y(), mid, end.y(), end.x(), end.y())
            color = (
                visual.tone(BLUE)
                if b.isChecked()
                else ("#485A77" if visual.DARK else "#C7D3E9")
            )
            p.setPen(QPen(QColor(color), 1.65))
            p.drawPath(path)
        p.setPen(QColor(visual.tone(GRAY)))
        for depth, caption in enumerate(
            [tr("根节点"), tr("IP / 主机名"), tr("用户"), tr("Port · 状态")]
        ):
            branch = next((b for b in self.branches.values() if b.depth == depth), None)
            if branch:
                p.drawText(branch.x(), 0, branch.width(), 26, Qt.AlignCenter, caption)
        p.end()


def menu_button(w, box, node):
    btn = button(
        box, "", lambda: w.server_menu(node, btn), "icon", "more", tr("管理服务器")
    )


class ConnectionSwitch(QAbstractButton):
    """SSH events own the checked state. Clicking only requests a transition."""

    def __init__(self, w, node):
        super().__init__()
        self.w = w
        self.node = node
        self.setCheckable(True)
        self.setCursor(Qt.PointingHandCursor)
        self.setFixedSize(110, 40)
        self.setFocusPolicy(Qt.StrongFocus)
        self.clicked.connect(self.request)
        self.position = float(node.active)
        self.slide = QVariantAnimation(self)
        self.slide.setDuration(165)
        self.slide.setEasingCurve(QEasingCurve.OutCubic)
        self.slide.valueChanged.connect(self.move_knob)
        self.pending_ring = BusyRing(14, "#ffffff", self)
        self.pending_ring.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.pending_ring.hide()

    def move_knob(self, value):
        self.position = value
        self.update()

    def nextCheckState(self):
        # Never optimistically report a successful login.
        pass

    def request(self):
        n = self.node
        if n not in self.w.nodes or n.state == "断开中":
            return
        if n.conn or n.retry_at:
            self.w.toggle(n)
        else:
            f = self.w.form
            if (
                n.server.auth == f.auth.currentData()
                and (
                    (n.server.auth == "password" and f.password.text())
                    or (n.server.auth == "inline" and f.inline_key.text())
                    or (
                        n.server.auth == "key"
                        and f.key.text().strip() == n.server.key
                        and f.phrase.text()
                    )
                )
                and f.host.text().strip() == n.server.host
                and f.user.text().strip() == n.server.user
                and f.ssh.value() == n.server.ssh
            ):
                try:
                    secret = f.form_secret()
                except InterruptedError:
                    return
                except ValueError as exc:
                    QMessageBox.warning(self.w, tr("检查连接信息"), str(exc))
                    return
                f.clear_secrets()
                self.w.connect_node(n, secret=secret)
            else:
                self.w.connect_node(n)
        self.sync()

    def sync(self):
        n = self.node
        self.setChecked(n.active)
        self.setEnabled(n.state != "断开中")
        state = n.state if n.conn or n.retry_at else "未连接"
        action = (
            tr("停止重连")
            if n.retry_at
            else tr("断开")
            if n.active
            else tr("取消")
            if n.conn
            else tr("连接")
        )
        self.setText(tr(state))
        self.setFixedWidth(
            max(88, self.fontMetrics().horizontalAdvance(self.text()) + 64)
        )
        pending = bool(n.conn or n.retry_at) and not n.active
        goal = 1.0 if n.active else 0.0
        if goal != self.slide.endValue():
            self.slide.stop()
            self.slide.setStartValue(self.position)
            self.slide.setEndValue(goal)
            if self.isVisible():
                self.slide.start()
            else:
                self.position = goal
        self.pending_ring.move(self.width() - 25, 13)
        self.pending_ring.setVisible(pending)
        self.setAccessibleName(action + " " + n.server.display)
        self.setAccessibleDescription(
            tr("{0} · 点击{1}").format(n.server.display, action)
            + ("\n" + n.error if n.error else "")
        )
        self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        x = self.width() - 48
        y = (self.height() - 22) / 2
        pending = self.node.conn or self.node.retry_at
        on = self.isChecked()
        color = (
            TEAL
            if on
            else BLUE
            if pending
            else ("#596C88" if visual.DARK else "#BCC8DB")
        )
        p.setBrush(
            QColor(color).lighter(
                90 if self.isDown() else 108 if self.underMouse() else 100
            )
        )
        p.drawRoundedRect(QRectF(x, y, 40, 22), 11, 11)
        p.setBrush(QColor("white"))
        p.drawEllipse(QRectF(x + 3 + 18 * self.position, y + 3, 16, 16))
        if self.hasFocus():
            p.setBrush(Qt.NoBrush)
            p.setPen(QPen(QColor(visual.tone(BLUE)), 1))
            p.drawRoundedRect(QRectF(x - 3, y - 3, 46, 28), 14, 14)
        p.setPen(QColor(visual.tone(TEAL if on else BLUE if pending else GRAY)))
        p.drawText(
            0, 0, x - 9, self.height(), Qt.AlignVCenter | Qt.AlignRight, self.text()
        )
        p.end()


class EndpointText(QPushButton):
    def __init__(self, text, endpoint):
        super().__init__()
        self.full = text
        self.endpoint = endpoint
        self.setObjectName("link")
        self.setAccessibleName(text)
        self.setCursor(Qt.PointingHandCursor)
        self.setText(text.replace("&", "&&"))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        size = max(20, event.size().width() - 9)
        fm = self.fontMetrics()
        s = self.full if fm.horizontalAdvance(self.full) <= size else self.endpoint
        self.setText(fm.elidedText(s, Qt.ElideMiddle, size).replace("&", "&&"))


class ConnectionGuide(QScrollArea):
    """Keep the first connection actionable even without a saved endpoint."""

    def __init__(self, w, *, manager=False):
        super().__init__()
        self.setWidgetResizable(True)
        content = QWidget()
        self.setWidget(content)
        content.setAutoFillBackground(False)
        outside = layout(content, pad=0)
        outside.addStretch()
        box = frame(outside, vertical=True, pad=(2, 10, 2, 10), gap=12, stretch=1)
        box.parentWidget().setMaximumWidth(590)
        outside.addStretch()
        box.addStretch()
        mark = label(box, "")
        mark.setPixmap(icon("server", BLUE, 38).pixmap(38, 38))
        mark.setAlignment(Qt.AlignCenter)
        heading = label(box, tr("连接第一台服务器"), 18, INK, 650, wrap=True)
        heading.setAlignment(Qt.AlignCenter)
        desc = label(
            box, tr("保存的连接会显示在这里，方便下次直接访问。"), 13, GRAY, wrap=True
        )
        desc.setAlignment(Qt.AlignCenter)
        box.addSpacing(4)
        for glyph, title, message in (
            ("network", "SSH 连接", "填写主机地址、用户名和 SSH 端口。"),
            ("key", "身份验证", "使用密码或私钥登录。可在密码库设置中管理凭据。"),
            ("layers", "服务器工作区", "连接后可监控资源、打开终端和传输文件。"),
        ):
            row = frame(box, "settingGroup", pad=(12, 9, 12, 9), gap=12)
            image = label(row, "")
            image.setPixmap(icon(glyph, BLUE, 19).pixmap(19, 19))
            info = frame(row, vertical=True, gap=3, stretch=1)
            label(info, tr(title), 13, INK, 600, wrap=True)
            label(info, tr(message), 12, GRAY, wrap=True)
        links = frame(box, gap=6)
        links.addStretch()
        self.begin = button(
            links,
            tr("填写连接信息"),
            lambda: w.home(True),
            "primary" if manager else "link",
            "right",
        )
        button(links, tr("密码库"), lambda: settings(w, "密码库"), "link", "key")
        links.addStretch()
        box.addStretch()


class Login(QWidget):
    """One clickable row per endpoint. Grouping lives only in the manager."""

    def __init__(self, w):
        super().__init__()
        self.w = w
        self.signature = None
        self.switches = {}
        outer = layout(self, True, (26, 16, 26, 18), 12)
        row = frame(outer, gap=0, stretch=1)
        side = frame(row, "entry", True, 18, 12)
        label(side, tr("我的服务器"), 19, INK, 700)
        self.hint = label(
            side,
            tr("点击地址填入配置或进入工作区，在服务器管理中编辑连接。"),
            13,
            GRAY,
            wrap=True,
        )
        self.empty = ConnectionGuide(w)
        side.addWidget(self.empty, 1)
        self.listing = QTreeWidget()
        self.listing.setHeaderHidden(True)
        self.listing.setRootIsDecorated(False)
        self.listing.setUniformRowHeights(True)
        self.listing.setColumnCount(1)
        self.listing.setObjectName("connections")
        header = self.listing.header()
        header.setStretchLastSection(False)
        header.setSectionResizeMode(0, QHeaderView.Stretch)
        self.listing.itemClicked.connect(self.open_row)
        self.listing.itemActivated.connect(self.keyboard_open)
        side.addWidget(self.listing, 1)
        bottom = frame(side)
        button(bottom, tr("设置"), lambda: settings(w), "link", "settings")
        w.notice.attach(bottom)
        style = button(
            bottom, tr("主题"), lambda: switch_theme(w, style), "link", "theme"
        )
        bottom.addStretch()
        button(bottom, tr("全部监视"), lambda: w.activate("fleet"), "", "all")
        panel = frame(row, "entry", True, gap=0)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        w.form = EntryForm(w)
        scroll.setWidget(w.form)
        w.form.setAutoFillBackground(False)
        self.form_area = scroll
        panel.addWidget(scroll, 1)
        w.entry_split = split_layout(w, "login", row, [565, 635])

    def resizeEvent(self, event):
        super().resizeEvent(event)
        tight = self.width() < 1060 or self.height() < 650
        pad = 12 if tight else 26
        self.layout().setContentsMargins(
            pad, 10 if tight else 16, pad, 10 if tight else 18
        )
        if hasattr(self.w, "form") and tight:
            self.w.form.compact(True)

    def keyboard_open(self, item, col):
        if self.listing.hasFocus() and not QApplication.mouseButtons():
            self.open_row(item, col)

    def open_row(self, item, col):
        if col != 0:
            return
        n = item.data(0, Qt.UserRole)
        if n.conn or n.retry_at or n.server.auth == "agent":
            self.w.enter(n)
        else:
            f = self.w.form
            f.load_server(n)
            {"key": f.key, "inline": f.inline_key}.get(
                n.server.auth, f.password
            ).setFocus()

    def sync(self):
        w = self.w
        w.form.suggest()
        self.empty.setVisible(not w.nodes)
        self.hint.setVisible(bool(w.nodes))
        self.listing.setVisible(bool(w.nodes))
        sig = tuple((n, identity(n.server), n.server.name, n.archived) for n in w.nodes)
        if sig != self.signature:
            self.signature = sig
            y = self.listing.verticalScrollBar().value()
            self.listing.clear()
            self.items = {}
            self.switches = {}
            self.colors = {}
            for n in w.nodes:
                s = n.server
                text = f"IP：{s.host}   User：{s.user}   Port：{s.ssh}"
                item = QTreeWidgetItem(self.listing, [text, ""])
                item.setData(0, Qt.UserRole, n)
                item.setData(0, Qt.AccessibleDescriptionRole, text + " · " + s.name)
                row = QWidget()
                row.setObjectName("endpointRow")
                strip = layout(row, pad=(6, 4, 2, 5), gap=4)
                box = frame(strip, vertical=True, gap=0, stretch=1)
                key = label(box, s.name, 14, INK, 650, 1)
                visual.FittedName(key, s.name)
                key.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
                details = EndpointText(text, f"{s.user}@{s.host}:{s.ssh}")
                details.clicked.connect(
                    lambda checked=False, item=item: self.open_row(item, 0)
                )
                box.addWidget(details)
                details.setStyleSheet("text-align:left;padding:0 2px;min-height:25px;")
                details.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
                self.switches[n] = ConnectionSwitch(w, n)
                strip.addWidget(self.switches[n])
                self.listing.setItemWidget(item, 0, row)
                self.items[n] = item
            self.listing.verticalScrollBar().setValue(y)
        self.sync_states()

    def sync_states(self):
        for n, switch in self.switches.items():
            state = (
                visual.DARK,
                n.state,
                n.server.name,
                n.error,
                bool(n.conn),
                bool(n.retry_at),
            )
            if self.colors.get(n) == state:
                continue
            self.colors[n] = state
            switch.sync()
            row = self.items[n]
            bg = (
                ("#173D40" if visual.DARK else "#E4F7F1")
                if n.active
                else ("#192438" if visual.DARK else "#FFFFFF")
            )
            self.listing.itemWidget(row, 0).setStyleSheet(
                "QWidget#endpointRow{border-radius:8px;background:" + bg + ";}"
            )


class SessionAction(QPushButton):
    """A toggle whose value is controlled by SSH state, including failed attempts."""

    def __init__(self, window, node):
        super().__init__(tr("连接"))
        self.setObjectName("sessionToggle")
        self.setCheckable(True)
        self.setAutoDefault(False)
        self.setCursor(Qt.PointingHandCursor)
        self.clicked.connect(lambda: window.toggle(node))

    def nextCheckState(self):
        # A click requests a change. Only the SSH state can confirm it.
        pass

    def sync(self, node):
        connected = node.active or bool(node.retry_at) or node.state == "断开中"
        self.setChecked(connected)
        self.setText(tr("断开") if connected else tr("连接"))
        self.setEnabled(node.state not in ("连接中", "断开中"))
        self.setAccessibleDescription(
            tr("停止重连")
            if node.retry_at
            else tr("断开 SSH 连接")
            if connected
            else node.error or tr("连接服务器")
        )


class Manager(QWidget):
    def __init__(self, w):
        super().__init__()
        self.w = w
        self.picked = set()
        self.order = []
        self.signature = None
        self.status_signature = None
        self.rows = {}
        outer = layout(self, True, (22, 14, 22, 8), 10)
        top = frame(outer, gap=10)
        label(top, tr("服务器管理"), 22, INK, 700)
        self.count = label(top, "", 13, GRAY, 500, 1)
        button(top, tr("全部监视"), lambda: w.activate("fleet"), "", "all")
        self.add = button(top, tr("新建连接"), w.new_connection, "", "add")
        self.connect = button(
            top, tr("连接所选"), self.open_selected, "primary", "power"
        )
        body = frame(outer, gap=0, stretch=1)
        placeholder = frame(body, "card", True, (18, 12, 18, 10), 6, 1)
        self.empty = ConnectionGuide(w, manager=True)
        self.begin = self.empty.begin
        placeholder.addWidget(self.empty, 1)
        panes = frame(body, vertical=True, gap=0, stretch=1)
        self.panes = panes.parentWidget()
        self.placeholder = placeholder.parentWidget()
        tree = frame(panes, "card", True, (18, 12, 18, 10), 6)
        tree.parentWidget().setMinimumHeight(138)
        title = frame(tree, gap=12)
        label(title, tr("服务器树"), 16, INK, 650)
        self.hint = label(title, tr("勾选分组可选中其下全部端口"), 12, GRAY, 400, 1)
        self.clear_btn = button(
            title, tr("清空选择"), lambda: self.choose(self.order, False), "link"
        )
        line(tree)
        self.area = QScrollArea()
        self.area.setWidgetResizable(True)
        self.map = ServerMap(self)
        self.area.setWidget(self.map)
        self.map.setAutoFillBackground(False)
        tree.addWidget(self.area, 1)
        bottom = frame(panes, "card", True, (18, 12, 18, 8), 7)
        bottom.parentWidget().setMinimumHeight(122)
        row = frame(bottom)
        label(row, tr("连接明细"), 16, INK, 650)
        self.selection = label(row, "", 13, BLUE, 550, 1)
        label(row, tr("双击 IP 进入工作区，右键管理服务器"), 12, GRAY)
        self.table = QTreeWidget()
        self.table.setRootIsDecorated(False)
        self.table.setUniformRowHeights(True)
        self.table.setHeaderLabels(
            [
                tr("IP / 主机名"),
                tr("用户"),
                "Port",
                tr("在线状态"),
                tr("服务器名称"),
                tr("操作"),
            ]
        )
        self.table.setAlternatingRowColors(True)
        head = self.table.header()
        head.setStretchLastSection(False)
        for col, width in enumerate([0, 0, 84, 118, 0, 100]):
            head.setSectionResizeMode(
                col, QHeaderView.Interactive if width else QHeaderView.Stretch
            )
            if width:
                self.table.setColumnWidth(col, width)
        head.setMinimumSectionSize(75)
        self.table.setContextMenuPolicy(Qt.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self.manage_at)
        self.table.itemChanged.connect(self.change_row)
        self.table.itemClicked.connect(
            lambda item, col: (
                w.rename_server(item.data(0, Qt.UserRole)) if col == 4 else None
            )
        )
        self.table.itemActivated.connect(
            lambda item, col: w.enter(item.data(0, Qt.UserRole)) if col != 4 else None
        )
        bottom.addWidget(self.table, 1)
        w.manager_split = split_layout(w, "manager", panes, [385, 252], True)
        foot = frame(outer, gap=6)
        button(foot, tr("设置"), lambda: settings(w), "link", "settings")
        w.notice.attach(foot)
        style = button(
            foot, tr("主题"), lambda: switch_theme(w, style), "link", "theme"
        )
        foot.addStretch()

        self.sync()

    def open_selected(self):
        self.w.open_nodes([n for n in self.order if n in self.picked])

    def change_row(self, item, col):
        if col == 0:
            self.choose([item.data(0, Qt.UserRole)], item.checkState(0) == Qt.Checked)

    def choose(self, nodes, checked):
        if checked:
            self.picked.update(nodes)
        else:
            self.picked.difference_update(nodes)
        self.picked.intersection_update(self.order)
        with QSignalBlocker(self.table):
            for n, (item, _) in self.rows.items():
                item.setCheckState(0, Qt.Checked if n in self.picked else Qt.Unchecked)
        for b in self.map.branches.values():
            b.mark(self.picked)
        self.map.update()
        size = len(self.picked)
        self.clear_btn.setEnabled(bool(size))
        self.connect.setEnabled(bool(size))
        self.connect.setText(
            tr("连接所选 ({0})").format(size) if size else tr("连接所选")
        )
        self.selection.setText(
            tr("已选 {0} / {1} 个端口").format(size, len(self.order))
        )

    def manage_at(self, pos):
        row = self.table.itemAt(pos)
        if row:
            self.w.server_menu(
                row.data(0, Qt.UserRole),
                self.table,
                self.table.viewport().mapToGlobal(pos),
            )

    def build_table(self):
        self.rows.clear()
        self.table.clear()
        for n in self.order:
            s = n.server
            item = QTreeWidgetItem(
                self.table,
                [
                    s.host,
                    s.user,
                    str(s.ssh),
                    "",
                    s.name + ("" if n.archived else tr("  · 临时")),
                ],
            )
            item.setData(0, Qt.UserRole, n)
            for col in (0, 1):
                item.setData(col, Qt.AccessibleDescriptionRole, s.display)
            item.setData(4, Qt.AccessibleDescriptionRole, s.name + tr(" · 点击重命名"))
            item.setIcon(4, icon("edit", GRAY, 14))
            tools = QWidget()
            box = layout(tools, pad=(3, 1, 3, 1), gap=6)
            action = SessionAction(self.w, n)
            box.addWidget(action)
            self.table.setItemWidget(item, 5, tools)
            self.rows[n] = (item, action)

    def sync(self):
        self.w.form.suggest()
        sig = tuple(
            (n, identity(n.server), n.server.name, n.archived) for n in self.w.nodes
        )
        if sig != self.signature:
            self.signature = sig
            self.status_signature = None
            self.order = sorted(
                self.w.nodes,
                key=lambda n: (identity(n.server)[0][0], n.server.user, n.server.ssh),
            )
            self.map.build(self.order)
            with QSignalBlocker(self.table):
                self.build_table()
            self.choose([], False)
            self.panes.setVisible(bool(self.order))
            self.placeholder.setVisible(not self.order)
            self.connect.setVisible(bool(self.order))
            self.add.setVisible(bool(self.order))
        status = (
            visual.DARK,
            tuple(
                (n.state, bool(n.error), bool(n.conn), bool(n.retry_at))
                for n in self.order
            ),
        )
        if self.status_signature == status:
            return
        self.status_signature = status
        self.count.setText(
            tr("{0} 在线   /   {1} 个端口").format(
                sum((n.active for n in self.order)), len(self.order)
            )
        )
        with QSignalBlocker(self.table):
            for n, (item, action) in self.rows.items():
                item.setText(3, tr(n.state))
                item.setIcon(3, icon("dot", state_color(n), 14))
                item.setForeground(3, QColor(visual.tone(state_color(n))))
                action.sync(n)
                self.map.caption(self.map.leaves[n])
        self.map.update()
