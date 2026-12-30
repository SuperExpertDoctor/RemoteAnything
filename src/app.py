"""RemoteAnything · GPU and TensorBoard monitoring."""

import os
import queue
import sys
import threading
import time
import uuid
from collections import deque
from pathlib import Path

from PySide6.QtCore import QLockFile, QSettings, Qt, QTimer
from PySide6.QtGui import QColor, QIcon, QPalette
from PySide6.QtWidgets import (
    QApplication,
    QBoxLayout,
    QComboBox,
    QInputDialog,
    QLineEdit,
    QMainWindow,
    QMenu,
    QMessageBox,
    QScrollArea,
    QSizePolicy,
    QStackedWidget,
    QWidget,
)

from board_view import guide, show_guide
from connection import Outage, RetryPolicy
from curves import number
from dashboard import (
    PAGES,
    endpoint,
    identity,
    monitoring,
    refresh_pair,
    switch_theme,
    theme,
)
from desktop import Tray, connection_icon, data_root
from dialogs import BoardEditor, PasteKeyDialog, ServerEditor
from fleet import Connection, load_profiles, save_profiles
from i18n import init_fonts, language, select_language, tr
from inspector import refresh_host, refresh_watch, show_radar
from instance import Instance
from log_dialog import LogDialog
from manager import Login, Manager
from monitor import CPU, group_processes
from native_icon import identify_app, overlay, set_native_icon, taskbar_created
from notifications import Event, Inbox, SSHStatus, alert, notify
from preferences import choose_close, settings, setup_menus, split_layout
from records import record_list
from session import background
from session_log import History, Journals, load_limit, server_log_key
from tabs import SessionTabs
from tasks.process_history import ProcessHistory
from tasks.task_panel import port_dialog, task_panel
from telemetry import Host, Radar
from vault import Stored, Vault, VaultError, binding
from visual import (
    BLUE,
    CSS,
    GRAY,
    INK,
    RED,
    TEAL,
    VIOLET,
    Plot,
    badge,
    button,
    clear,
    frame,
    icon,
    label,
    layout,
    line,
    tone,
)

DEFAULT_HOME = HOME = data_root()
DATA = HOME / "archive" / "profiles"
LEGACY = Path(os.environ.get("LOCALAPPDATA", Path.home() / ".config")) / "TensorDesk"


class Device:
    def __init__(self):
        self.samples = deque(maxlen=3900)
        self.row = None

    def add(self, t, row):
        self.row = row
        util, used = number(row[2]), number(row[3])
        self.samples.append(
            (
                t,
                util if util is not None and 0 <= util <= 100 else None,
                used / 1024 if used is not None and used >= 0 else None,
            )
        )
        while self.samples and self.samples[0][0] < t - 3610:
            self.samples.popleft()


class Job:
    def __init__(self, board):
        self.board = board
        self.instructions = ""
        self.restart = None
        self.changing = None
        self.candidates = None
        self.recovery = None
        self.since = 0
        self.worker = None
        self.state = "已停止"
        self.error = ""


class Node:
    def __init__(self, server):
        self.server = server
        self.task_page = 4
        self.launches = []
        self.port_values = ["", ""]
        self.history = ProcessHistory()
        self.archived = True
        from fleet import merge_boards

        server.boards = merge_boards(server.boards)
        self.jobs = [Job(b) for b in server.boards]
        self.conn = None
        self.state = "未连接"
        self.devices = {}
        self.cpu = CPU()
        self.processes = {}
        self.proc_error = ""
        self.tools = {}
        self.waiting = []
        self.issue = ""
        self.error = ""
        self.last = 0
        self.generation = 0
        self.host = Host()
        self.process_time = None
        self.retry_at = 0
        self.outage = Outage()
        self.failures = 0
        self.secret = None
        self.skip_vault = False
        self.used_stored = False
        self.recover = False
        self.resume = set()

    @property
    def active(self):
        return self.state == "在线"


