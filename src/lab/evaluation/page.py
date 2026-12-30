"""Single-model evaluation workspace. Event and file IO runs in the shared job pool."""

from __future__ import annotations

from bisect import bisect_left
from copy import deepcopy
from dataclasses import dataclass, field
from pathlib import Path
import threading
import uuid

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QDialog,
    QFileDialog,
    QInputDialog,
    QLineEdit,
    QMenu,
    QMessageBox,
    QSizePolicy,
    QWidget,
)
from i18n import tr, language
from visual import (
    BLUE,
    GRAY,
    INK,
    TEAL,
    RED,
    button,
    frame,
    label,
    layout,
    line,
    clear,
    FittedName,
    tone,
)
from .. import archive
from ..controls import combo, scroller, choice
from .editor import Editor, ImportDialog, execute, fit
from .model import (
    Column,
    Report,
    View,
    default_report,
    load_templates,
    save_templates,
    raw,
)
from .sources import read_index, archive_runs, from_points, load_file, parse_table
from .widgets import StepTable, Trace, Grid, Partition

LOCAL = ":import"
DEMO = ":example"


@dataclass
class State:
    key: str = ""
    run: str = ""
    external: list = field(default_factory=list)
    names: list = field(default_factory=list)
    view: View | None = None
    step: int | None = None
    path: int = 0
    follow: bool = True
    first: int = 0
    last: int = 2**63 - 1
    draft: Report | None = None
    stamp: object = None
    layout_key: tuple = ()
    notes: str = ""
    scroll: int = 0
    compact: bool = False

    def evict(self):
        self.view = None
        self.stamp = None

    def select(self, key, run=""):
        self.evict()
        self.key = key
        self.run = run
        self.names = []
        self.path = 0
        self.step = None
        self.follow = True
        self.first = 0
        self.last = 2**63 - 1
        self.notes = ""
        self.scroll = 0
        self.layout_key = ()
        self.draft = None


def display_run(run):
    return tr("根目录") if run == "." else run


def prepare(data, plan):
    notice = ""
    if plan and not plan.needed().issubset(data.lines):
        plan = None
        notice = tr("当前运行缺少原布局中的部分指标，已按可用字段生成布局。")
    v = View(data, plan or default_report(data))
    for col in [
        *v.summary(),
        *(c for g in v.report.groups if g.trend for c in g.columns),
    ]:
        v.trace(col)
    return v, notice


class Detail(QDialog):
    def __init__(self, owner, view, col, step):
        super().__init__(owner)
        self.setWindowTitle(tr("指标详情"))
        self.owner, self.view, self.col = owner, view, col
        root = layout(self, True, 13, 10)
        self.body = frame(root, "card", True, 15, 8, 1)
        FittedName(label(self.body, "", 17, INK, 650), col.name)
        self.value = label(self.body, "", 21, TEAL, 700, wrap=True)
        cols = [col]
        if col.base:
            cols = [
                Column(col.tag, tr("分子")),
                Column(col.base, tr("分母")),
                Column(col.tag, tr("比例"), col.base, "percent"),
            ]
        src = view.data
        for name, caption in [
            (tr("分子") if col.base else "Tag", col.tag),
            (tr("分母"), col.base),
            (
                tr("来源"),
                "  ·  ".join(
                    x
                    for x in (src.name, display_run(src.run), src.scope, src.origin)
                    if x
                ),
            ),
        ]:
            if not caption:
                continue
            row = frame(self.body)
            label(row, name, 12, GRAY).setMinimumWidth(65)
            entry = QLineEdit(caption)
            entry.setReadOnly(True)
            entry.setCursorPosition(0)
            entry.setAccessibleName(name)
            row.addWidget(entry, 1)
        line(self.body)
        self.graph = Trace(view, col, step, 0)
        self.graph.picked.connect(self.pick)
        self.body.addWidget(self.graph)
        self.table = StepTable(view, cols, step, rows=5, compact=True, details=True)
        self.table.picked.connect(self.pick)
        self.body.addWidget(self.table)
        self.body.addStretch()
        footer = frame(root)
        label(
            footer,
            tr("按 Step 精确对齐。缺失读数和零分母显示为 —。"),
            12,
            GRAY,
            stretch=1,
            wrap=True,
        )
        button(footer, tr("返回报告"), self.accept, "primary")
        self.pick(step)
        fit(self, 730, 668)

    def pick(self, step):
        self.owner.pick(step)
        c = self.col
        a, b = self.view.counts(c, step)
        caption = self.view.display(c, step)
        if c.base:
            n = self.view.number(c, step)
            caption = f"{n:.2f}%" if n is not None else "—"
            caption += "    ·    " + raw(a) + " / " + raw(b)
        self.value.setText(f"Step {step:,}     {caption}")
        self.table.pick(step)
        self.graph.pick(step)


