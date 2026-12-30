"""A persistent, offline-capable workspace next to server tabs."""

from __future__ import annotations

import copy
import threading
import time
import uuid

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import (
    QWidget,
    QSizePolicy,
    QInputDialog,
    QMessageBox,
    QFileDialog,
    QMenu,
    QProgressBar,
)
from i18n import tr, language
from visual import (
    BLUE,
    GRAY,
    INK,
    RED,
    FittedName,
    button,
    frame,
    label,
    layout,
    line,
    clear,
)
from training import cache
from . import archive, views, index
from .analysis import Group
from .sampling import Sampling
from .controls import combo, scroller
from .settings import size

PAGES = {
    "library": ("实验库", "layers"),
    "monitor": ("训练监控", "network"),
    "incidents": ("异常事件", "bell"),
    "evaluation": ("模型评估", "research"),
    "analysis": ("数据分析", "chart"),
    "statistics": ("指标统计", "all"),
    "archives": ("实验归档", "archive"),
}


class Workspace(QWidget):
    def __init__(self, w):
        super().__init__()
        self.w = w
        self.root = w.data_home / "tensorboard"
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Ignored)
        self.error = ""
        self.blocked = False
        try:
            self.book = views.library(self.root)
        except (OSError, ValueError, TypeError, RecursionError) as exc:
            self.error = tr(str(exc))
            self.blocked = True
            self.book = {"records": {}, "views": [], "draft": {}}
        self.section = "library"
        self.project = ""
        self.pivot_state = None
        self.evaluation_state = None
        self.view = copy.deepcopy(self.book["draft"])
        self.selected = list(self.view.get("sources", []))
        self.focus = self.selected[0] if self.selected else None
        self.stored = {}
        self.live = {}
        self.loaded = {}
        self.failed = {}
        self.busy = set()
        self.cancel = threading.Event()
        self.ready = False
        self.compact = w.preferences.value("lab/compact", False, type=bool)
        self.layout_key = None
        self.page = None
        self.revision = 0
        self.reload_key = 0
        self.signature = None
        self.stopped = False
        self.sampling = Sampling(self)
        self.monitor_run = self.selected_incident = None
        self.run_choices = {}
        self.run_focus = None
        self.last_visit = 0
        self.timer = QTimer(self)
        self.timer.setInterval(1200)
        self.timer.timeout.connect(self.tick)
        self.resize_timer = QTimer(self)
        self.resize_timer.setSingleShot(True)
        self.resize_timer.timeout.connect(self.sync)
        row = layout(self, False, gap=0)
        self.side = frame(row, "sidebar", True, (12, 14, 12, 12), 6)
        self.main = frame(row, vertical=True, pad=(20, 14, 20, 14), gap=10, stretch=1)
        self.main.parentWidget().setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Ignored)
        self.reload()

    def caption(self):
        return self.w.preferences.value("lab/caption", "") or tr("实验中心")

    def rename(self):
        name, ok = QInputDialog.getText(
            self, tr("重命名实验中心"), tr("名称（留空恢复默认）"), text=self.caption()
        )
        if ok:
            self.w.preferences.setValue("lab/caption", name.strip()[:28])
            self.w.tabs.rename_library()
            self.sidebar()

    def reload(self, chosen=None):
        if chosen:
            self.focus = chosen[0]
            self.selected = list(chosen)[: views.MAX_GROUPS]
            for k in chosen:
                self.loaded.pop(k, None)
                self.failed.pop(k, None)
        self.reload_key += 1
        self.ready = False
        self.error = tr("归档索引无效") if self.blocked else ""
        token = self.reload_key
        root = self.root

        def done(result):
            if token != self.reload_key or self.stopped:
                return
            self.stored, invalid = result
            self.ready = True
            self.revision += 1
            if invalid:
                self.error = tr("有 {0} 份归档索引损坏，已跳过。").format(invalid)
            self.sync(True)

        def fail(msg):
            self.error = tr(msg)
            self.ready = True
            self.sync(True)

        self.w.ops.submit(
            ("lab-catalog", token),
            lambda: archive.catalog(root),
            done,
            fail,
            owner=self,
        )

    def save(self):
        if self.blocked:
            QMessageBox.warning(self, tr("实验中心"), tr("归档索引无效"))
            return False
        self.book["draft"] = copy.deepcopy(self.view)
        try:
            views.persist(self.root, self.book)
            return True
        except (OSError, ValueError) as e:
            QMessageBox.warning(self, tr("保存失败"), tr(str(e)))
            return False

    def update_record(self, key, **values):
        self.book["records"].setdefault(key, {}).update(values)
        self.save()
        self.sync(True)

    def scan_live(self):
        new = {}
        for node in self.w.nodes:
            for job in node.jobs:
                if job.board.mode == "launch":
                    new["live:" + cache.key(node, job)] = (node, job)
        self.live = new

    def entries(self, archive_only=False):
        data = {}
        endpoints = {
            self.w.log_key(n): archive.display_endpoint(
                archive.endpoint(n.server.user, n.server.host, n.server.ssh)
            )
            for n in self.w.nodes
        }
        if not archive_only:
            for k, (n, j) in self.live.items():
                data[k] = dict(
                    name=j.board.name,
                    origin=n.server.name,
                    path=j.board.logdir,
                    ssh=endpoints.get(self.w.log_key(n), ""),
                    state="在线" if n.active else "离线",
                    key=k,
                    server=self.w.log_key(n),
                    created=j.board.last_open,
                )
        for k, meta in sorted(
            self.stored.items(), key=lambda a: a[1]["created"], reverse=True
        ):
            data[k] = dict(meta, state="独立快照" if "@" in k else "已归档")
        for k, meta in data.items():
            if not meta.get("ssh"):
                meta["ssh"] = endpoints.get(meta.get("server"), "")
            meta.update(self.book["records"].get(k, {}))
        return data

    def filtered(self):
        return {
            k: r
            for k, r in self.entries(self.section == "archives").items()
            if not self.project or r.get("project", "") == self.project
        }

    def group(self, key, telemetry=False):
        if key in self.live:
            n, j = self.live[key]
            src = self.w.training.pool.get(key[5:])
            from .capture import resources

            params = {}
            if src:
                for (run, t), series in src.rich.items():
                    if series and series[-1][2]["kind"] == "hparams":
                        params[run] = archive.params(series[-1][2]["payload"])
            return Group(
                key,
                self.book["records"].get(key, {}).get("name", j.board.name),
                src.points if src else {},
                params,
                resources(n) if telemetry else {},
                n.server.name,
                "live" if n.active else "offline",
                {"path": j.board.logdir, "server": self.w.log_key(n)},
            )
        group = self.loaded.get(key)
        if group:
            group.name = self.book["records"].get(key, {}).get(
                "name"
            ) or group.metadata.get("name", group.name)
        return group

    def want(self):
        if self.section == "evaluation":
            state = self.evaluation_state
            return [state.key] if state and state.key in self.live else []
        if self.section == "analysis":
            return list(self.view.get("sources", self.selected))
        if self.section in ("monitor", "incidents"):
            return [self.focus] if self.focus else []
        # Browsing the catalog is metadata-only, even for hundreds of experiments.
        # Read one local index on demand for an inspector, never all selected curves.
        if self.section in ("library", "archives") and getattr(
            self.page, "inspecting", False
        ):
            return [self.focus] if self.focus in self.stored else []
        return []

    def preload(self):
        wanted = self.want()
        if not self.isVisible() or self.w.isMinimized():
            self.w.training.lab_keys.clear()
            return
        data = self.w.training
        live = [k for k in wanted if k in self.live and self.live[k][0].active]
        data.lab_keys = {k[5:] for k in live}
        for k in live:
            n, j = self.live[k]
            if data.get(n, j) is None:
                self.failed[k] = tr("已达到监视上限，请先关闭其他日志源的提醒。")
        # Drop inactive groups before loading any additional index.
        for key in list(self.loaded):
            if key not in wanted:
                self.loaded.pop(key)
        if (
            self.section == "analysis"
            and self.view.get("metrics")
            and not self.view.get("building")
        ):
            groups = views.materialize(self.view, self.groups())
            steps = tuple(
                s
                for s in (views.finish_step(self.view, groups), self.view.get("xstep"))
                if s is not None
            )
        else:
            steps = ()
        for k in wanted:
            if not k or k not in self.stored or k in self.busy or k in self.failed:
                continue
            obj = self.loaded.get(k)
            if obj and (
                (
                    self.section not in ("monitor", "incidents")
                    or obj.metadata.get("run_loaded")
                )
                and (
                    not obj.metadata.get("sampled")
                    or all(s in obj.metadata.get("exact", ()) for s in steps)
                )
            ):
                continue
            if len(self.busy) >= 2:
                break
            self.load(k, steps)

    def load(self, key, steps):
        token = self.reload_key
        root = self.root
        cancel = self.cancel
        with_runs = self.section in ("monitor", "incidents")
        budget = 30000 if self.section == "analysis" else 20000

        def work():
            return index.read(
                archive.version(root, key),
                key,
                cancel,
                budget,
                steps=steps,
                observations=with_runs,
            )

        def complete(g, msg=""):
            self.busy.discard(key)
            if self.stopped or cancel.is_set():
                return
            if token != self.reload_key:
                self.preload()
                return
            if g:
                if key in self.want():
                    self.loaded[key] = g
                    g.metadata["exact"] = steps
                    g.metadata["run_loaded"] = with_runs
            else:
                self.failed[key] = tr(msg)
            self.preload()
            self.update_content()

        self.busy.add(key)
        if not self.w.ops.submit(
            ("lab-read", key),
            work,
            complete,
            lambda msg: complete(None, msg),
            owner=self,
        ):
            self.busy.discard(key)

    def groups(self):
        return {
            k: g
            for k in self.view.get("sources", [])
            if (g := self.group(k)) is not None
        }

    def showEvent(self, event):
        super().showEvent(event)
        self.timer.start()
        self.tick()

    def hideEvent(self, event):
        super().hideEvent(event)
        self.timer.stop()
        self.w.training.lab_keys.clear()
        self.last_visit = time.monotonic()
        QTimer.singleShot(30000, self, self.evict)

    def evict(self):
        if not self.isVisible() and time.monotonic() - self.last_visit >= 29:
            self.loaded.clear()
            if hasattr(self.page, "retire"):
                self.page.retire()
            if self.pivot_state:
                self.pivot_state.evict()
            if self.evaluation_state:
                self.evaluation_state.evict()
            clear(self.main)
            self.page = None
            self.layout_key = None

    def shutdown(self):
        self.stopped = True
        if hasattr(self.page, "retire"):
            self.page.retire()
        self.pivot_state = None
        self.evaluation_state = None
        self.sampling.close()
        self.cancel.set()
        self.timer.stop()
        self.resize_timer.stop()
        self.w.training.lab_keys.clear()
        self.loaded.clear()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.resize_timer.start(110)

    def tick(self):
        if not self.isVisible() or self.stopped:
            return
        self.sync()
        if self.w.isMinimized():
            return
        stamp = tuple(
            (k, s.timestamp, s.failure, len(s.points), id(s.points))
            for k, s in self.w.training.pool.items()
            if k in self.w.training.lab_keys
        )
        if stamp != self.signature or self.section in ("monitor", "incidents"):
            self.signature = stamp
            self.update_content()

    def update_content(self):
        if self.page and self.isVisible() and not self.stopped:
            self.page.refresh()

    def navigate(self, section=None, keys=None):
        if section == "analysis" and self.view.get("sources"):
            self.project = ""
        if section:
            self.section = section
        if keys:
            self.focus = keys[0]
            self.selected = list(keys)[: views.MAX_GROUPS]
            self.project = ""
        self.sync(True)

    def sync(self, force=False):
        if self.stopped:
            return
        self.scan_live()
        if self.section in ("library", "archives", "monitor", "incidents"):
            available = self.filtered()
            if self.focus not in available:
                self.focus = next(iter(available), None)
        if self.run_focus != self.focus:
            self.run_focus = self.focus
            self.monitor_run = self.run_choices.get(self.focus)
            self.selected_incident = None
        stamp = (
            self.section,
            self.project,
            self.compact,
            self.width() < 1100,
            self.width() < 950,
            self.height() < 680,
            self.section == "evaluation"
            and (
                self.width() < (1030 if language() == "en" else 875),
                self.width() >= (1270 if language() == "en" else 1110),
            ),
            language(),
            self.w.theme,
            self.revision,
            tuple(
                (k, n.server.name, j.board.name, n.active)
                for k, (n, j) in self.live.items()
            ),
        )
        if stamp != self.layout_key or force:
            self.layout_key = stamp
            self.sidebar()
            self.render()
        self.preload()

    def toggle(self):
        self.compact = not self.compact
        self.w.preferences.setValue("lab/compact", self.compact)
        self.sync(True)

    def sidebar(self):
        from preferences import settings

        box = self.side
        if getattr(self, "bell", None) in self.w.notice.buttons:
            self.w.notice.buttons.remove(self.bell)
            self.bell = None
        clear(box)
        compact = self.compact or self.width() < 950
        box.parentWidget().setFixedWidth(
            60 if compact else (190 if self.width() < 1150 else 205)
        )
        box.setContentsMargins(8 if compact else 12, 12, 8 if compact else 12, 9)
        if not compact:
            row = frame(box)
            FittedName(label(row, "", 16, INK, 700, 1), self.caption())
            button(row, "", self.rename, "icon", "edit", tr("重命名实验中心"))
            projects = sorted(
                {
                    v["project"]
                    for v in self.book["records"].values()
                    if v.get("project")
                }
            )
            combo(
                box,
                [("", tr("全部项目"))] + [(p, p) for p in projects],
                self.project,
                self.set_project,
                name="项目",
                stretch=0,
            )
        for page, (title, glyph) in PAGES.items():
            caption = (
                "Evaluation"
                if page == "evaluation" and language() == "en"
                else tr(title)
            )
            b = button(
                box,
                "" if compact else "  " + caption,
                lambda p=page: self.navigate(p),
                "selected" if self.section == page else "nav",
                glyph,
                tr(title),
            )
            if compact:
                b.setStyleSheet("padding:0; text-align:center;")
        line(box)
        if compact:
            box.addStretch()
        else:
            row = frame(box)
            label(row, tr("已保存视图"), 12, GRAY, 600, 1)
            button(row, "", self.create_view, "icon", "add", tr("新建视图"))
            scroll, rows = scroller(box)
            scroll.setMinimumHeight(38)
            rows.setSpacing(2)
            for v in self.book["views"]:
                active = self.section == "analysis" and v["id"] == self.view.get("id")
                btn = button(
                    rows,
                    "",
                    lambda v=v: self.open_view(v),
                    "picked" if active else "server",
                    "chart",
                    v["name"],
                    BLUE if active else GRAY,
                )
                btn.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
                FittedName(btn, v["name"])
            if not self.book["views"]:
                button(rows, tr("新建视图"), self.create_view, "link", "add")
            if self.book.get("tables"):
                line(rows)
                label(rows, tr("已保存的统计表"), 12, GRAY, 600)
                current = (
                    self.pivot_state.plan
                    if self.pivot_state and self.section == "statistics"
                    else None
                )
                for item in self.book["tables"]:
                    active = current and current.id == item["id"]
                    btn = button(
                        rows,
                        "",
                        lambda v=item: self.open_table(v),
                        "picked" if active else "server",
                        "all",
                        item["name"],
                        BLUE if active else GRAY,
                    )
                    btn.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
                    FittedName(btn, item["name"])
        quota = (
            max(1, self.w.preferences.value("lab/quota", 100, type=int)) * archive.GiB
        )
        used = sum(a.get("size", 0) for a in self.stored.values())
        if not compact:
            line(box)
            button(
                box,
                tr("本地存储"),
                lambda: settings(self.w, "存储管理"),
                "link",
                "archive",
            )
            bar = QProgressBar()
            bar.setFixedHeight(5)
            bar.setTextVisible(False)
            bar.setRange(0, 1000)
            bar.setValue(min(1000, int(1000 * used / quota)))
            box.addWidget(bar)
            label(box, size(used) + " / " + size(quota), 11, GRAY)
        foot = frame(box, gap=1)
        button(
            foot,
            "",
            lambda: settings(self.w, "存储管理"),
            "icon",
            "settings",
            tr("存储管理"),
        )
        if not compact:
            self.bell = self.w.notice.attach(foot)
            foot.addStretch()
            button(foot, "", self.toggle, "icon", "collapse", tr("收起侧边栏"))
        elif self.width() >= 950:
            button(box, "", self.toggle, "icon", "expand", tr("展开侧边栏"))

    def set_project(self, value):
        self.project = value
        self.pivot_state = None
        self.evaluation_state = None
        self.selected = []
        self.navigate("library")

    def render(self):
        from preferences import manual

        if hasattr(self.page, "retire"):
            self.page.retire()
        if self.evaluation_state and self.section != "evaluation":
            self.evaluation_state.evict()
        clear(self.main)
        self.main.setContentsMargins(
            *(
                (13, 9, 13, 9)
                if self.width() < 1100 or self.height() < 680
                else (21, 15, 21, 15)
            )
        )
        header = frame(self.main, gap=7)
        label(header, tr(PAGES[self.section][0]), 21, INK, 700)
        button(
            header,
            "",
            lambda: manual("experiments#" + self.section),
            "icon",
            "help",
            tr("本页帮助"),
        )
        if self.error:
            label(self.main, self.error, 12, RED, wrap=True)
        if self.section == "evaluation":
            from .evaluation.page import Page

            page = Page(self)
        elif self.section == "statistics":
            from .pivot.page import Page

            page = Page(self)
        elif self.section == "analysis":
            from .comparison import Comparison

            page = Comparison(self)
        elif self.section == "monitor":
            from .monitor import Monitor

            page = Monitor(self)
        elif self.section == "incidents":
            from .incidents import Incidents

            page = Incidents(self)
        else:
            from .library import Library

            page = Library(self)
        self.page = page
        self.main.addWidget(page, 1)
        page.buttons(header)
        page.refresh()

    def start_evaluation(self, key):
        from .evaluation.page import State

        if not self.evaluation_state:
            self.evaluation_state = State()
        self.evaluation_state.select(key, self.run_choices.get(key, ""))
        self.navigate("evaluation", [key])

    def start_statistics(self, keys=None):
        from .pivot.page import State

        self.pivot_state = State([k for k in (keys or []) if k in self.stored])
        self.navigate("statistics")

    def open_table(self, table):
        from .pivot.model import Plan

        plan = Plan.parse(table)
        if self.section != "statistics":
            self.navigate("statistics")
        self.page.open_plan(plan)

    def create_view(self, keys=None):
        if not keys:
            from .editor import Groups

            d = Groups(self, self.entries(), self.selected)
            try:
                if not d.exec():
                    return
                keys = d.keys
            finally:
                d.deleteLater()
        self.selected = list(keys)[: views.MAX_GROUPS]
        self.view = {"sources": self.selected.copy(), "building": True}
        self.navigate("analysis")

    def open_view(self, view):
        self.view = copy.deepcopy(view)
        self.selected = list(self.view["sources"])
        self.navigate("analysis")

    def save_view(self, as_new=False):
        if not self.view.get("metrics"):
            return
        view = copy.deepcopy(self.view)
        current = next(
            (x for x in self.book["views"] if x["id"] == view.get("id")), None
        )
        if current is None or as_new:
            if len(self.book["views"]) >= views.MAX_VIEWS:
                QMessageBox.information(
                    self, tr("保存视图"), tr("已达到视图上限，请先移除旧视图。")
                )
                return
            view["id"] = uuid.uuid4().hex
        initial = view["name"] or tr("指标组 {0}").format(len(self.book["views"]) + 1)
        title, ok = QInputDialog.getText(
            self, tr("保存视图"), tr("视图名称"), text=initial
        )
        if ok and title.strip():
            view["name"] = title.strip()[:72]
            view["updated"] = time.time()
            self.book["views"] = [view] + [
                v for v in self.book["views"] if v["id"] != view["id"]
            ]
            self.view = copy.deepcopy(view)
            if self.save():
                self.sync(True)

    def delete_view(self):
        if self.view.get("id") and self.w.ask(tr("删除此视图？实验和归档文件会保留。")):
            self.book["views"] = [
                v for v in self.book["views"] if v["id"] != self.view["id"]
            ]
            self.view = {}
            self.save()
            self.navigate("analysis")

    def view_menu(self, anchor):
        menu = QMenu(self)
        menu.addAction(tr("另存为新视图"), lambda: self.save_view(True)).setEnabled(
            bool(self.view.get("metrics"))
        )
        menu.addAction(tr("删除视图"), self.delete_view).setEnabled(
            bool(self.view.get("id"))
        )
        menu.exec(anchor.mapToGlobal(anchor.rect().bottomLeft()))
        menu.deleteLater()

    def open_board(self, key):
        if key not in self.live:
            self.focus = key
            self.navigate("monitor")
            return
        n, j = self.live[key]
        self.w.activate(n, 1)
        self.w.training.manager.locate(n, j)
        if j.state == "运行中":
            self.w.training.select(n, j)

    def archive_jobs(self, keys=None):
        from .editor import Groups

        if not keys:
            entries = {
                k: v
                for k, v in self.entries().items()
                if k in self.live and self.live[k][0].active
            }
            if not entries:
                QMessageBox.information(
                    self, tr("实验归档"), tr("请先连接服务器并选择日志目录。")
                )
                return
            d = Groups(
                self,
                entries,
                [k for k in self.selected if k in entries],
                "从服务器归档",
            )
            try:
                if not d.exec():
                    return
                keys = d.keys
            finally:
                d.deleteLater()
        self.w.archive_experiments([self.live[k] for k in keys if k in self.live])

    def import_local(self, path=""):
        from .capture import archive_experiments

        path = path or QFileDialog.getExistingDirectory(
            self, tr("导入 TensorBoard 日志目录")
        )
        if path:
            archive_experiments(self.w, local=path)