class Window(QMainWindow):
    def __init__(self, data=DATA, legacy=LEGACY):
        super().__init__()
        self.data_home = HOME if data == DATA else data
        self.pointer_home = DEFAULT_HOME if data == DATA else data
        self.lab = None
        self.archive_task = None
        self.preferences = QSettings(str(data / "preferences.ini"), QSettings.IniFormat)
        if self.preferences.value("close") == "minimize":
            self.preferences.setValue("close", "ask")
        select_language(self.preferences.value("language", "zh"))
        self.tray = None
        self.setWindowTitle(tr("RemoteAnything  ·  SSH 工作区"))
        self.normal_icon = QIcon(str(Path(__file__).with_name("app.ico")))
        self.corner = self.preferences.value("ui/corner", "br")
        if self.corner not in ("tl", "tr", "bl", "br"):
            self.corner = "br"
        self.online_icon = connection_icon(self.normal_icon, self.corner)
        self.has_online = False
        self.policy = RetryPolicy.load(self.preferences)
        from integration import Editors

        self.editors = Editors(self)
        from gitgraph.watch import Watches
        from preview import Previews

        self.watches = Watches(self)
        self.previews = Previews(
            self,
            self.data_home / "cache" / "preview-v1"
            if data == DATA
            else data / "preview",
        )
        self.setWindowIcon(self.normal_icon)
        screen = QApplication.primaryScreen().availableGeometry()
        self.resize(min(1260, screen.width() - 30), min(845, screen.height() - 58))
        self.setMinimumSize(860, 580)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.setWindowFlag(Qt.FramelessWindowHint, True)
        self.new_node = Node
        self.record_dir = (
            HOME / "archive" / "records" if data == DATA else data / "records"
        )
        folder = HOME / "logs" if data == DATA else data / "logs"
        from ops.engine import Engine

        self.ops = Engine(self, HOME if data == DATA else data)
        folder = Path(self.preferences.value("ops/logdir", str(folder)))
        self.theme_file = data / "theme.txt"
        try:
            mode = self.theme_file.read_text(encoding="utf8").strip()
        except OSError:
            mode = "云白"
        self.theme = mode
        theme(mode, self.preferences)
        self.file = data / "servers.json"
        self.vault = Vault(data / "credentials")
        self.hosts = data / "known_hosts"
        self.q = queue.Queue(maxsize=128)
        self.radar = Radar(data / "radar.json")
        self.radar_view = None
        self.notice = Inbox(self)
        from edit_menu import EditMenu
        from training.studio import Studio

        self.training = Studio(self)
        self.tb_owner = self.preferences.value("boards/owner", "") or uuid.uuid4().hex
        self.preferences.setValue("boards/owner", self.tb_owner)
        self.edits = EditMenu(self)
        QApplication.instance().focusChanged.connect(self.edits.watch)
        self.log_settings = data / "log_limits.json"
        self.log_lock = QLockFile(str(folder / "session.lock"))
        self.log_error = ""
        limit = load_limit(self.log_settings)
        try:
            data.mkdir(exist_ok=True, parents=True)
            folder.mkdir(exist_ok=True, parents=True)
            if not self.log_lock.tryLock(0):
                raise OSError(tr("日志文件被占用或目录不可写"))
            self.logs = History(limit, folder / "session.log")
        except OSError as exc:
            self.log_error = str(exc)
            self.logs = History(limit)
        self.journals = Journals(folder, self.log_settings, self.logs)
        self.logbox = None
        self.log_views = set()
        self.closing = False
        self.cutoff = 0
        self.page = 0
        self.filter = None
        self.seconds = 60
        self.views = {}
        self.scrolls = {}
        self.nodes = []
        self.host_fields = {}
        self.watch_fields = {}
        self.process_tables = {}
        self.dirty = False
        try:
            servers = load_profiles(self.file, legacy / "settings.json")
            self.nodes = [Node(s) for s in servers]
            if servers and not self.file.exists():
                save_profiles(self.file, servers)
            if not self.hosts.exists() and (legacy / "known_hosts").is_file():
                data.mkdir(exist_ok=True, parents=True)
                self.hosts.write_bytes((legacy / "known_hosts").read_bytes())
        except Exception as exc:
            self.log(tr("系统"), str(exc))
            QMessageBox.warning(
                self, tr("配置读取失败"), tr("{0}\n请检查 {1}。").format(exc, self.file)
            )
        self.exit_requested = False
        self.shell()
        setup_menus(self)
        self.render(False)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.events)
        self.timer.start(60)
        self.clock = QTimer(self)
        self.clock.timeout.connect(self.tick)
        self.clock.timeout.connect(lambda: self.flush_logs(defer=True))
        self.clock.start(1000)

    def shell(self):
        root = QWidget()
        self.root = root
        self.screens = QStackedWidget()
        from appearance import Wallpaper

        central = self.paper = Wallpaper(self)
        self.setCentralWidget(central)
        outer = layout(central, True, gap=0)
        self.tabs = SessionTabs(self, outer)
        outer.addWidget(self.screens, 1)
        self.screens.addWidget(root)
        row = layout(root, gap=0)
        left = frame(row, "sidebar", True, (12, 16, 12, 12), 4)
        self.sidebar = left.parentWidget()
        self.sidebar.setMinimumWidth(223)
        self.sidebar_toggle = button(left, "", self.toggle_sidebar, "nav", "collapse")
        line(left)
        middle = frame(left, vertical=True, gap=0, stretch=1)
        self.nav_scroll, self.nav = self.scroll_area(middle, 5)
        self.nav_scroll.setMinimumHeight(90)
        self.nav_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        left.addSpacing(6)
        line(left)
        tools = frame(left, gap=4)
        self.sidebar_tools = tools
        self.settings_button = button(
            tools, tr("设置"), lambda: settings(self), "link", "settings"
        )
        bell = self.notice.attach(tools)
        tools.setAlignment(bell, Qt.AlignHCenter)
        tools.addStretch()
        self.theme_button = button(
            tools,
            tr("主题"),
            lambda: switch_theme(self, self.theme_button),
            "link",
            "theme",
        )
        main = frame(row, vertical=True, gap=0, stretch=1)
        self.top = frame(main, "bar", pad=(26, 15, 24, 15), gap=10)
        self.top.parentWidget().setFixedHeight(80)
        content = frame(main, vertical=True, pad=(25, 16, 16, 8), gap=10, stretch=1)
        self.overview = frame(content, pad=(0, 0, 10, 0))
        self.workspaces = QStackedWidget()
        self.workspaces.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Ignored)
        content.addWidget(self.workspaces, 1)
        self.workspaces.hide()
        self.scroll, self.stack = self.scroll_area(content, 15)
        self.footer = frame(main, pad=(26, 3, 26, 12))
        self.hint = label(self.footer, "", 12, GRAY, stretch=1)
        self.timestamp = label(self.footer, "", 12, GRAY)
        self.workspace_split = split_layout(self, "workspace", row, [236, 980])
        self.content_area = content
        self.auto_fold = False
        self.window_dense = False
        self.sidebar_compact = self.preferences.value("split/compact", False, type=bool)
        self.update_sidebar()
        self.gateway = Login(self)
        self.manager = Manager(self)
        self.screens.addWidget(self.manager)
        self.screens.addWidget(self.gateway)
        self.home(True)

    def toggle_sidebar(self):
        self.sidebar_compact = not (self.sidebar_compact or self.auto_fold)
        self.auto_fold = False
        self._user_expanded = self.width() < 1060 and not self.sidebar_compact
        self.preferences.setValue("split/compact", self.sidebar_compact)
        self.update_sidebar()
        if self.page == 1:
            self.render()

    def update_sidebar(self):
        compact = self.sidebar_compact or self.auto_fold
        side, split = self.sidebar, self.workspace_split
        margin = 8 if compact else 12
        side.layout().setContentsMargins(margin, 10, margin, 12)
        self.nav.setContentsMargins(0, 0, 0 if compact else 8, 4)
        self.sidebar_tools.setDirection(
            QBoxLayout.TopToBottom if compact else QBoxLayout.LeftToRight
        )
        self.sidebar_labels()
        if compact:
            side.setFixedWidth(66)
            split.setSizes([66, max(1, split.width() - 74)])
        else:
            side.setMaximumWidth(16777215)
            side.setMinimumWidth(223)
            stored = self.preferences.value("split/workspace")
            if stored:
                split.restoreState(stored)
            else:
                split.setSizes([236, max(1, split.width() - 244)])
        split.handle(1).setEnabled(not compact)

    def sidebar_labels(self):
        compact = self.sidebar_compact or self.auto_fold
        name = tr("展开侧边栏") if compact else tr("收起侧边栏")
        toggle = self.sidebar_toggle
        toggle.setAccessibleName(name)
        toggle.setIcon(icon("expand" if compact else "collapse", GRAY))
        toggle.setText("" if compact else "   " + name)
        toggle.setStyleSheet(
            "text-align:center;padding:0;" if compact else "color:" + tone(GRAY)
        )
        for btn, title in ((self.settings_button, "设置"), (self.theme_button, "主题")):
            btn.setAccessibleName(tr(title))
            btn.setText("" if compact else tr(title))
        for heading in getattr(self, "section_labels", []):
            heading.setVisible(not compact)
        for i, btn in getattr(self, "navigation", {}).items():
            title = tr(PAGES[i][0])
            caption = tr("进程") if i == 2 and language() == "en" else title
            btn.setText("" if compact else "   " + caption)
            btn.setAccessibleName(title)
            btn.setStyleSheet("text-align:center;padding:0;" if compact else "")

    def new_connection(self):
        self.form.clear_fields()
        self.home(True)

    def home(self, show=True):
        if not show and self.tabs.count():
            self.tabs.changed(self.tabs.currentIndex())
            return
        self.show_landing(self.gateway)
        self.form.host.setFocus()

    def manage(self):
        self.form.clear_secrets()
        self.show_landing(self.manager)

    def experiments(self, section=None, keys=None):
        if self.lab is None:
            from lab.workspace import Workspace

            self.lab = Workspace(self)
            self.screens.addWidget(self.lab)
        self.form.clear_secrets()
        self.lab.navigate(section, keys)
        self.show_landing(self.lab)

    def archive_experiments(self, pairs):
        from lab.capture import archive_experiments

        archive_experiments(self, pairs)

    def show_landing(self, screen):
        self.tabs.remember()
        self.tabs.focus_key(None)
        self.tabs.manager.setChecked(screen is self.manager)
        self.tabs.library.setChecked(screen is self.lab)
        self.filter = None
        self.screens.setCurrentWidget(screen)
        self.render()

    def activate(self, key, page=None):
        if key in ("fleet", "records") and page == 1:
            key = next((n for n in self.nodes if n.active), None)
            if key is None:
                self.manage()
                return
        if key is None:
            self.home()
            return
        if key not in ("fleet", "records") and key not in self.nodes:
            return
        self.tabs.remember()
        self.tabs.focus_key(key)
        state = self.tabs.states[key]
        self.filter = None if key in ("fleet", "records") else key
        self.page = state.page if page is None else page
        self.seconds = state.seconds
        self.scrolls = state.scrolls
        self.form.clear_secrets()
        self.screens.setCurrentWidget(self.root)
        self.render(False)

    def enter(self, n, secret=None):
        if n is None:
            self.activate("fleet")
            return
        if n.state == "断开中":
            return
        if not n.conn and not n.retry_at:
            if secret is None:
                secret = self.credentials(n)
            if secret is None or self.closing or n not in self.nodes:
                return
            self.connect_node(n, secret=secret)
        self.activate(n)

    def open_nodes(self, nodes):
        # Resolve interactive credentials serially, before starting new SSH workers.
        # Each connection then gets an independent worker and a tab.
        ready = {}
        for n in nodes:
            if self.closing:
                return
            if n not in self.nodes or n.state == "断开中":
                continue
            if n.conn or n.retry_at:
                ready[n] = None
                continue
            secret = self.credentials(n)
            if secret is not None:
                ready[n] = secret
        if not ready or self.closing:
            return
        for n, secret in ready.items():
            self.tabs.ensure(n)
            if secret is not None and not n.conn and not n.retry_at:
                self.connect_node(n, secret=secret, render=False)
        self.activate(next(iter(ready)))

    def release_tools(self, n):
        self.watches.disconnect(n)
        for tool in n.tools.values():
            tool.stop()
            self.workspaces.removeWidget(tool)
            tool.deleteLater()
        n.tools.clear()

    def warm_renderer(self):
        # Qt owns its renderer profile on the GUI thread. Only pay the one-off
        # setup cost after login for people who already use web-based tools.
        if self.closing or not any(n.active for n in self.nodes):
            return
        if (
            QApplication.activeModalWidget()
            or QApplication.mouseButtons() != Qt.NoButton
        ):
            QTimer.singleShot(1500, self, self.warm_renderer)
            return
        try:
            from PySide6.QtWebEngineCore import QWebEngineProfile

            QWebEngineProfile.defaultProfile()
        except (RuntimeError, ImportError):
            pass

    def research_pane(self, n, scope):
        from research.dialog import ResearchPanel

        if 10 not in n.tools:
            job = self.training.selected.get(n)
            panel = n.tools[10] = ResearchPanel(
                self, n, job if job in n.jobs else None, embedded=True
            )
            self.workspaces.addWidget(panel)
        panel = n.tools[10]
        panel.refresh_jobs()
        panel.tabs.show_group(scope)
        return panel

    def show_training_task(self, n, index):
        if n in self.nodes and n.active:
            n.task_page = 5
            self.activate(n, 2)
            n.tools[10].tabs.setCurrentIndex(index)

    def show_tool(self, nodes):
        if self.filter is None and len(nodes) > 1:
            active = [n for n in nodes if n.active]
            n = active[0] if active else nodes[0]
        else:
            n = nodes[0]
        if self.page == 4:
            self.hint.setText(tr("切换标签页后，终端和传输任务继续运行。"))
        if self.page == 9:
            if not self.filter:
                badge(self.top, tr(n.state), 1 if n.active else 0)
            self.top.addStretch()
        elif self.page == 10:
            if not self.filter:
                badge(self.top, n.state, 1 if n.active else 0)
            endpoint_text = label(self.top, n.server.display, 13, GRAY, stretch=1)
            endpoint_text.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        else:
            label(self.overview, n.server.name, 15, INK, 650)
            badge(self.overview, n.state, 1 if n.active else 0)
            label(
                self.overview,
                f"{n.server.user}@{n.server.host}:{n.server.ssh}",
                13,
                GRAY,
                stretch=1,
            )
        if n.active:
            self.scroll.hide()
            self.workspaces.show()
            if self.page == 10:
                self.research_pane(n, "tools")
            if self.page not in n.tools:
                if self.page == 3:
                    self.preferences.setValue("terminal/used", True)
                    from shell_view import ShellView

                    tool = ShellView(n.conn.transport)
                    from integration import Launcher

                    tool.launcher = Launcher(tool.pane, self, n)
                elif self.page == 9:
                    from gitgraph.panel import GitGraph

                    tool = GitGraph(self, n)
                else:
                    from files import Transfer

                    tool = Transfer(n.conn.transport)
                    from notifications import operation_failed

                    tool.failed_notice = lambda value: operation_failed(
                        self, n, tr("文件传输"), tr("传输失败")
                    )
                    tool.finished_notice = lambda value: notify(
                        self, n, Event.TRANSFER, tr("文件传输"), value
                    )
                section = tr(PAGES[self.page][0]) if self.page != 4 else tr("文件传输")
                if self.page in (3, 4):
                    self.previews.attach(
                        tool.pane if self.page == 3 else tool.remote, n
                    )
                    tool.report = lambda text: self.log(section, text, n)
                self.log(section, tr("打开工作区"), n)
                self.workspaces.addWidget(tool)
                n.tools[self.page] = tool
            self.workspaces.setCurrentWidget(n.tools[self.page])
            if self.page == 9:
                n.tools[9].controls.attach(self.top)
            elif self.page == 10:
                n.tools[10].refresh_jobs()
        else:
            self.workspaces.hide()
            self.scroll.show()
            card = frame(self.stack, "card", True, 28, 12)
            label(card, n.error or tr("请先连接服务器"), 16, INK, 600, wrap=True)
            button(card, tr("服务器管理"), self.manage, "primary", "server")
            self.stack.addStretch()

    def open_research(self, node, path):
        if node in self.nodes and node.active:
            self.activate(node, 10)
            node.tools[10].open_path(path)

    def open_git(self, node, path):
        if node in self.nodes and node.active:
            self.activate(node, 9)
            node.tools[9].open_path(path)

    def scroll_area(self, box, gap):
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        w = QWidget()
        scroll.setWidget(w)
        w.setAutoFillBackground(False)
        body = layout(w, True, (0, 0, 8, 4), gap)
        body.setAlignment(Qt.AlignTop)
        box.addWidget(scroll, 1)
        return scroll, body

    def save(self):
        self.store_profiles()
        self.refresh_profiles()

    def store_profiles(self):
        """Persist board-only changes without rebuilding unrelated screens."""
        try:
            save_profiles(self.file, [n.server for n in self.nodes if n.archived])
        except OSError as exc:
            QMessageBox.warning(self, tr("无法保存配置"), str(exc))

    def refresh_profiles(self):
        self.form.refresh_hint()
        self.gateway.sync()
        self.manager.sync()
        for view in self.log_views:
            view.refresh_names()
        if self.radar_view is not None:
            self.radar_view.update_data()
        self.render()

    @staticmethod
    def log_key(n):
        return server_log_key(identity(n.server))

    def log(self, name, text, node=None):
        if self.ops.migrating:
            self.ops.messages.append((name, text, node))
            return
        msg = f"{time.strftime('%Y-%m-%d %H:%M:%S')}   [{name}]  {text}"
        self.journals.append(self.log_key(node) if node else "session", msg)

    def flush_logs(self, defer=False):
        keep = {self.log_key(n) for n in self.nodes if n.conn or n.retry_at}
        keep.update(view.key for view in self.log_views)
        (self.journals.schedule if defer else self.journals.flush)(keep)

    def show_logs(self, n=None):
        target = n or self.filter
        selected = self.log_key(target) if target else None
        self.flush_logs()
        if self.logbox is not None:
            self.logbox.populate(selected)
            self.logbox.showNormal()
            self.logbox.raise_()
            self.logbox.activateWindow()
            return
        self.logbox = LogDialog(self, selected)
        self.logbox.finished.connect(lambda _: setattr(self, "logbox", None))
        self.logbox.show()

    def view(self, page):
        if page in (2, 7):
            selected = 0 if page == 7 else 4
            changed = any(n.task_page != selected for n in self.visible())
            for n in self.visible():
                n.task_page = selected
            page = 2
            if changed and self.page == 2 and self.screens.currentWidget() is self.root:
                self.render()
                return
        if page == 5:
            self.activate("records")
            return
        if page in (11, 12, 13, 14) and not self.filter:
            n = next(
                (n for n in self.nodes if n.active),
                self.nodes[0] if self.nodes else None,
            )
            if not n:
                return self.manage()
            return self.activate(n, page)
        target = self.filter or "fleet"
        if not self.filter and (
            self.tabs.active != "fleet" or page in (1, 3, 4, 9, 10)
        ):
            target = next((n for n in self.nodes if n.active), "fleet")
        if (
            self.tabs.active == target
            and self.page == page
            and self.screens.currentWidget() is self.root
        ):
            return
        self.activate(target, page)

    def visible(self):
        return [self.filter] if self.filter else self.nodes

    def nativeEvent(self, kind, message):
        if taskbar_created(message):
            QTimer.singleShot(0, self, self.apply_overlay)
        return super().nativeEvent(kind, message)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if not hasattr(self, "content_area"):
            return
        small = self.width() < 1060
        if not small:
            self._user_expanded = False
        fold = small and not getattr(self, "_user_expanded", False)
        dense = self.height() < 740
        if fold != self.auto_fold:
            self.auto_fold = fold
            self.update_sidebar()
        if self.window_dense != dense:
            self.window_dense = dense
            self.dirty = True

    def changeEvent(self, event):
        from PySide6.QtCore import QEvent

        if (
            event.type() == QEvent.WindowStateChange
            and self.isMinimized()
            and getattr(self, "templates", None)
        ):
            self.templates.mask()
        super().changeEvent(event)

    def showEvent(self, event):
        super().showEvent(event)
        if sys.platform == "win32":
            QTimer.singleShot(0, self, self.apply_overlay)

    def apply_overlay(self):
        if not self.isVisible() or self.closing:
            return
        if self.corner != "br":
            overlay(self, False)
            if self.has_online:
                from native_icon import window_icons

                window_icons(self, self.online_icon)
            else:
                set_native_icon(self)
            return
        if overlay(self, self.has_online):
            # Explorer draws the separate badge over the unmarked executable icon.
            set_native_icon(self)

    def change_corner(self, corner):
        self.corner = corner
        self.preferences.setValue("ui/corner", corner)
        self.online_icon = connection_icon(self.normal_icon, corner)
        self.update_connection_icon(force=True)

    def update_connection_icon(self, force=False):
        online = any(n.active for n in self.nodes)
        if online == self.has_online and not force:
            return
        self.has_online = online
        from native_icon import free_icons

        if not online or self.corner == "br":
            free_icons(self)
        image = self.online_icon if online else self.normal_icon
        self.setWindowIcon(image)
        self.brand_icon.setPixmap(image.pixmap(22, 22))
        if self.tray:
            self.tray.setIcon(image)
        self.apply_overlay()
        if not online:
            set_native_icon(self)

    def render(self, keep=True):
        if self.closing:
            return
        self.dirty = False
        self.ops.view = None
        self.training.reset_page()
        if (
            hasattr(self, "templates")
            and self.templates.node
            and (self.page != 8 or not self.nodes)
        ):
            self.templates.mask()
            self.templates.signature = None
            self.templates.node = None
            self.templates.nodes = []
            self.templates.tasks.clear()
            self.templates.body.clear()
        self.update_connection_icon()
        if self.tray:
            self.tray.refresh()
        self.tabs.sync()
        if self.screens.currentWidget() is not self.gateway:
            self.gateway.sync_states()
        if self.screens.currentWidget() is not self.root:
            self.screens.currentWidget().sync()
            return
        self.series = {}
        self.process_tables = {}
        self.host_fields = {}
        self.watch_fields = {}
        keep_tool = self.page in (3, 4, 8, 9, 10) and self.workspaces.isVisible()
        if not keep_tool:
            self.scroll.show()
        dense = self.window_dense
        self.content_area.setContentsMargins(
            *((12, 7, 9, 5) if dense else (25, 16, 16, 8))
        )
        self.top.setContentsMargins(*((13, 6, 13, 6) if dense else (26, 15, 24, 15)))
        self.top.setSpacing(5 if self.width() < 1160 else 10)
        self.footer.parentWidget().setVisible(
            not dense and self.page not in (3, 6, 8, 9, 10)
        )
        if self.page not in (3, 4, 8, 9, 10):
            self.workspaces.hide()
        scroll = self.scroll.verticalScrollBar()
        y = scroll.value() if keep else self.scrolls.get(self.page, 0)
        self.views = {}
        self.stack.setSpacing(7 if dense else 12 if self.page == 1 else 15)
        self.stack.setAlignment(Qt.AlignTop)
        self.top.parentWidget().setFixedHeight(
            49 if dense else 66 if self.page in (1, 2, 3, 4, 9, 10) else 80
        )
        self.overview.parentWidget().setVisible(
            self.page not in (1, 9, 10, 11, 12, 13, 14)
            and (not self.filter or self.page in (3, 4))
        )
        for box in (self.top, self.overview, self.stack):
            clear(box)
        nav_key = (language(), self.theme)
        if getattr(self, "nav_key", None) != nav_key:
            self.nav_key = nav_key
            clear(self.nav)
            self.navigation = {}
            self.section_labels = []
            self.nav.setSpacing(2)
            for i, (caption, glyph) in PAGES.items():
                if i in (0, 2, 3):
                    heading = label(
                        self.nav,
                        tr({0: "监视与训练", 2: "管理与审计", 3: "开发与协作"}[i]),
                        11,
                        GRAY,
                        600,
                    )
                    heading.setContentsMargins(9, 6, 0, 3)
                    self.section_labels.append(heading)
                self.navigation[i] = button(
                    self.nav,
                    "   " + tr(caption),
                    lambda i=i: self.view(i),
                    "nav",
                    glyph,
                )
            self.sidebar_labels()
        for i, b in self.navigation.items():
            kind = "selected" if self.page == i else "nav"
            if b.objectName() != kind:
                b.setObjectName(kind)
                b.setIcon(icon(PAGES[i][1], BLUE if i == self.page else GRAY))
                b.style().unpolish(b)
                b.style().polish(b)
        title = tr("存档中心") if self.page == 5 else tr(PAGES[self.page][0])
        label(self.top, title, 20 if dense else 23, INK, 700)
        from preferences import context_manual

        button(
            self.top, "", lambda: context_manual(self), "icon", "help", tr("本页帮助")
        )
        if self.filter and self.page in (0, 1) and self.filter.active:
            from mini import show_mini

            button(
                self.top, "", lambda: show_mini(self), "icon", "mini", tr("悬浮小窗")
            )
        if self.filter and self.page in (0, 1, 2, 6, 9, 10, 11, 12, 13, 14):
            n = self.filter
            badge(self.top, tr(n.state), 1 if n.active else 3 if n.error else 0)
            if self.page in (0, 2, 6):
                from inspector import available_text

                self.gpu_count = label(self.top, available_text(n), 14, BLUE, 600)
        if self.page not in (9, 10) or not self.visible():
            self.top.addStretch()
        nodes = self.visible()
        if self.page in (11, 12, 13, 14):
            self.hint.setText("")
            self.footer.parentWidget().hide()
            self.top.parentWidget().setFixedHeight(52 if dense else 66)
            if self.filter:
                from ops.views import View

                self.stack.setAlignment(Qt.AlignmentFlag(0))
                if self.page == 13:
                    from ops.review import Review

                    self.stack.addWidget(Review(self, self.filter), 1)
                else:
                    self.stack.addWidget(View(self, self.filter, self.page), 1)
            else:
                button(self.top, tr("服务器管理"), self.manage, "", "server")
                label(self.stack, tr("请先选择服务器"), 14, GRAY, wrap=True)
            return
        if (
            self.page == 2
            and self.filter
            and self.filter.active
            and self.filter.task_page == 5
        ):
            n = self.filter
            panel = self.research_pane(n, "tasks")
            self.scroll.hide()
            self.workspaces.setCurrentWidget(panel)
            self.workspaces.show()
            self.footer.parentWidget().hide()
            button(self.top, tr("返回进程管理"), lambda: self.view(2), "", "left")
            button(
                self.top,
                tr("实验库"),
                lambda: self.experiments("library"),
                "link",
                "layers",
            )
            return
        if self.page == 8 and nodes:
            from prompts import Templates

            if not hasattr(self, "templates"):
                self.templates = Templates(self)
                self.workspaces.addWidget(self.templates)
            self.templates.sync(nodes)
            self.scroll.hide()
            self.workspaces.setCurrentWidget(self.templates)
            self.workspaces.show()
            return
        if self.page == 5:
            record_list(self)
            return
        if not nodes:
            self.workspaces.hide()
            self.scroll.show()
            self.overview.parentWidget().hide()
            self.footer.parentWidget().hide()
            self.empty()
            return
        if self.page == 6:
            show_radar(self)
            return
        if self.page in (3, 4, 9, 10):
            self.show_tool(nodes)
            return
        if self.page == 1:
            managing = self.training.prepare(nodes)
            if managing and any(n.jobs for n in nodes):
                button(
                    self.top,
                    "" if self.scroll.width() < 850 else tr("最近使用"),
                    self.training.manager.history,
                    "",
                    "archive",
                    tr("最近使用"),
                )
            if managing and any(n.active for n in nodes):
                button(
                    self.top,
                    "" if self.scroll.width() < 850 else tr("端口检测"),
                    lambda: self.inspect_ports(nodes),
                    "",
                    "tasks",
                    tr("端口检测"),
                )
                button(self.top, tr("添加日志目录"), self.add_task, "primary", "add")
            self.hint.setText(tr("启动成功后可打开 TensorBoard 或内置看板。"))
        elif self.page == 2:
            if any(n.task_page == 2 for n in nodes):
                button(
                    self.top, tr("立即采集"), self.refresh, "", "refresh"
                ).setEnabled(any(n.active for n in nodes))
            if self.filter:
                from tasks.launch import start_dialog

                button(
                    self.top,
                    tr("启动脚本"),
                    lambda n=self.filter: start_dialog(self, n),
                    "primary",
                    "play",
                ).setEnabled(self.filter.active)
        else:
            windows = QComboBox()
            for value, caption in [
                (60, tr("最近 1 分钟")),
                (300, tr("最近 5 分钟")),
                (900, tr("最近 15 分钟")),
                (3600, tr("最近 1 小时")),
            ]:
                windows.addItem(caption, value)
            windows.setCurrentIndex(windows.findData(self.seconds))
            windows.currentIndexChanged.connect(
                lambda _: self.window_change(windows.currentData())
            )
            self.top.addWidget(windows)
            button(
                self.top, "", self.refresh, "", "refresh", tr("立即采集资源和进程数据")
            ).setEnabled(any(n.active for n in nodes))
            self.hint.setText(
                tr("时间轴按本机时间显示  ·  PCHIP 保形插值  ·  悬停查看实测值")
            )
        label(
            self.overview,
            self.filter.server.name if self.filter else tr("全部服务器"),
            14,
            INK,
            600,
            1,
        )
        online = sum(n.active for n in nodes)
        label(
            self.overview, tr("{0} / {1} 台在线").format(online, len(nodes)), 13, GRAY
        )
        label(self.overview, " · ", 13, GRAY)
        if self.page == 2:
            self.hint.setText(
                tr(
                    "显存与 GPU 编号按顺序对应，内存为进程常驻内存 RSS。— 表示暂时无法读取。"
                )
            )
            if self.filter and self.filter.task_page != 2:
                self.hint.setText(
                    tr("释放端口可能会结束对应进程。请先核对服务器、PID 和工作目录。")
                    if self.filter.task_page == 0
                    else ""
                )
            label(
                self.overview,
                tr("{0} 个 GPU 进程").format(sum(len(n.processes) for n in nodes)),
                13,
                GRAY,
            )
        elif self.page == 1:
            jobs = [j for n in nodes for j in n.jobs]
            label(
                self.overview,
                tr("{0} / {1} 个任务运行中").format(
                    sum(j.state == "运行中" for j in jobs), len(jobs)
                ),
                13,
                GRAY,
            )
        else:
            count = sum(len(n.devices) for n in nodes if n.active and not n.issue)
            label(self.overview, tr("{0} 张 GPU").format(count), 13, GRAY)
        if self.page != 1 or not self.training.show():
            for n in nodes:
                self.group(n)
        # Give charts the remaining viewport height. Compact pages retain their natural height.
        if (self.page == 1 and self.training.fill_page) or (
            self.page == 2 and len(nodes) == 1
        ):
            self.stack.setAlignment(Qt.AlignmentFlag(0))
            if not self.training.manager.rows:
                self.stack.setStretch(self.stack.count() - 1, 1)
        else:
            self.stack.addStretch()
        self.refresh_visible()

        key, page = self.tabs.active, self.page

        def restore():
            if self.tabs.active == key and self.page == page:
                scroll.setValue(y)

        QTimer.singleShot(0, restore)

    def empty(self):
        self.stack.setAlignment(Qt.AlignmentFlag(0))
        card = frame(self.stack, "card", True, 24, 14, 1)
        card.addStretch()
        glyph = label(card, "")
        glyph.setPixmap(icon("server", BLUE, 50).pixmap(50, 50))
        glyph.setAlignment(Qt.AlignCenter)
        title = label(card, tr("添加第一台训练服务器"), 22, INK, 700)
        title.setAlignment(Qt.AlignCenter)
        msg = label(
            card,
            tr("连接 SSH 后即可查看服务器资源、打开终端、收发文件或添加训练目录。"),
            14,
            GRAY,
            wrap=True,
        )
        msg.setAlignment(Qt.AlignCenter)
        row = frame(card)
        row.addStretch()
        button(row, tr("添加服务器"), lambda: self.home(True), "primary", "add")
        row.addStretch()
        card.addStretch()

    def group(self, n):
        s = n.server
        card = frame(self.stack, "card", True, (20, 15, 20, 16), 12)
        if not self.filter:
            header = frame(card)
            label(header, s.name, 15, INK, 650)
            badge(header, tr(n.state), 1 if n.active else 3 if n.error else 0)
            label(header, f"{s.user}@{s.host}:{s.ssh}", 12, GRAY, 400, 1)
            if self.page == 1 and n.active:
                button(header, tr("添加目录"), lambda: self.edit_task(n), "link", "add")
            else:
                label(header, tr("{0} 秒采样").format(s.interval), 12, GRAY)
        if n.error:
            label(card, tr(n.error), 13, RED, wrap=True)
        if self.page == 0:
            monitoring(self, n, card)
        if self.page == 2:
            task_panel(self, n, card)
            return
        if self.page == 1:
            if not n.active:
                line(card)
                label(card, tr("请先连接 SSH，再管理 TensorBoard 任务。"), 13, GRAY)
                return
            if not n.jobs:
                line(card)
                label(
                    card,
                    tr("点击「添加目录」指定远端日志目录，或转发已有的 TensorBoard。"),
                    13,
                    GRAY,
                    wrap=True,
                )
        elif n.active and n.devices and not n.issue:
            for idx, dev in n.devices.items():
                line(card)
                self.gpu_card(card, n, idx, dev)
        else:
            line(card)
            text = n.issue or (
                tr("正在获取 GPU 数据…")
                if n.active
                else (
                    tr("等待 SSH 连接…")
                    if n.conn
                    else tr("连接后显示 CPU、系统内存、GPU 利用率和显存。")
                )
            )
            label(card, text, 13, RED if n.issue else GRAY, wrap=True)

    def gpu_card(self, card, n, idx, dev):
        row = frame(card)
        badge(row, "GPU " + idx, 2)
        label(row, dev.row[1], 15, INK, 600, 1)
        extra = label(row, "", 13, GRAY)
        charts = frame(card, gap=25)
        entries = []
        for text, col in [(tr("GPU 利用率"), TEAL), (tr("显存占用"), VIOLET)]:
            side = frame(charts, vertical=True, gap=7, stretch=1)
            title = frame(side, gap=7)
            dot = label(title, "")
            dot.setPixmap(icon("dot", col, 15).pixmap(15, 15))
            label(title, text, 13, GRAY, 600)
            title.addStretch()
            val = label(title, "", 21, col, 700)
            graph = Plot(col)
            graph.setFixedHeight(140)
            side.addWidget(graph)
            entries.append((val, graph))
        split_layout(self, "gpu", charts, [480, 480])
        self.views[dev] = (extra, entries, n)
        self.update_gpu(dev)

    def update_gpu(self, dev):
        if dev not in self.views:
            return
        extra, entries, n = self.views[dev]
        (uv, up), (mv, mp) = entries
        row = dev.row

        def reading(s, suffix):
            return f"{float(s):g}{suffix}" if number(s) is not None else "—"

        extra.setText(f"{reading(row[5], ' °C')}     ·     {reading(row[6], ' W')}")
        _, use, mem = dev.samples[-1]
        total = number(row[4])
        uv.setText(f"{use:g}%" if use is not None else "—")
        mv.setText(
            (f"{mem:.2f}" if mem is not None else "—")
            + (f" / {total / 1024:.1f} GiB" if total else " GiB")
        )
        gap = max(5, n.server.interval * 2.6)
        up.series(dev.samples, 1, gap, self.seconds, 100, "%")
        limit = (
            total / 1024 if total else max((v[2] or 0 for v in dev.samples), default=1)
        )
        mp.series(dev.samples, 2, gap, self.seconds, limit, " GiB")

    def tick(self):
        if self.closing:
            return
        self.ops.tick()
        self.watches.tick()
        if self.lab is not None:
            self.lab.sampling.tick()
        self.training.tick()
        self.training.manager.tick()
        ProcessHistory.balance(n.history for n in self.nodes)
        for n in self.nodes:
            if 9 in n.tools:
                n.tools[9].controls.tick()
            if n.retry_at and n.failures > self.policy.attempts and not n.conn:
                alert(
                    self,
                    n.server.display + tr("  ·  已停止重连"),
                    [tr("已达到重连次数上限")],
                    n,
                    status=None if n.outage.notified else SSHStatus.DISCONNECTED,
                )
                self.forget_session(n)
                n.state = "连接失败"
                self.dirty = True
            warning = n.outage.reminder(self.policy)
            if warning:
                alert(
                    self,
                    n.server.display + tr("  ·  SSH 连接中断"),
                    [warning],
                    n,
                    status=SSHStatus.DISCONNECTED,
                )
            if n.retry_at and time.monotonic() >= n.retry_at and not n.conn:
                self.connect_node(n)
        self.refresh_visible()

    def refresh_visible(self):
        if (
            self.screens.currentWidget() is not self.root
            or self.isMinimized()
            or not self.isVisible()
        ):
            return
        if self.filter and self.page in (0, 2, 6) and hasattr(self, "gpu_count"):
            from inspector import available_text

            self.gpu_count.setText(available_text(self.filter))
        if self.page == 6 and self.radar_view:
            self.radar_view.update_data()
        if self.page == 0:
            for n in self.host_fields:
                refresh_host(self, n)
            for dev, (extra, _, _) in self.views.items():
                if not extra.visibleRegion().isEmpty():
                    self.update_gpu(dev)
        if self.page in (0, 2):
            for target in self.series:
                refresh_pair(self, target)
        self.timestamp.setText(time.strftime("%H:%M:%S"))

    def window_change(self, seconds):
        self.seconds = seconds
        self.refresh_visible()

    def refresh(self):
        for n in self.visible():
            if n.active:
                n.conn.refresh.set()

    def rename_server(self, n):
        if n not in self.nodes:
            return
        s = n.server
        name, accepted = QInputDialog.getText(
            self,
            tr("重命名服务器"),
            tr("服务器名称（清空后恢复 {0}）").format(s.default_name),
            QLineEdit.Normal,
            s.name,
        )
        if not accepted or n not in self.nodes:
            return
        name = name.strip() or s.default_name
        if name == s.name:
            return
        if (
            endpoint(self.form.host.text(), self.form.ssh.value()),
            self.form.user.text().strip(),
        ) == identity(s):
            self.form.name.setText("" if name == s.default_name else name)
        s.name = name
        self.save()

    def edit_server(self, n=None, *, archive=False):
        dlg = ServerEditor(
            self, [a.server for a in self.nodes], n.server if n else None
        )
        if archive:
            dlg.auto.setChecked(False)
        if not dlg.exec():
            dlg.deleteLater()
            return
        secret, dlg.login_secret = dlg.login_secret, None
        dlg.deleteLater()
        if n:
            for other in self.nodes:
                if n is not other and identity(other.server) == identity(dlg.value):
                    self.enter(other)
                    return
            if not self.replace_server(n, dlg.value):
                return
            self.forget_session(n)
            n.issue = n.error = ""
            n.state = "未连接"
            n.devices.clear()
        else:
            n = Node(dlg.value)
            self.nodes.append(n)
        self.save()
        if dlg.auto.isChecked():
            self.enter(n, secret=secret)
        return n

    def server_menu(self, n, btn, pos=None):
        menu = QMenu(self)
        rename = menu.addAction(tr("重命名"))
        edit = menu.addAction(tr("编辑服务器"))
        edit.setEnabled(not n.conn and not n.retry_at)
        logs = menu.addAction(tr("会话日志"))
        archive = menu.addAction(tr("保存 SSH 存档")) if not n.archived else None
        remove = menu.addAction(tr("移除服务器"))
        remove.setEnabled(not n.conn and not n.retry_at)
        result = menu.exec(
            pos if pos is not None else btn.mapToGlobal(btn.rect().bottomLeft())
        )
        if archive and result == archive:
            self.store_profile(n)
        elif result == rename:
            self.rename_server(n)
        elif result == edit and not n.conn:
            self.edit_server(n)
        elif result == logs:
            self.show_logs(n)
        elif (
            result == remove
            and not n.conn
            and self.ask(
                tr("从列表移除 {0}、已记住的凭据和监视配置？远端文件将保留。").format(
                    n.server.name
                )
            )
        ):
            if not self.erase_login(n):
                menu.deleteLater()
                return
            self.nodes.remove(n)
            if self.filter is n:
                self.filter = None
            self.save()
        menu.deleteLater()

    def board_menu(self, n, j, btn):
        menu = QMenu(self)
        edit = menu.addAction(tr("编辑任务"))
        modify = menu.addAction(tr("修改端口"))
        modify.setEnabled(
            not j.recovery
            and (not j.worker or (j.state == "运行中" and not j.changing))
        )
        inspect = menu.addAction(tr("端口检测"))
        related = menu.addAction(tr("关联进程管理"))
        related.setEnabled(
            n.active
            and j.board.mode == "launch"
            and not j.changing
            and (j.state == "运行中" or not j.worker and j.state != "停止中")
        )
        copy = menu.addAction(tr("复制本地地址"))
        copy.setEnabled(j.state == "运行中")
        tutorial = menu.addAction(tr("连接教程"))
        tutorial.setEnabled(j.state == "运行中")
        folder = menu.addAction(tr("复制日志目录"))
        folder.setEnabled(j.board.mode == "launch")
        logs = menu.addAction(tr("会话日志"))
        remove = menu.addAction(tr("移除监视任务"))
        for a in [edit, remove]:
            a.setEnabled(
                not j.worker
                and not j.recovery
                and j not in n.waiting
                and j.state != "停止中"
            )
        result = menu.exec(btn.mapToGlobal(btn.rect().bottomLeft()))
        if result == inspect:
            cfg = j.worker.cfg if j.worker else j.board
            port_dialog(self, self, n, cfg.remote, cfg.local)
        elif result == related and n.active:
            from training.related_dialog import show_related

            show_related(self, n, j)
        elif result == modify and n.active:
            self.edit_task(n, j, True)
        elif result == edit and not j.worker:
            self.edit_task(n, j)
        elif result == tutorial:
            show_guide(self, j)
        elif result == folder:
            QApplication.clipboard().setText(j.board.logdir)
        elif result == copy and j.worker:
            QApplication.clipboard().setText(j.worker.cfg.url)
        elif result == logs:
            self.show_logs(n)
        elif (
            result == remove
            and not j.worker
            and self.ask(tr("从列表移除 {0}？远端日志将保留。").format(j.board.name))
        ):
            n.resume.discard(j)
            n.server.boards.remove(j.board)
            n.jobs.remove(j)
            self.save()
        menu.deleteLater()

    def inspect_ports(self, nodes):
        nodes = [n for n in nodes if n.active]
        if not nodes:
            return
        n = nodes[0]
        if len(nodes) > 1:
            names = [p.server.display for p in nodes]
            choice, ok = QInputDialog.getItem(
                self, tr("端口检测"), tr("服务器"), names, 0, False
            )
            if not ok:
                return
            n = nodes[names.index(choice)]
        port_dialog(self, self, n)

    def add_task(self):
        nodes = [n for n in self.visible() if n.active]
        if self.screens.currentWidget() is not self.root or self.page != 1 or not nodes:
            return
        if len(nodes) > 1:
            names = [n.server.display for n in nodes]
            chosen, ok = QInputDialog.getItem(
                self, tr("添加日志目录"), tr("选择服务器"), names, 0, False
            )
            if not ok:
                return
            target = nodes[names.index(chosen)]
        else:
            target = nodes[0]
        self.edit_task(target)

    def store_profile(self, n):
        n.archived = True
        if n.active:
            self.remember_login(n)
        self.save()

    def replace_server(self, n, server):
        if identity(n.server) == identity(server):
            server.git_paths = n.server.git_paths
        if binding(n.server) == binding(server):
            server.credential_id = n.server.credential_id
        else:
            if not self.erase_login(n):
                return False
            n.skip_vault = False
        if identity(n.server) != identity(server):
            self.watches.remove(n)
        n.server = server
        return True

    def erase_login(self, n):
        try:
            self.vault.remove(n.server)
            if self.form.filled and self.form.filled[0] is n:
                self.form.clear_secrets()
        except VaultError:
            QMessageBox.warning(
                self,
                tr("无法删除凭据"),
                tr("请解锁系统密钥环或检查本地目录权限后重试。原存档已保留。"),
            )
            return False
        return True

    def forget_login(self, n):
        if self.ask(
            tr("忘记 {0} 的登录凭据？当前会话和连接设置将保留。").format(n.server.name)
        ) and self.erase_login(n):
            self.save()

    @property
    def vault_enabled(self):
        return self.preferences.value("vaultEnabled", True, type=bool)

    def set_vault_enabled(self, enabled):
        if not enabled and self.form.filled:
            self.form.clear_secrets()
        if not enabled and hasattr(self, "templates"):
            self.templates.mask()
        self.preferences.setValue("vaultEnabled", enabled)
        self.preferences.sync()
        self.form.refresh_hint()

    def remember_login(self, n):
        if not self.vault_enabled:
            return
        if not n.archived or n.secret is None or n.server.auth == "agent":
            return
        if n.server.auth == "key" and not n.secret:
            self.erase_login(n)
            return
        try:
            self.vault.save(n.server, n.secret)
            n.skip_vault = False
        except VaultError:
            n.skip_vault = True
            QMessageBox.warning(
                self,
                tr("未能记住凭据"),
                tr("SSH 已连接。本次凭据未保存，请检查本地目录权限或解锁系统密钥环。"),
            )

    def edit_task(self, n, j=None, ports_only=False):
        if (
            self.page != 1
            or not n.active
            or self.screens.currentWidget() is not self.root
        ):
            return
        dlg = BoardEditor(
            self, [a.server for a in self.nodes], n.server, j.board if j else None
        )
        if ports_only:
            dlg.ports_only()
        if not dlg.exec() or not n.active or self.page != 1:
            dlg.deleteLater()
            return
        dlg.deleteLater()
        b = dlg.value
        from fleet import directory

        if b.mode == "launch":
            for other in n.jobs:
                if (
                    other is not j
                    and other.board.mode == "launch"
                    and directory(other.board.logdir) == directory(b.logdir)
                ):
                    self.training.manager.locate(n, other)
                    QMessageBox.information(
                        self,
                        tr("日志目录"),
                        tr("该目录已存在，已定位到原任务。可通过编辑任务更换环境。"),
                    )
                    return
        if j and j.worker:
            if j.state != "运行中" or j.changing:
                return
            if (
                b.mode == j.board.mode
                and b.runtime == j.board.runtime
                and (
                    b.mode == "forward"
                    or b.remote == j.board.remote
                    or (not b.remote and b.last_remote == j.worker.cfg.remote)
                )
            ):
                j.changing = b
                j.worker.rebind = n.server.config(b)
            elif self.ask(
                tr("修改远端启动端口或切换服务模式需要停止此任务后重新启动，确定继续？")
            ):
                if not j.worker or j not in n.jobs or j.state != "运行中" or j.changing:
                    return
                j.restart = b
                self.toggle_job(n, j)
            return
        new = Job(b)
        if j:
            n.resume.discard(j)
            n.server.boards[n.jobs.index(j)] = b
            n.jobs[n.jobs.index(j)] = new
        else:
            n.server.boards.append(b)
            n.jobs.append(new)
        self.training.manager.locate(n, new, render=False)
        self.save()
        self.training.manager.reveal(new)
        if dlg.auto.isChecked():
            self.toggle_job(n, new)

    def ask(self, text):
        if len(text) > 115 or text.count("\n") >= 2:
            from adaptive import confirm_action

            return confirm_action(self, tr("确认操作"), text)
        return (
            QMessageBox.question(
                self,
                "RemoteAnything",
                text,
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No,
            )
            == QMessageBox.Yes
        )

    def credentials(self, n):
        if (
            self.vault_enabled
            and n.archived
            and n.server.credential_id
            and not n.skip_vault
        ):
            try:
                stored = self.vault.read(n.server)
                if stored is not None:
                    return stored
            except VaultError:
                QMessageBox.warning(
                    self,
                    tr("无法读取登录凭据"),
                    tr("请检查系统账户或密钥环。可手动登录，成功后将更新凭据。"),
                )
        if n.server.auth == "inline":
            return PasteKeyDialog.request(self, n.server)
        if n.server.auth == "agent":
            return ""
        if n.server.auth == "key":
            try:
                from session import credentials

                credentials(n.server.config(), "")
                return ""
            except ValueError:
                pass
        prompt = tr("SSH 登录密码") if n.server.auth == "password" else tr("私钥口令")
        secret, ok = QInputDialog.getText(
            self, tr("连接 ") + n.server.display, prompt, QLineEdit.Password
        )
        return secret if ok else None

    def connect_visible(self):
        self.open_nodes([n for n in self.visible() if not n.conn])

    def toggle(self, n, *, confirmed=False):
        if n.retry_at and not n.conn:
            self.forget_session(n)
            n.error = ""
            n.state = "未连接"
            self.render()
        elif n.conn:
            if (
                not confirmed
                and any(getattr(t, "busy", False) for t in n.tools.values())
                and not self.ask(tr("正在传输文件，确定取消传输并断开连接？"))
            ):
                return
            self.release_tools(n)
            self.forget_session(n)
            n.state = "断开中"
            n.conn.cancel()
            self.render()
        else:
            self.connect_node(n)

    def forget_session(self, n):
        # Only final disconnects reach here. A retry keeps the same time series.
        n.recent_ports = []
        self.ops.reset(n, "SSH 已断开")
        n.history.clear()
        self.training.release(n)
        n.retry_at = n.failures = 0
        n.outage.clear()
        n.secret = None
        n.recover = False
        n.resume.clear()
        for job in n.jobs:
            if job.state == "等待重连":
                job.state = "已停止"

    def connect_node(self, n, tasks=(), *, secret=None, render=True):
        if self.closing or (n.conn and n.conn.stop.is_set()):
            return
        if not n.conn:
            for other in self.nodes:
                if (
                    other is not n
                    and other.conn
                    and identity(n.server) == identity(other.server)
                ):
                    self.activate(other)
                    return
            if n.retry_at:
                secret = n.secret
            elif secret is None:
                secret = self.credentials(n)
            n.retry_at = 0
            if secret is None:
                return
            self.tabs.ensure(n)
            if not n.recover:
                n.used_stored = isinstance(secret, Stored)
            if isinstance(secret, Stored):
                secret = secret.value
            n.secret = secret
            n.generation += 1
            gen = n.generation
            n.state = "连接中"
            n.error = n.issue = ""
            n.devices.clear()

            def emit(kind, value):
                self.q.put((n, gen, None, kind, value))

            def confirm(host, kind, fp):
                event = threading.Event()
                event.trusted = False
                emit("trust", (event, host, kind, fp))
                while not event.wait(0.2):
                    if conn.stop.is_set():
                        return False
                return event.trusted and not conn.stop.is_set()

            conn = Connection(n.server, self.hosts, emit, confirm)
            conn.owner = self.tb_owner
            n.conn = conn
            self.log(n.server.name, tr("正在连接 SSH"), n)
            # Avoid retaining an extra copy in the worker arguments.
            pending = [secret]
            del secret
            background(lambda: conn.run(pending.pop()))
        for j in tasks:
            if not j.worker and j not in n.waiting and j.state != "停止中":
                if n.active:
                    self.start_job(n, j)
                else:
                    n.waiting.append(j)
                    j.error = ""
                    j.state = "等待连接"
        if render:
            self.render()

    def start_job(self, n, j, reuse=None):
        gen = n.generation
        n.resume.add(j)
        j.error = ""
        j.candidates = None
        j.state = "启动中"

        def emit(kind, value):
            # Log bursts must not accumulate in the unbounded UI event queue.
            if kind == "log":
                self.log(n.server.name + " / " + j.board.name, value, n)
            else:
                self.q.put((n, gen, j, kind, value))

        try:
            from dataclasses import replace

            from fleet import ports

            local, remote = ports(
                [node.server for node in self.nodes], n.server, j.board
            )
            cfg = replace(
                n.server.config(j.board),
                reserved_local=tuple(local),
                reserved_remote=tuple(remote),
                related_popup=self.preferences.value(
                    "train/relatedPopup", False, type=bool
                ),
            )
            j.worker = n.conn.start(cfg, emit, j.recovery, reuse)
            j.recovery = None
            self.log(n.server.name + " / " + j.board.name, tr("启动监视任务"), n)
        except RuntimeError as exc:
            n.resume.discard(j)
            j.state = "失败"
            j.error = str(exc)

            from notifications import operation_failed

            operation_failed(self, n, "TensorBoard", tr("启动失败，请检查实例详情"))

    def after_stop(self, n, j):
        """Commit the requested launch mode only after the old worker stopped."""
        pending, j.restart = j.restart, None
        if j.error:
            from notifications import operation_failed

            reason = (
                "停止失败，请检查实例详情"
                if pending or "停止" in j.error or "退出尚未确认" in j.error
                else "启动失败，请检查实例详情"
            )
            operation_failed(self, n, "TensorBoard", tr(reason))
            return False
        if pending and n.active and not self.closing and j in n.jobs:
            n.server.boards[n.jobs.index(j)] = j.board = pending
            self.store_profiles()
            self.start_job(n, j)
            return True
        return False

    def toggle_job(self, n, j, render=True):
        if j in n.resume and not j.worker:
            n.resume.discard(j)
            j.state = "已停止"
        elif j in n.waiting:
            n.waiting.remove(j)
            j.state = "已停止"
        elif j.worker:
            n.resume.discard(j)
            j.state = "停止中"
            j.worker.terminate = True
            j.worker.stop.set()
        else:
            self.connect_node(n, [j], render=False)
        if render:
            self.render()

    def events(self):
        deadline = time.monotonic() + 0.009
        for _ in range(250):
            if time.monotonic() >= deadline:
                break
            try:
                node, gen, j, kind, value = self.q.get_nowait()
            except queue.Empty:
                break
            if node.generation != gen or not node.conn:
                continue
            if j:
                self.task_event(node, j, kind, value)
            else:
                self.node_event(node, kind, value)
        if self.closing:
            if not any(n.conn for n in self.nodes) or time.monotonic() > self.cutoff:
                self.timer.stop()
                self.close()
        elif self.dirty:
            if self.tray and not self.isVisible():
                self.update_connection_icon()
                self.tray.refresh()
                self.dirty = False
            else:
                self.render()

    def node_event(self, n, kind, v):
        name = n.server.display
        if kind == "trust":
            event, host, typ, fp = v
            event.trusted = not n.conn.stop.is_set() and self.ask(
                tr(
                    "首次连接 {0}\n{1}  ·  {2}\n\n{3}\n\n请与管理员核实主机指纹。确认一致并信任此服务器？"
                ).format(name, host, typ, fp)
            )
            event.set()
            return
        if kind == "latency":
            n.host.probe(v)
            return
        if kind == "offline":
            cancelled = n.state == "断开中"
            if getattr(self, "templates", None) and self.templates.node is n:
                self.templates.mask()
            if n.used_stored and getattr(n.conn, "auth_failed", False) is True:
                n.skip_vault = True
                self.form.refresh_hint()
            lost = n.recover and bool(n.error) and not self.closing and not cancelled
            again = lost and n.conn.retryable and n.failures < self.policy.attempts
            self.release_tools(n)
            n.host = Host()
            n.cpu = CPU()
            n.processes.clear()
            n.process_time = None
            n.proc_error = ""
            n.conn = None
            n.state = "连接失败" if n.error else "未连接"
            n.issue = ""
            n.devices.clear()
            if again:
                n.resume.update(n.waiting)
            n.waiting.clear()
            for j in n.jobs:
                j.worker = None
                j.recovery = None
                j.candidates = None
                j.changing = None
                j.restart = None
                if not j.error:
                    j.state = "已停止"
            self.radar.sample(n)
            if again:
                n.outage.begin()
                delay = self.policy.delay(n.failures)
                n.failures += 1
                n.retry_at = time.monotonic() + delay
                n.state = "重连中"
                n.error = (
                    tr("SSH 已断开，{0} 秒后进行第 {1} / {2} 次重连。").format(
                        delay, n.failures, self.policy.attempts
                    )
                    + n.error[:160]
                )
                for j in n.resume:
                    j.state = "等待重连"
                self.log(name, n.error, n)
            else:
                if lost:
                    message = (
                        tr("连续 {0} 次重连失败").format(n.failures)
                        if n.failures >= self.policy.attempts
                        else tr("认证或配置异常，已停止重连")
                    )
                    alert(
                        self,
                        n.server.display + "  ·  " + message,
                        [n.error[:200]],
                        n,
                        status=None if n.outage.notified else SSHStatus.DISCONNECTED,
                    )
                elif n.error and not self.closing and not cancelled:
                    alert(
                        self,
                        name + tr("  ·  SSH 连接失败"),
                        [n.error[:200]],
                        n,
                        status=SSHStatus.FAILED,
                    )
                self.forget_session(n)
                self.log(name, tr("SSH 已断开"), n)
        elif kind == "error":
            if n.active and n.recover and n.conn.retryable and not self.closing:
                n.outage.begin()
                n.state = "重连中"
                self.update_connection_icon()
            n.error = v
            self.log(name, v, n)
        elif n.conn.stop.is_set():
            return
        elif kind == "connected":
            n.state = "在线"
            if not getattr(self, "web_warmed", False) and (
                self.preferences.value("terminal/used", False, type=bool)
                or self.preferences.value("train/browser") == "internal"
            ):
                self.web_warmed = True
                QTimer.singleShot(1250, self, self.warm_renderer)
            first_login = not n.recover
            if first_login:
                alert(self, name, [tr("SSH 已连接")], n, status=SSHStatus.CONNECTED)
            elif n.outage.start is not None and self.policy.recovery:
                alert(
                    self,
                    name + tr("  ·  SSH 连接已恢复"),
                    [
                        tr("中断 {0} 秒，已于 {1} 恢复。").format(
                            n.outage.duration(), time.strftime("%H:%M:%S")
                        )
                    ],
                    n,
                    status=SSHStatus.RECOVERED,
                )
            elif n.outage.start is not None:
                self.log(name, tr("SSH 已连接"), n)
            n.outage.clear()
            n.recover = True
            n.failures = 0
            if (
                first_login
                and n.archived
                and not n.used_stored
                and n.secret is not None
            ):
                self.remember_login(n)
                self.save()
            for j in n.jobs:
                if j in n.waiting or j in n.resume:
                    self.start_job(n, j)
            n.waiting.clear()
            self.training.manager.discover(n, True)
        elif kind == "instances":
            paths, items = v
            changed = False
            for j in n.jobs:
                if (
                    j.worker
                    or j.board.logdir not in paths
                    or j.board.mode != "launch"
                    or j.state == "停止中"
                ):
                    continue
                info = items.get(j.board.logdir)
                if bool(info) != bool(j.recovery) or (
                    info
                    and (info["pid"], info["birth"])
                    != (j.recovery["pid"], j.recovery["birth"])
                ):
                    j.recovery = info
                    j.state = "待恢复" if info else "已停止"
                    changed = True
            if not changed:
                return
        elif kind == "discovery_error":
            self.log(name, tr("检查后台实例失败") + ": " + v, n)
            return
        elif kind == "remote_stopped":
            task, error = v
            if task not in n.jobs:
                return
            task.error = error
            task.state = "失败" if error else "已停止"
            if error:
                self.log(name, error, n)
            else:
                task.recovery = None
            if not self.after_stop(n, task):
                self.training.manager.discover(n, True)
        elif kind == "processes":
            t, (cpu, rows, error, extra) = v
            prev = set(n.host.tracked)
            ended = n.host.update(extra, n.server.watches, t)
            if extra[2] == [list(rule) for rule in n.server.watches]:
                if ended:
                    n.history.ended.update(
                        tuple(n.server.watches[i])
                        for i, _, _ in prev - set(n.host.tracked)
                        if i < len(n.server.watches)
                    )
                n.history.sample(n.host, n.server.watches, rows, t, error)
            if ended:
                notify(self, n, Event.EXIT, tr("进程监视"), " · ".join(ended))
            self.training.check_storage(n)
            refresh_host(self, n)
            changed = not n.cpu.samples or error != n.proc_error
            n.cpu.add(t, cpu)
            current = group_processes(rows)
            n.proc_error = error
            n.process_time = t
            refresh_watch(self, n)
            if self.page == 2 and n in self.visible():
                if n in self.process_tables:
                    self.process_tables[n].refresh(current, t)
                    if self.filter:
                        changed = False
                elif n.task_page == 2 and current.keys() != n.processes.keys():
                    changed = True
            n.processes = current
            if not changed:
                return
        elif kind == "proc_error":
            if n.proc_error == v and n.host.updated is None:
                return
            n.processes.clear()
            n.process_time = None
            n.cpu = CPU()
            n.host.updated = None
            n.host.net = None
            n.host.network.append((time.time(), None, None))
            n.host.speed = (None, None)
            n.host.disks = []
            n.host.disk_complete = False
            self.training.check_storage(n)
            n.proc_error = v or tr("无法读取 CPU 和进程数据。")
            self.log(tr("进程监视"), n.proc_error, n)
            if self.page == 2 and self.filter is n and n in self.process_tables:
                self.process_tables[n].refresh({}, None)
                refresh_watch(self, n)
                return
        elif kind == "gpu_error":
            if not n.issue:
                self.log(name, v, n)
                n.devices.clear()
                self.radar.sample(n)
                n.issue = tr("GPU 数据暂不可用，稍后将重试。") + v[:180]
            else:
                return
        elif kind == "gpu":
            t, rows = v
            changed = bool(n.issue) or list(n.devices) != [r[0] for r in rows]
            n.issue = ""
            n.last = t
            devices = {}
            for row in rows:
                idx = row[0]
                d = n.devices.get(idx)
                if d is None or d.row[1] != row[1]:
                    d = Device()
                    changed = True
                d.add(t, row)
                devices[idx] = d
            n.devices = devices
            notify(
                self, n, Event.GPU, tr("GPU 资源雷达"), " · ".join(self.radar.sample(n))
            )
            self.training.limits(
                n,
                Event.VRAM,
                [
                    f"GPU {idx}"
                    for idx, d in devices.items()
                    if number(d.row[4])
                    and (number(d.row[3]) or 0) * 100 / number(d.row[4])
                    >= self.preferences.value("alerts/vram", 98, type=int)
                ],
            )
            if not changed:
                return
        if kind in ("gpu", "gpu_error", "proc_error", "processes"):
            if (
                self.page not in (0, 2, 6)
                or (self.page == 2 and n.task_page != 2)
                or n not in self.visible()
                or self.screens.currentWidget() is not self.root
            ):
                return
        if kind in ("instances", "remote_stopped") and (
            self.page != 1 or n not in self.visible()
        ):
            return
        self.dirty = True

    def port_problem(self, n, j):
        if not n.active or j not in n.jobs or j.worker or self.closing:
            return

        def apply(remote, local, forward):
            if not n.active or j.worker or j not in n.jobs:
                return
            if forward:
                j.board.mode = "forward"
            j.board.local, j.board.remote = local, remote
            self.save()
            self.start_job(n, j)

        port_dialog(self, self, n, j.board.remote, j.board.local, apply)

    def task_event(self, n, j, kind, v):
        if j not in n.jobs or not j.worker:
            return
        name = n.server.name + " / " + j.board.name
        if kind == "done":
            if (
                n.conn.transport
                and n.conn.transport.is_active()
                and not n.conn.stop.is_set()
            ):
                n.resume.discard(j)
            j.worker = None
            j.changing = None
            if j.candidates and not j.error and n.active:
                _, rows, partial = j.candidates
                j.state = (
                    "待选择"
                    if not partial and any(r.get("port") for r in rows)
                    else "待核实"
                )
                self.log(name, tr(j.state), n)
            else:
                j.candidates = None
                j.state = "失败" if j.error else "已停止"
                self.log(name, tr("任务已结束"), n)
            if self.after_stop(n, j):
                pass
            elif (
                j.error
                and "缺少 TensorBoard" in j.error
                and self.page == 1
                and not self.closing
            ):
                QTimer.singleShot(0, self, lambda: self.training.manager.diagnose(n, j))
            elif (
                j.error
                and "端口" in j.error
                and n.active
                and not self.closing
                and self.page == 1
            ):
                QTimer.singleShot(0, self, lambda: self.port_problem(n, j))
        elif kind == "candidates":
            if n.active and j.state != "停止中":
                j.candidates = (n.generation, *v)
                if self.filter is n and self.page == 1:
                    self.training.selected[n] = j
        elif kind == "external":
            from training.related_dialog import show_related

            show_related(self, n, j, v)
        elif kind == "choose":
            choices, event = v
            port, ok = QInputDialog.getItem(
                self,
                tr("已有 TensorBoard 实例"),
                name,
                [str(p) for p in choices],
                0,
                False,
            )
            event.choice = int(port) if ok else None
            event.set()
        elif kind == "rebind_failed":
            j.changing = None
            from notifications import operation_failed

            operation_failed(self, n, "TensorBoard", tr("原端口映射已保留"))
            QMessageBox.warning(self, tr("原端口映射已保留"), v)
        elif kind == "error":
            j.error = v
            self.log(name, v, n)
        elif j.worker.stop.is_set():
            return
        elif kind == "restarting":
            j.recovery = None
            j.error = j.instructions = ""
            j.state = "重启中"
            self.log(name, tr(v), n)
        elif kind == "ready":
            if j.changing:
                n.server.boards[n.jobs.index(j)] = j.board = j.changing
                j.changing = None
            j.board.last_local = j.worker.cfg.local
            j.board.last_remote = j.worker.cfg.remote
            j.state = "运行中"
            info = getattr(j.worker, "managed", None)
            j.since = time.monotonic() - (
                info.get("age", 0) if isinstance(info, dict) else 0
            )
            j.board.last_open = j.board.last_success = time.time()
            if j.worker.cfg.mode == "launch":
                j.board.good_env = j.board.env
                j.board.good_conda = j.board.conda
            if n.archived:
                self.store_profiles()
            j.instructions = guide(j.worker.cfg)
            self.log(name, tr("已就绪  ") + v, n)
        if kind == "done" and self.training.website and self.training.website.job is j:
            self.training.website.dispose()
            self.training.website = None
        if (
            self.page == 1
            and n in self.visible()
            and self.screens.currentWidget() is self.root
        ):
            self.dirty = True

    def restore_window(self):
        if self.closing:
            return
        if not self.isVisible() or self.isMinimized():
            self.showMaximized() if self.isMaximized() else self.showNormal()
            self.render()
        target = QApplication.activeModalWidget() or self
        target.raise_()
        target.activateWindow()

    def exit_app(self):
        self.exit_requested = True
        self.close()

    def closeEvent(self, event):
        if self.ops.migrating:
            event.ignore()
            return
        if (
            not self.closing
            and not self.exit_requested
            and self.timer.isActive()
            and self.isVisible()
        ):
            action = choose_close(self)
            if action != "exit":
                event.ignore()
                if action == "tray" and self.tray:
                    self.tray.park()
                elif action == "tray":
                    self.showMinimized()
                return
        if self.archive_task and self.archive_task.busy:
            event.ignore()
            self.archive_task.raise_()
            return
        if getattr(self, "mini", None):
            self.mini.timer.stop()
            self.mini.hide()
        self.exit_requested = False
        self.preferences.sync()
        if self.timer.isActive() and any(n.conn for n in self.nodes):
            event.ignore()
            if not self.closing:
                if any(
                    getattr(t, "busy", False)
                    for n in self.nodes
                    for t in n.tools.values()
                ) and not self.ask(tr("仍在传输文件，确定取消传输并退出？")):
                    return
                self.closing = True
                self.cutoff = time.monotonic() + 9
                self.centralWidget().setEnabled(False)
                self.setWindowTitle(tr("RemoteAnything  ·  正在断开所有会话…"))
                for n in self.nodes:
                    self.forget_session(n)
                    self.release_tools(n)
                    if n.conn:
                        n.conn.cancel()
        else:
            for n in self.nodes:
                self.forget_session(n)
                self.release_tools(n)
            if self.notice:
                self.notice.hide()
            if self.radar_view and self.radar_view.delay.isActive():
                self.radar_view.persist()
            from native_icon import free_icons

            free_icons(self)
            if not self.closing:
                self.closing = True
            QApplication.instance().focusChanged.disconnect(self.edits.watch)
            self.paper.dispose()
            self.ops.shutdown()
            if self.lab is not None:
                self.lab.shutdown()
            self.training.clear()
            self.watches.clear()
            self.previews.shutdown()
            self.clock.stop()
            self.timer.stop()
            self.flush_logs()
            if self.log_lock.isLocked():
                self.log_lock.unlock()
            event.accept()
            if self.tray:
                self.tray.hide()
                QApplication.instance().quit()