class Page(QWidget):
    def __init__(self, lab):
        super().__init__()
        self.lab = lab
        if not lab.evaluation_state:
            lab.evaluation_state = State()
        self.state = lab.evaluation_state
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Ignored)
        self.entries = lab.filtered()
        self.dead = False
        self.token = None
        self.export_task = None
        self.watchers = []
        self.labels = []
        self.steps = []
        self.busy = False
        self.started = False
        self.in_dialog = False
        self.wide = lab.width() >= 1110 and (language() != "en" or lab.width() >= 1270)
        self.narrow = lab.width() < 875 or language() == "en" and lab.width() < 1030
        self.wrap = layout(self, True, 0, 9)
        self.source = frame(self.wrap, "card", True, (11, 9, 11, 9), 7)
        self.message = label(self.wrap, "", 12, GRAY, wrap=True)
        self.message.hide()
        self.scroll, self.body = scroller(self.wrap)
        self.scroll.setObjectName("evaluationScroll")
        self.scroll.setStyleSheet(
            "QScrollArea#evaluationScroll{background:transparent;border:none;}"
        )
        self.scroll.viewport().setAutoFillBackground(False)
        self.position = None
        self.shortcuts = []
        for key, d in ((Qt.Key_Left, -1), (Qt.Key_Right, 1)):
            shortcut = QShortcut(QKeySequence(key), self)
            shortcut.setContext(Qt.WidgetWithChildrenShortcut)
            shortcut.activated.connect(lambda diff=d: self.advance(diff))
            self.shortcuts.append(shortcut)

    def buttons(self, head):
        head.addStretch()
        self.import_btn = button(
            head,
            tr("导入") if not self.narrow else "",
            self.import_actions,
            "" if not self.narrow else "icon",
            "folder",
            tr("导入"),
        )
        self.templates = button(
            head,
            tr("报告模板") if not self.narrow else "",
            self.templates_menu,
            "" if not self.narrow else "icon",
            "layers",
            tr("报告模板"),
        )
        self.export = button(
            head,
            tr("导出") if not self.narrow else "",
            self.export_menu,
            "" if not self.narrow else "icon",
            "save",
            tr("导出"),
        )
        self.editor = button(head, tr("组装指标"), self.edit, "primary", "controls")
        self.enable()

    def enable(self):
        active = bool(self.state.view) and not self.busy
        self.editor.setEnabled(active)
        self.export.setEnabled(active and not self.export_task)
        self.templates.setEnabled(active)

    def notify(self, txt="", bad=False):
        self.message.setStyleSheet("font-size:12px;color:" + tone(RED if bad else GRAY))
        self.message.setText(tr(txt))
        self.message.setVisible(bool(txt))

    def retire(self):
        if self.dead:
            return
        self.dead = True
        if self.token:
            self.token.set()
        if self.export_task:
            self.export_task.set()
        self.state.scroll = self.scroll.verticalScrollBar().value()
        self.watchers.clear()
        self.steps.clear()

    def submit(self, fn, done, *, background=False):
        if self.dead:
            return
        if self.token:
            self.token.set()
        self.token = token = threading.Event()
        self.busy = True
        if not background:
            self.enable()
            self.notify("正在读取实验数据…")

        def finish(callback, result):
            if self.dead or token.is_set():
                return
            self.busy = False
            self.enable()
            callback(result)

        accepted = self.lab.w.ops.submit(
            ("evaluation", uuid.uuid4().hex),
            lambda: fn(token),
            lambda value: finish(done, value),
            lambda msg: finish(self.failed, msg),
            owner=self,
        )
        if not accepted:
            finish(self.failed, "请稍后重试")

    def failed(self, msg):
        self.notify(msg, True)
        if not self.state.view:
            self.empty()

    def available(self):
        results = []
        if self.state.external:
            results.append(
                (LOCAL, tr("导入数据") + " · " + self.state.external[0].name)
            )
        for k, rec in self.entries.items():
            title = rec.get("name") or rec.get("path") or k
            source = rec.get("origin") or tr("本地导入")
            results.append(
                (k, title + "   ·   " + source + "   /   " + tr(rec["state"]))
            )
        results.append((DEMO, tr("示例数据") + " · " + tr("购物任务")))
        return results

    def toolbar(self):
        s = self.state
        clear(self.source)
        row = frame(self.source, gap=6)
        choices = self.available()
        self.keys = combo(row, choices, s.key, self.choose, name="选择实验", stretch=4)
        sources = [(r, self.run_title(r)) for r in s.names]
        self.runs = combo(
            row,
            sources or [("", tr("选择运行"))],
            s.run,
            self.choose_run,
            name="选择运行",
            stretch=3,
        )
        self.runs.setEnabled(bool(sources))
        if not self.narrow:
            self.stats = label(row, "", 12, GRAY, stretch=2)
        else:
            self.stats = None
        self.reload = button(row, "", self.reread, "icon", "refresh", tr("刷新"))
        self.options = button(row, "", self.source_menu, "icon", "more", tr("数据来源"))
        self.update_stats()

    def run_title(self, code):
        if self.state.key == DEMO:
            return tr("固定验证集") + " · " + tr("模拟数据")
        if self.state.key == LOCAL and code.isdigit():
            d = self.state.external[int(code)]
            return " / ".join(x for x in [d.name, display_run(d.run), d.scope] if x)
        return display_run(code)

    def update_stats(self):
        v = self.state.view
        if not v or not getattr(self, "stats", None):
            return
        self.stats.setText(
            tr("{0} 个检查点 · {1} 项指标").format(len(v.steps), len(v.data.lines))
        )

    def refresh(self):
        if self.dead:
            return
        s = self.state
        if not self.started:
            self.started = True
            if s.key not in dict(self.available()):
                s.select(
                    self.lab.focus
                    if self.lab.focus in self.entries
                    else next(
                        (k for k in self.entries if k in self.lab.stored),
                        next(iter(self.entries), DEMO),
                    )
                )
            self.toolbar()
            if s.view and s.key != LOCAL and s.key in self.lab.stored:
                if s.stamp != self.lab.reload_key:
                    s.evict()
            if s.view:
                self.build()
                self.notify(s.notes)
            else:
                self.reread()
            return
        if self.busy or self.in_dialog or self.export_task:
            return
        if s.key in self.lab.live:
            src = self.lab.w.training.pool.get(s.key[5:])
            if src and (src.timestamp, src.failure, id(src.points)) != s.stamp:
                self.live(src)

    def choose(self, key):
        if not key or self.dead:
            return
        if key == self.state.key and key != LOCAL and self.state.view:
            return
        self.state.select(key, self.lab.run_choices.get(key, ""))
        if key in self.entries:
            self.lab.focus = key
        self.toolbar()
        self.reread()
        self.lab.preload()

    def choose_run(self, run):
        if run == self.state.run or not run:
            return
        s = self.state
        s.run = run
        s.step = None
        s.follow = True
        s.scroll = 0
        s.path = 0
        s.evict()
        if s.key != LOCAL:
            self.lab.run_choices[s.key] = run
        self.reread()

    def reset_body(self):
        self.watchers.clear()
        self.steps.clear()
        self.labels.clear()
        self.position = None
        clear(self.body)

    def empty(self):
        self.reset_body()
        box = frame(self.body, "card", True, 18, 11)
        label(box, tr("从一次运行生成评估报告"), 18, INK, 650)
        label(
            box,
            tr("选择一个实验和一次运行，或导入本地评估结果。每一行对应一个检查点。"),
            13,
            GRAY,
            wrap=True,
        )
        tools = frame(box)
        button(tools, tr("导入评估日志"), self.import_file, "primary", "folder")
        button(tools, tr("粘贴表格"), self.paste, "", "copy")
        tools.addStretch()
        line(box)
        for title, desc in [
            ("选择数据", "支持归档、在线标量、CSV、TSV、JSON 和 JSONL。"),
            ("组装指标", "按能力分组，设置顺序、显示名称和计算口径。"),
            ("保存模板", "使用同一套布局查看下一次运行的数据。"),
        ]:
            row = frame(box)
            label(row, tr(title), 13, BLUE, 650)
            label(row, tr(desc), 13, GRAY, stretch=1, wrap=True)
        self.enable()

    def reread(self):
        if self.dead:
            return
        if self.token:
            self.token.set()
        self.busy = False
        self.notify()
        s = self.state
        if not s.view:
            self.reset_body()
        self.enable()
        if s.key == DEMO:
            from .example import example

            data, plan = example()
            s.run = data.run
            s.names = [data.run]
            self.toolbar()
            self.ready(prepare(data, s.draft or plan))
        elif s.key == LOCAL and s.external:
            s.names = [str(i) for i in range(len(s.external))]
            if s.run not in s.names:
                s.run = "0"
            self.toolbar()
            from .sources import in_range

            data = s.external[int(s.run)]
            plan = s.draft
            first, last = s.first, s.last
            self.submit(
                lambda cancel: prepare(in_range(data, first, last, cancel), plan),
                self.ready,
            )
        elif s.key in self.lab.stored:
            root = self.lab.root
            key = s.key
            name = self.entries[key]["name"]
            run = s.run
            first, last = s.first, s.last
            plan = s.draft
            revision = self.lab.reload_key

            def read(token):
                folder = archive.version(root, key)
                names = archive_runs(folder, token)
                r = run if run in names else names[0]
                meta = archive.manifest(folder)
                note = (
                    tr("归档有读取提示，请核对原始日志") if meta.get("warnings") else ""
                )
                d = read_index(
                    folder,
                    r,
                    name,
                    meta.get("origin") or tr("本地归档"),
                    token,
                    first,
                    last,
                    note,
                )
                if archive.version(root, key) != folder:
                    raise ValueError("归档已更新，请刷新")
                return names, r, prepare(d, plan)

            def done(result):
                s.names, s.run, pair = result
                s.stamp = revision
                self.toolbar()
                self.ready(pair)

            self.submit(read, done)
        elif s.key in self.lab.live:
            self.live(self.lab.w.training.pool.get(s.key[5:]))
        else:
            self.empty()

    def live(self, src):
        s = self.state
        if src:
            s.stamp = (src.timestamp, src.failure, id(src.points))
        if not src or not src.points:
            if s.view:
                s.evict()
            self.empty()
            self.notify(
                (src and src.failure)
                or tr("等待 TensorBoard 标量。也可以选择已归档的运行。"),
                bool(src and src.failure),
            )
            return
        names = sorted({k[0] for k in src.points})
        if s.run not in names:
            s.run = names[0]
        if s.names != names:
            s.names = names
            self.toolbar()
        run = s.run
        points = {
            key: tuple(series) for key, series in src.points.items() if key[0] == run
        }
        key = self.entries[s.key]
        name = key["name"]
        origin = key.get("origin", tr("在线"))
        first, last = s.first, s.last
        plan = s.draft
        note = tr("当前为看板已保留的采样点。完整记录请读取归档。")
        if src.failure:
            note = tr("连接中断，显示最近一次读取的记录。")
        self.submit(
            lambda token: prepare(
                from_points(points, run, name, origin, token, first, last, note), plan
            ),
            self.ready,
            background=bool(s.view),
        )

    def ready(self, pair):
        s = self.state
        new, notice = pair
        if s.view:
            s.scroll = self.scroll.verticalScrollBar().value()
        s.view = new
        s.draft = new.report
        if s.follow or s.step not in new.steps:
            s.step = new.steps[-1]
            s.follow = True
        if s.path >= len(new.report.summary.paths):
            s.path = 0
        if s.path < 0 and not new.report.summary.picks:
            s.path = 0
        s.notes = "  ·  ".join(x for x in [new.data.note, notice] if x)
        self.notify(s.notes)
        self.build()

    def set_report(self, report, reset=False):
        s = self.state
        if not s.view:
            return
        if reset:
            s.path = 0
        data = s.view.data
        self.submit(lambda _: prepare(data, report), self.ready)

    def import_actions(self):
        m = QMenu(self)
        m.addAction(tr("导入评估日志"), self.import_file)
        m.addAction(tr("粘贴表格"), self.paste)
        m.addAction(tr("导入 TensorBoard 日志目录"), lambda: self.lab.import_local())
        m.exec(self.import_btn.mapToGlobal(self.import_btn.rect().bottomLeft()))
        m.deleteLater()

    def import_file(self):
        path = QFileDialog.getOpenFileName(
            self,
            tr("导入评估日志"),
            "",
            "CSV / TSV / JSON / JSONL (*.csv *.tsv *.json *.jsonl *.ndjson *.log *.txt)",
        )[0]
        if path:
            self.submit(lambda token: load_file(path, token), self.imported)

    def paste(self):
        args = execute(ImportDialog(self))
        if args:
            self.submit(
                lambda token: parse_table(*args, origin=tr("粘贴表格"), cancel=token),
                self.imported,
            )

    def imported(self, datasets):
        self.state.external = datasets
        self.choose(LOCAL)

    def source_menu(self):
        s = self.state
        m = QMenu(self)
        if s.key in self.entries or s.key == LOCAL:
            m.addAction(tr("设置 Step 范围"), self.range_dialog)
            m.addAction(tr("全部检查点"), lambda: self.set_range(0, 2**63 - 1))
        if s.view:
            m.addAction(tr("数据口径"), self.explain)
            m.addAction(tr("跟随最新检查点"), lambda: self.pick(s.view.steps[-1]))
        if s.external:
            m.addAction(tr("移除临时数据"), self.clear_import)
        m.exec(self.options.mapToGlobal(self.options.rect().bottomRight()))
        m.deleteLater()

    def clear_import(self):
        self.state.external = []
        if self.state.key == LOCAL:
            self.state.select(next(iter(self.entries), DEMO))
            self.toolbar()
            self.reread()
            self.lab.preload()
        else:
            self.toolbar()

    def range_dialog(self):
        s = self.state
        last = "" if s.last == 2**63 - 1 else str(s.last)
        value, ok = QInputDialog.getText(
            self,
            tr("设置 Step 范围"),
            tr("起始 Step - 结束 Step，结束可留空"),
            text=f"{s.first} - {last}",
        )
        if not ok:
            return
        from .sources import step_value

        try:
            a, b = value.strip().split("-", 1)
            start = step_value(a.strip() or "0")
            end = step_value(b.strip() or str(2**63 - 1))
            if start > end:
                raise ValueError
        except ValueError:
            self.notify("请填写有效的 Step 范围", True)
            return
        self.set_range(start, end)

    def set_range(self, start, end):
        self.state.first = start
        self.state.last = end
        self.state.evict()
        self.reread()

    def explain(self):
        v = self.state.view
        info = [
            v.data.name,
            display_run(v.data.run),
            v.data.scope,
            v.data.origin,
            tr("按 Step 精确对齐。缺失读数和零分母显示为 —。"),
            tr("比率按原始计数计算。仅在最终成功属于达到条件的任务时使用拆解。"),
        ]
        for route in v.report.summary.paths:
            info.append(
                route.name
                + " · "
                + route.total
                + " → "
                + route.stage
                + " → "
                + route.success
            )
        msg = QMessageBox(self)
        msg.setWindowTitle(tr("数据口径"))
        msg.setTextFormat(Qt.PlainText)
        msg.setText("\n".join(x for x in info if x))
        msg.exec()
        msg.deleteLater()

    def watch(self, widget):
        self.watchers.append(widget)
        if hasattr(widget, "picked"):
            widget.picked.connect(self.pick)
        if hasattr(widget, "inspect"):
            widget.inspect.connect(self.inspect)
        return widget

    def build(self):
        s = self.state
        v = s.view
        self.reset_body()
        if not v:
            return
        self.enable()
        self.update_stats()
        panel = frame(self.body, "card", True, (13, 10, 13, 10), 6)
        bar = frame(panel, gap=6)
        split = bool(v.report.summary.paths) and s.path >= 0
        label(bar, tr("成功率拆解" if split else "核心指标"), 15, INK, 700)
        button(bar, "", self.explain, "icon", "help", tr("数据口径"))
        if v.report.summary.paths:
            opts = [(i, p.name) for i, p in enumerate(v.report.summary.paths)]
            if v.report.summary.picks:
                opts.append((-1, tr("核心指标")))
            combo(
                bar,
                opts,
                s.path,
                self.switch_path,
                name="拆解方式",
                width=140,
                stretch=0,
            )
        bar.addStretch()
        if self.narrow and (len(v.steps) > 5 or language() == "en"):
            bar = frame(panel, gap=6)
        if len(v.steps) <= 5:
            for step in v.steps:
                b = choice(
                    bar, f"Step {step:,}", lambda t=step: self.pick(t), step == s.step
                )
                self.steps.append((step, b))
        else:
            button(
                bar, "", lambda: self.advance(-1), "icon", "left", tr("上一个检查点")
            )
            self.position = QLineEdit(str(s.step))
            self.position.setAccessibleName(tr("跳转至 Step"))
            self.position.setAlignment(Qt.AlignCenter)
            self.position.setFixedWidth(116)
            self.position.setMaxLength(22)
            self.position.returnPressed.connect(self.jump)
            label(bar, "Step", 12, GRAY)
            bar.addWidget(self.position)
            button(
                bar, "", lambda: self.advance(1), "icon", "right", tr("下一个检查点")
            )
            self.latest = choice(
                bar, tr("最新"), lambda: self.pick(v.steps[-1]), s.follow
            )
        row = frame(panel, gap=6)
        tiles = [
            self.watch(Trace(v, c, s.step, i, True))
            for i, c in enumerate(v.summary(s.path))
        ]
        if split:
            for i, t in enumerate(tiles):
                if i:
                    label(row, "≈" if i == 1 else "×", 18, GRAY)
                row.addWidget(t, 1)
        else:
            row.addWidget(Grid(tiles, True), 1)
        if split:
            target = row if self.wide else frame(panel)
            target.addWidget(self.watch(Partition(v, s.step, s.path)), 1)
        for i, g in enumerate(v.report.groups):
            area = frame(self.body, "card", True, (13, 9, 13, 10), 8)
            title = frame(area, gap=5)
            FittedName(label(title, "", 15, INK, 700, 1), g.title)
            if not self.narrow:
                label(title, tr("{0} 项指标").format(len(g.columns)), 12, GRAY)
            choice(
                title,
                tr("表格"),
                lambda index=i: self.toggle(index, False),
                not g.trend,
                glyph="all",
            )
            choice(
                title,
                tr("趋势"),
                lambda index=i: self.toggle(index, True),
                g.trend,
                glyph="chart",
            )
            button(
                title,
                "",
                lambda index=i: self.edit(index),
                "icon",
                "controls",
                tr("编辑分组"),
            )
            if g.trend:
                area.addWidget(
                    Grid(
                        [
                            self.watch(Trace(v, c, s.step, j))
                            for j, c in enumerate(g.columns)
                        ]
                    )
                )
            else:
                area.addWidget(
                    self.watch(
                        StepTable(
                            v,
                            g.columns,
                            s.step,
                            rows=10 if len(v.report.groups) < 3 else 7,
                        )
                    )
                )
            ratios = [c for c in g.columns if c.base]
            if ratios:
                note = label(area, "", 12, GRAY, wrap=True)
                self.labels.append((note, ratios))
        self.ratio_labels()
        bottom = frame(self.body)
        label(
            bottom,
            tr("点 Step 联动各组，点指标查看原始值与计算口径。"),
            12,
            GRAY,
            stretch=1,
            wrap=True,
        )
        if len(v.report.groups) < 16:
            button(bottom, tr("添加指标组"), lambda: self.edit(new=True), "link", "add")
        QTimer.singleShot(
            0, self, lambda: self.scroll.verticalScrollBar().setValue(s.scroll)
        )

    def ratio_labels(self):
        for label_, cols in self.labels:
            label_.setText(
                "     ·     ".join(
                    c.name + " = " + c.tag + " / " + c.base for c in cols
                )
            )

    def switch_path(self, index):
        self.state.path = index
        self.state.scroll = self.scroll.verticalScrollBar().value()
        self.build()

    def toggle(self, index, trend):
        s = self.state
        s.scroll = self.scroll.verticalScrollBar().value()
        if trend and len(s.view.steps) > 8000:
            plan = deepcopy(s.draft)
            plan.groups[index].trend = True
            self.set_report(plan)
        else:
            s.draft.groups[index].trend = trend
            self.build()

    def pick(self, step):
        s = self.state
        if not s.view or self.dead:
            return
        s.step = step
        s.follow = step == s.view.steps[-1]
        for key, b in self.steps:
            b.setChecked(step == key)
        if self.position:
            self.position.setText(str(step))
            self.latest.setChecked(s.follow)
        for w in self.watchers:
            w.pick(step)

    def advance(self, d):
        s = self.state
        if not s.view:
            return
        steps = s.view.steps
        idx = bisect_left(steps, s.step)
        self.pick(steps[max(0, min(len(steps) - 1, idx + d))])

    def jump(self):
        s = self.state
        if not s.view or not self.position:
            return
        v = self.position.text().strip().replace(",", "")
        if v.isascii() and v.isdecimal() and int(v) in s.view.steps:
            self.pick(int(v))
            self.notify(s.notes)
            return
        self.position.setText(str(s.step))
        self.notify("当前运行没有该 Step，请选择已有检查点", True)

    def inspect(self, col):
        if self.dead or not self.state.view:
            return
        self.in_dialog = True
        d = Detail(self, self.state.view, col, self.state.step)
        d.setAttribute(Qt.WA_DeleteOnClose)
        d.finished.connect(self.done_dialog)
        d.open()

    def done_dialog(self, *_):
        self.in_dialog = False

    def edit(self, index=0, new=False):
        if self.dead or not self.state.view:
            return
        if self.busy:
            if self.state.key not in self.lab.live:
                return
            # Give user edits priority over an in-flight live sample.
            self.token.set()
            self.busy = False
            self.state.stamp = None
            self.enable()
        self.in_dialog = True
        dlg = Editor(self, self.state.view, self.state.step, index, new)
        dlg.setAttribute(Qt.WA_DeleteOnClose)
        dlg.finished.connect(self.done_dialog)
        dlg.accepted.connect(lambda: self.set_report(dlg.result_data, True))
        dlg.open()

    def templates_menu(self):
        m = QMenu(self)
        m.addAction(tr("按 Tag 分组"), lambda: self.set_report(None, True))
        m.addAction(tr("全部显示为表格"), lambda: self.all_mode(False))
        m.addAction(tr("全部显示为趋势图"), lambda: self.all_mode(True))
        m.addSeparator()
        try:
            items = load_templates(self.lab.root)
        except (OSError, ValueError, RecursionError) as exc:
            self.notify(str(exc), True)
            items = None
        if items is not None:
            m.addAction(tr("将当前布局存为模板"), self.save_as)
            if items:
                m.addSeparator()
                remove = QMenu(tr("移除模板"), m)
                for key, plan in items.items():
                    needed = plan.needed() - self.state.view.data.lines.keys()
                    title = key.replace("&", "&&")
                    action = m.addAction(
                        title + ("  ·  " + tr("缺少指标") if needed else ""),
                        lambda checked=False, p=plan: self.set_report(p, True),
                    )
                    action.setEnabled(not needed)
                    remove.addAction(
                        title, lambda checked=False, k=key: self.delete_template(k)
                    )
                m.addMenu(remove)
        m.exec(self.templates.mapToGlobal(self.templates.rect().bottomLeft()))
        m.deleteLater()

    def all_mode(self, trend):
        p = deepcopy(self.state.view.report)
        for g in p.groups:
            g.trend = trend
        self.set_report(p)

    def save_as(self):
        key, ok = QInputDialog.getText(
            self, tr("保存报告模板"), tr("仅保存字段、公式和排版，不保存读数。")
        )
        if not ok or not key.strip():
            return
        key = key.strip()
        try:
            items = load_templates(self.lab.root)
            if (
                key in items
                and QMessageBox.question(
                    self, tr("保存报告模板"), tr("是否覆盖同名模板？")
                )
                != QMessageBox.Yes
            ):
                return
            items[key] = self.state.view.report
            save_templates(self.lab.root, items)
            self.notify(tr("已保存模板") + " · " + key)
        except (OSError, ValueError, RecursionError) as exc:
            self.notify(str(exc), True)

    def delete_template(self, key):
        if (
            QMessageBox.question(self, tr("移除模板"), tr("仅移除布局，保留实验数据。"))
            != QMessageBox.Yes
        ):
            return
        try:
            items = load_templates(self.lab.root)
            items.pop(key, None)
            save_templates(self.lab.root, items)
            self.notify("已移除模板")
        except (OSError, ValueError, RecursionError) as exc:
            self.notify(str(exc), True)

    def export_menu(self):
        m = QMenu(self)
        for kind, caption in [("xlsx", "Excel · XLSX"), ("csv", "CSV"), ("pdf", "PDF")]:
            m.addAction(caption, lambda checked=False, k=kind: self.export_report(k))
        m.exec(self.export.mapToGlobal(self.export.rect().bottomLeft()))
        m.deleteLater()

    def export_report(self, kind):
        from .exports import save

        v, step, path = self.state.view, self.state.step, self.state.path
        filename = QFileDialog.getSaveFileName(
            self,
            tr("导出报告"),
            f"RemoteAnything-Step{step}.{kind}",
            kind.upper() + f" (*.{kind})",
        )[0]
        if not filename:
            return
        filename = Path(filename)
        if filename.suffix.lower() != "." + kind:
            self.notify("导出文件的扩展名与格式不一致", True)
            return
        token = self.export_task = threading.Event()
        self.enable()
        self.notify("正在导出…")

        def done(msg="", failed=False):
            if self.dead or token.is_set():
                return
            self.export_task = None
            self.enable()
            self.notify(msg if failed else tr("已导出") + " · " + filename.name, failed)

        if not self.lab.w.ops.submit(
            ("evaluation-export", uuid.uuid4().hex),
            lambda: save(filename, v, step, path, token),
            done,
            lambda msg: done(msg, True),
            owner=self,
        ):
            done("请稍后重试", True)