def _collect_gui_cycles(app):
    """Collect Python cycles on the GUI thread, where Qt wrappers can be destroyed.

    CPython otherwise runs cyclic collection on whichever thread allocates the
    next container, including a concurrent SSH reader or editor path probe.
    Reference counting and Qt's deleteLater continue to work immediately.
    """
    import gc

    if not gc.isenabled():
        return
    threshold = max(700, gc.get_threshold()[0])
    timer = QTimer(app)
    timer.setInterval(650)
    cycles = 0
    last_full = last_young = time.monotonic()

    def collect():
        nonlocal cycles, last_full, last_young
        now = time.monotonic()
        if now - last_full >= 60:
            gc.collect(2)
            last_full = last_young = now
            cycles = 0
        elif gc.get_count()[0] >= threshold or now - last_young >= 6:
            cycles += 1
            gc.collect(1 if cycles % 8 == 0 else 0)
            last_young = now

    def restore():
        timer.stop()
        gc.enable()

    timer.timeout.connect(collect)
    app.aboutToQuit.connect(restore)
    gc.disable()
    timer.start()


def gui_arguments(argv, system, engine_flags):
    # On Windows Qt WebEngine can retain one 64 KiB section per destroyed
    # renderer. Avoid GPU rasterization only, leaving compositing and WebGL
    # available. Keep explicit engine choices and child environments intact.
    if system == "win32" and "--webEngineArgs" not in argv and not engine_flags.strip():
        return [*argv, "--webEngineArgs", "--disable-gpu-rasterization"]
    return argv


def application(home=None):
    identify_app()
    from appearance import bootstrap

    backend = bootstrap(home) if home is not None else ""
    QApplication.setAttribute(Qt.AA_ShareOpenGLContexts)
    app = QApplication(
        gui_arguments(
            sys.argv, sys.platform, os.getenv("QTWEBENGINE_CHROMIUM_FLAGS", "")
        )
    )
    app.graphics_backend = backend
    _collect_gui_cycles(app)
    init_fonts()
    app.setApplicationName("RemoteAnything")
    app.setWindowIcon(QIcon(str(Path(__file__).with_name("app.ico"))))
    app.setStyle("Fusion")
    palette = app.style().standardPalette()
    palette.setColor(QPalette.Window, QColor("#F4F6FA"))
    palette.setColor(QPalette.Base, QColor("white"))
    palette.setColor(QPalette.Text, QColor(INK))
    palette.setColor(QPalette.WindowText, QColor(INK))
    palette.setColor(QPalette.ButtonText, QColor(INK))
    palette.setColor(QPalette.Highlight, QColor(BLUE))
    app.setPalette(palette)
    arrow = Path(__file__).with_name("arrow.svg").as_posix()
    app.setStyleSheet(
        CSS + f'QComboBox::down-arrow {{image:url("{arrow}"); width:16px;height:16px;}}'
    )
    return app


if __name__ == "__main__":
    qapp = application(DEFAULT_HOME)
    try:
        instance = Instance()
        if not instance.start():
            sys.exit(0)
    except OSError as exc:
        QMessageBox.warning(None, "RemoteAnything", str(exc))
        sys.exit(1)
    qapp.aboutToQuit.connect(instance.close)
    from lab.storage import startup

    try:
        HOME = startup(DEFAULT_HOME)
        DATA = HOME / "archive" / "profiles"
    except (ValueError, OSError) as exc:
        QMessageBox.warning(None, "RemoteAnything", str(exc))
        sys.exit(1)
    from appearance import protect_startup, finish_startup

    graphics_prefs = QSettings(str(DATA / "preferences.ini"), QSettings.IniFormat)
    protect_startup(graphics_prefs, qapp.graphics_backend)
    window = Window(DATA)
    set_native_icon(window)
    if Tray.isSystemTrayAvailable():
        window.tray = Tray(window)
        qapp.setQuitOnLastWindowClosed(False)
    if not window.tray or "--tray" not in sys.argv:
        window.show()
    instance.ready(window.restore_window)
    if qapp.graphics_backend:
        QTimer.singleShot(650, lambda: finish_startup(graphics_prefs))
        qapp.aboutToQuit.connect(lambda: finish_startup(graphics_prefs))
    sys.exit(qapp.exec())
