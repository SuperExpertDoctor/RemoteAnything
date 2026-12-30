"""Experiment list, archive versions, provenance, model inventory and lab notes."""

from __future__ import annotations

import time
from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QWidget,
    QInputDialog,
    QLineEdit,
    QMessageBox,
    QMenu,
    QSizePolicy,
    QDialog,
)
from i18n import tr, language
from visual import (
    INK,
    GRAY,
    BLUE,
    RED,
    TEAL,
    button,
    layout,
    frame,
    label,
    clear,
    line,
    icon,
)
from . import archive, analysis, views
from .controls import cell, choice, combo, table, scroller, memo
from .settings import size, open_folder


def when(timestamp):
    try:
        return (
            time.strftime("%m-%d  %H:%M", time.localtime(timestamp))
            if timestamp
            else "—"
        )
    except (OverflowError, ValueError, OSError):
        return "—"


class Library(QWidget):
    def __init__(self, lab):
        super().__init__()
        self.lab = lab
        self.archive = lab.section == "archives"
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Ignored)
        self.mode = "overview"
        self.scope = ""
        self.order = "recent"
        self.filter = ""
        self.offset = 0
        self.stamp = None
        self.inspecting = False
        self.keys = []
        self.view_rows = {}
        box = layout(self, True, gap=10)
        self.totals = frame(box, "card", pad=(17, 11, 17, 11), gap=14)
        self.total_labels = []
        for name in ("实验总数", "来源服务器", "已归档", "运行次数", "本地占用"):
            col = frame(self.totals, vertical=True, gap=4, stretch=1)
            label(col, tr(name), 12, GRAY)
            self.total_labels.append(
                label(
                    col,
                    "—",
                    18,
                    BLUE if name == "实验总数" else TEAL if name == "已归档" else INK,
                    630,
                )
            )
        outer = frame(box, "card", True, 0, 0, 1)
        search = frame(outer, pad=(12, 12, 12, 10), gap=7)
        self.query = QLineEdit()
        self.query.addAction(icon("search"), QLineEdit.LeadingPosition)
        self.query.setClearButtonEnabled(True)
        self.query.setPlaceholderText(tr("搜索实验名称、SSH 地址、目录或标签"))
        self.query.setMinimumWidth(70)
        self.query.textChanged.connect(self.search)
        search.addWidget(self.query, 1)
        origins = {
            r.get("ssh") or r.get("origin") or "": r.get("ssh")
            or r.get("origin")
            or tr("本地导入")
            for r in self.lab.filtered().values()
        }
        self.origin = combo(
            search,
            [(None, tr("全部来源"))] + sorted(origins.items()),
            None,
            self.source_by,
            name="来源",
            width=176,
        )
        scopes = [
            ("", tr("全部状态")),
            ("star", tr("我的收藏")),
            ("archived", tr("已归档")),
            ("snapshot", tr("独立快照")),
        ]
        if not self.archive:
            scopes.extend([("live", tr("未归档")), ("online", tr("在线"))])
        self.scope_box = combo(
            search,
            scopes,
            "",
            self.filter_by,
            name="筛选",
            width=120 if language() == "en" else 100,
        )
        self.sort_btn = button(
            search, "", self.sort, "icon", "controls", tr("排序和显示")
        )
        self.titles = [
            "",
            "实验名称",
            "服务器 / SSH",
            "归档状态",
            "运行",
            "标量",
            "事件文件",
            "权重",
            "本地占用",
            "归档时间",
            "",
        ]
        self.list = t = table(outer, [tr(v) if v else "" for v in self.titles], 1, 61)
        t.setAccessibleName(tr("实验归档" if self.archive else "实验库"))
        t.setObjectName("experimentLibrary")
        head = t.horizontalHeader()
        head.setMinimumSectionSize(32)
        head.setSectionsClickable(True)
        head.sectionClicked.connect(self.sort_column)
        head.setSortIndicator(9, Qt.DescendingOrder)
        head.setSortIndicatorShown(True)
        for i, width in enumerate([36, 185, 222, 97, 63, 63, 81, 69, 102, 118, 40]):
            t.setColumnWidth(i, width)
        t.itemChanged.connect(self.toggle)
        t.currentCellChanged.connect(lambda i, j, *_: self.focus(i, j))
        t.cellClicked.connect(self.click)
        t.cellDoubleClicked.connect(
            lambda i, j: self.show_details(i) if 0 < j < 10 else None
        )
        t.setContextMenuPolicy(Qt.CustomContextMenu)
        t.customContextMenuRequested.connect(self.context_menu)
        self.source = None
        self.reverse = True
        self.fields = [
            "",
            "name",
            "ssh",
            "state",
            "runs",
            "scalar_count",
            "event_count",
            "weight_count",
            "size",
            "recent",
            "",
        ]
        self.blank = frame(outer, vertical=True, pad=8, gap=8, stretch=1)
        from .controls import scroller

        _, body = scroller(self.blank)
        body.setAlignment(Qt.AlignmentFlag(0))
        self.empty = label(body, "", 16, INK, 650, wrap=True)
        self.actions = frame(body, vertical=True, gap=7, stretch=1)
        from .sources import sources

        sources(self.actions, lab)
        self.reset_button = button(
            body, tr("清除筛选"), self.reset_filters, "link", "filter"
        )
        line(outer)
        footer = frame(outer, pad=(12, 10, 12, 10), gap=4)
        self.actions_footer = footer.parentWidget()
        self.note = label(footer, "", 12, GRAY, stretch=1)
        self.prev = button(
            footer, "", lambda: self.turn(-1), "icon", "left", tr("上一页")
        )
        self.next = button(
            footer, "", lambda: self.turn(1), "icon", "right", tr("下一页")
        )
        self.uncheck = button(footer, tr("清除选择"), self.clear_selected, "link")
        self.statistics = button(footer,tr("指标统计"),self.open_statistics,"","all",tr("指标统计"))
        self.analyse = button(footer, tr("开始分析"), self.analyze, "primary", "chart")
        self.details_btn = button(
            footer, tr("详情"), lambda: self.show_details(t.currentRow()), "", "log"
        )
        self.monitor_btn = button(
            footer, tr("训练监控"), self.open_monitor, "", "chart"
        )
        footer.insertWidget(2, self.details_btn)
        footer.insertWidget(3, self.monitor_btn)
        self.archive_btn = button(
            footer,
            tr("归档到本地"),
            lambda: lab.archive_jobs([lab.focus]),
            "",
            "archive",
        )
        footer.insertWidget(4, self.archive_btn)

    def buttons(self, head):
        self.summary = label(head, "", 13, GRAY, stretch=1)
        button(head, "", self.reload, "icon", "refresh", tr("刷新"))
        if self.lab.section == "library":
            from .notebook import records

            compact = self.lab.width() < 1000 or (
                language() == "en" and self.lab.width() < 1100
            )
            button(
                head,
                "" if compact else tr("实验记录"),
                lambda: records(self.lab),
                "icon" if compact else "",
                "log",
                tr("实验记录"),
            )
        button(head, tr("导入目录"), self.lab.import_local, "", "folder")
        button(head, tr("从服务器归档"), self.lab.archive_jobs, "primary", "archive")

    def reset_filters(self):
        self.lab.project = ""
        self.lab.sync(True)

    def reload(self):
        self.lab.failed.clear()
        self.lab.loaded.clear()
        self.lab.reload()

    def fit(self):
        w = self.list.viewport().width() or self.width()
        if w < 10:
            return
        en = language() == "en"
        widths = {
            0: 34,
            2: 226 if w > 980 else 202 if w > 800 else 168,
            3: 105 if en else 92,
            4: 67 if en else 59,
            5: 75 if en else 60,
            6: 81,
            7: 83 if en else 70,
            8: 105,
            9: 120,
            10: 40,
        }
        show = set(widths)
        for optional in (6, 7, 5, 4, 9, 8):
            if sum(widths[j] for j in show) + (156 if w > 842 else 121) > w:
                show.remove(optional)
        for j, width in widths.items():
            self.list.setColumnHidden(j, j not in show)
            if j in show:
                self.list.setColumnWidth(j, width)
        self.list.horizontalHeader().setMinimumSectionSize(32)
        self.uncheck.setText(tr("清除选择") if w > 820 else "")
        self.uncheck.setIcon(icon("closeNotice", GRAY))
        self.uncheck.setAccessibleName(tr("清除选择"))
        self.scope_box.setFixedWidth((132 if en else 110) if w > 650 else 95)
        self.origin.setFixedWidth(max(110, min(238, int(w * 0.24))))
        self.totals.parentWidget().setVisible(
            self.height() >= 425 and len(self.keys) > 0
        )
        self.total_labels[3].parentWidget().setVisible(w > 570)
        self.total_labels[1].parentWidget().setVisible(w > 460)
        self.details_btn.setVisible(w > 615)
        self.monitor_btn.setVisible(w > (915 if en else 805))
        self.statistics.setText(tr("指标统计") if w > (940 if en else 760) else "")

    def sort_column(self, col):
        field = self.fields[col]
        if field:
            self.reorder(field)

    def source_by(self, value):
        self.source = value
        self.offset = 0
        self.refresh(True)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        QTimer.singleShot(0, self, self.fit)

    def sort(self):
        menu = QMenu(self)
        for code, text in [
            ("recent", "最近更新"),
            ("name", "实验名称"),
            ("size", "本地占用"),
            ("visited", "最近查看"),
        ]:
            a = menu.addAction(tr(text))
            a.setCheckable(True)
            a.setChecked(self.order == code)
            a.triggered.connect(lambda checked=False, c=code: self.reorder(c))
        menu.exec(self.sort_btn.mapToGlobal(self.sort_btn.rect().bottomLeft()))
        menu.deleteLater()

    def reorder(self, code):
        self.reverse = (
            not self.reverse
            if self.order == code
            else code not in ("name", "ssh", "state")
        )
        self.order = code
        self.list.horizontalHeader().setSortIndicator(
            self.fields.index(code) if code in self.fields else -1,
            Qt.DescendingOrder if self.reverse else Qt.AscendingOrder,
        )
        self.offset = 0
        self.refresh(True)

    def search(self, text):
        self.filter = text.strip().casefold()
        self.offset = 0
        self.refresh(True)

    def filter_by(self, scope):
        self.scope = scope
        self.offset = 0
        self.refresh(True)

    def turn(self, delta):
        self.offset = max(0, self.offset + delta * 50)
        self.refresh(True)

    def rows(self):
        items = []
        available = self.lab.filtered()
        for k, r in available.items():
            # Replace a connected directory with its archived entry. Keep explicit snapshots.
            if k.startswith("live:") and k[5:] in available:
                continue
            if (
                self.source is not None
                and (r.get("ssh") or r.get("origin") or "") != self.source
            ):
                continue
            if self.scope == "star" and not r.get("star"):
                continue
            if self.scope == "archived" and k not in self.lab.stored:
                continue
            if self.scope == "snapshot" and "@" not in k:
                continue
            if self.scope == "live" and k not in self.lab.live:
                continue
            if self.scope == "online" and not self.online(k):
                continue
            if self.filter and not any(
                self.filter in str(r.get(field, "")).casefold()
                for field in (
                    "name",
                    "origin",
                    "ssh",
                    "path",
                    "project",
                    "notes",
                    "tags",
                )
            ):
                continue
            items.append((k, r))
        field = "created" if self.order == "recent" else self.order
        items.sort(
            key=lambda item: (
                item[1].get(field) or ("" if field in ("name", "ssh", "state") else 0)
            ),
            reverse=self.reverse,
        )
        return items

    def online(self, k):
        pair = self.lab.live.get(
            k if k.startswith("live:") else "live:" + k.split("@")[0]
        )
        return bool(pair and pair[0].active)

    def refresh(self, force=False):
        if not hasattr(self, "summary"):
            return
        lab = self.lab
        rows = self.rows()
        self.offset = min(self.offset, max(0, (len(rows) - 1) // 50 * 50))
        items = rows[self.offset : self.offset + 50]
        if items and lab.focus not in dict(items):
            lab.focus = items[0][0]
        key = lab.focus
        stamp = (
            tuple((k, r["state"], r["name"], r.get("ssh")) for k, r in items),
            key,
            lab.ready,
        )
        if self.stamp == stamp and not force:
            return
        self.stamp = stamp
        self.summary.setText("")
        self.view_rows = dict(items)
        stats = [
            len(rows),
            len(
                {
                    r.get("ssh") or r.get("server") or r["origin"]
                    for k, r in rows
                    if r["origin"] or r.get("ssh")
                }
            ),
            sum(k in lab.stored for k, r in rows),
            sum(r.get("runs") or 0 for k, r in rows),
            size(sum(r.get("size") or 0 for k, r in rows)),
        ]
        for widget, value in zip(self.total_labels, stats):
            widget.setText(str(value))
        self.totals.parentWidget().setAccessibleName(tr("归档统计"))
        t = self.list
        pos = t.verticalScrollBar().value()
        t.blockSignals(True)
        t.clearContents()
        t.setRowCount(len(items))
        self.keys = []
        for i, (k, r) in enumerate(items):
            self.keys.append(k)
            check = cell(t, i, 0, "", data=k)
            check.setCheckState(Qt.Checked if k in lab.selected else Qt.Unchecked)
            origin = r["origin"] or tr("本地导入")
            name = ("★  " if r.get("star") else "") + r["name"]
            info = " · ".join(
                v for v in (r.get("project"), r.get("tags")) if v
            ) or r.get("path", "")
            cell(t, i, 1, name + "\n" + info, INK, True)
            cell(
                t,
                i,
                2,
                origin
                + "\n"
                + (r.get("ssh") or ("—" if r["origin"] else tr("本机目录"))),
                INK,
            )
            state = r["state"] if k in lab.stored else "未归档"
            cell(
                t,
                i,
                3,
                tr(state),
                TEAL if state == "已归档" else BLUE if state == "独立快照" else GRAY,
                True,
            )
            for j, col in enumerate(("runs", "scalar_count", "event_count"), 4):
                cell(t, i, j, r.get(col) if r.get(col) is not None else "—", INK)
            count = r.get("weight_count")
            local = r.get("local_weights")
            cell(
                t,
                i,
                7,
                (
                    "—"
                    if count is None
                    else str(count)
                    if local == count
                    else f"{local} / {count}"
                ),
                INK,
            )
            cell(t, i, 8, size(r.get("size")), INK)
            cell(t, i, 9, when(r.get("created")) if k in lab.stored else "—", GRAY)
            cell(t, i, 10, "•••", GRAY)
            if k == key:
                t.setCurrentCell(i, 1)
                t.selectRow(i)
        t.blockSignals(False)
        t.verticalScrollBar().setValue(pos)
        t.setVisible(bool(items))
        self.actions_footer.setVisible(bool(items))
        self.blank.parentWidget().setVisible(not items)
        has = bool(lab.filtered())
        self.reset_button.setVisible(
            (has or bool(lab.project)) and lab.ready and not items
        )
        self.empty.setText(
            tr(
                "正在读取实验数据…"
                if not lab.ready
                else "没有匹配的实验"
                if has
                else "暂无本地归档"
                if self.archive
                else "尚未添加实验"
            )
        )
        self.prev.setVisible(len(rows) > 50)
        self.next.setVisible(len(rows) > 50)
        self.prev.setEnabled(self.offset > 0)
        self.next.setEnabled(self.offset + 50 < len(rows))
        self.status()
        self.fit()

    def status(self):
        keys = self.lab.selected
        self.note.setText(
            tr("已选 {0} 组").format(len(keys))
            + ("  · " + str(self.offset // 50 + 1) if self.prev.isVisible() else "")
        )
        self.analyse.setEnabled(bool(keys or self.keys))
        self.statistics.setEnabled(bool(keys or self.keys))
        self.monitor_btn.setEnabled(bool(self.keys))
        self.details_btn.setEnabled(bool(self.keys))
        self.archive_btn.setVisible(self.lab.focus in self.lab.live and bool(self.keys))
        self.archive_btn.setEnabled(
            bool(self.keys) and self.online(self.lab.focus or "")
        )
        self.monitor_btn.setText(
            tr(
                "离线看板"
                if self.lab.focus in self.lab.stored
                and not (
                    self.lab.section == "library"
                    and "live:" + str(self.lab.focus) in self.lab.live
                    and self.lab.live["live:" + str(self.lab.focus)][0].active
                )
                else "训练监控"
            )
        )
        self.uncheck.setEnabled(bool(keys))

    def open_monitor(self):
        lab = self.lab
        live = "live:" + str(lab.focus)
        if lab.section == "library" and live in lab.live and lab.live[live][0].active:
            lab.navigate("monitor", [live])
        else:
            lab.navigate("monitor")

    def open_statistics(self):
        keys = self.lab.selected or [self.lab.focus]
        live = [k for k in keys if k in self.lab.live]
        if live:
            if self.lab.w.ask(
                tr("统计表读取本机归档。所选实验中包含实时目录，是否先归档这些目录？")
            ):
                self.lab.archive_jobs(live)
            return
        self.lab.start_statistics(keys)

    def analyze(self):
        keys = [k for k in self.lab.selected if k in self.lab.entries()]
        self.lab.create_view(keys or [self.lab.focus])

    def toggle(self, item):
        if item.column() != 0:
            return
        key = item.data(Qt.UserRole)
        keys = self.lab.selected
        if item.checkState() == Qt.Checked and key not in keys:
            if len(keys) >= views.MAX_GROUPS:
                item.setCheckState(Qt.Unchecked)
                self.note.setText(tr("已达到本视图的实验上限"))
                return
            keys.append(key)
        elif item.checkState() == Qt.Unchecked and key in keys:
            keys.remove(key)
        self.status()
        self.lab.preload()

    def clear_selected(self):
        self.lab.selected = []
        self.refresh(True)

    def focus(self, i, j):
        if i < 0 or i >= len(self.keys):
            return
        self.lab.focus = self.keys[i]
        self.lab.book["records"].setdefault(self.lab.focus, {})["visited"] = time.time()
        self.status()

    def click(self, i, j):
        self.focus(i, j)
        if j == 10:
            self.context_menu(self.list.visualItemRect(self.list.item(i, j)).center())

    def context_menu(self, pos):
        index = self.list.indexAt(pos)
        if index.isValid():
            key = self.keys[index.row()]
            self.focus(index.row(), index.column())
            self.menu(self.list.viewport().mapToGlobal(pos), key, self.view_rows[key])

    def show_details(self, i):
        if i < 0 or i >= len(self.keys):
            return
        self.focus(i, 1)
        k = self.keys[i]
        meta = self.view_rows[k]
        lab = self.lab
        d = QDialog(self)
        d.setWindowTitle(tr("实验详情"))
        d.resize(
            min(710, self.window().width() - 28), min(530, self.window().height() - 62)
        )
        body = layout(d, True, 18, 12)
        head = frame(body)
        label(head, meta["name"], 18, INK, 650, 1)
        star = button(
            head, "★" if meta.get("star") else "☆", lambda: None, "link", tip=tr("收藏")
        )
        star.setCheckable(True)
        star.setChecked(bool(meta.get("star")))
        star.toggled.connect(lambda v: star.setText("★" if v else "☆"))
        tabs = frame(body, gap=5)
        self.mode = "overview"
        choice_buttons = []
        self.side = frame(body, "card", True, 12, 8, 1)

        def tab(code):
            self.mode = code
            for name, b in choice_buttons:
                b.setChecked(name == code)
            self.details()

        for code, title in [
            ("overview", "概况"),
            ("weights", "权重"),
            ("params", "参数"),
            ("notes", "笔记"),
        ]:
            choice_buttons.append(
                (
                    code,
                    choice(tabs, tr(title), lambda c=code: tab(c), self.mode == code),
                )
            )
        tabs.addStretch()
        footer = frame(body, gap=6)
        if k in lab.stored:
            button(
                footer,
                tr("查看文件"),
                lambda: open_folder(archive.version(lab.root, k)),
                "",
                "folder",
            )
        footer.addStretch()
        button(footer, tr("关闭"), d.reject)
        button(
            footer,
            tr("训练监控" if k in lab.live else "离线看板"),
            d.accept,
            "primary",
            "chart",
        )

        def update():
            if self.mode in ("weights", "params") and (lab.group(k) or k in lab.failed):
                self.details()
                tick.stop()

        tick = QTimer(d)
        tick.setInterval(240)
        tick.timeout.connect(update)

        def watch(code):
            if code in ("weights", "params") and not lab.group(k) and k in lab.stored:
                self.inspecting = True
                lab.preload()
                tick.start()

        for name, b in choice_buttons:
            b.clicked.connect(lambda _, n=name: watch(n))
        self.details()
        accepted = d.exec()
        self.inspecting = False
        tick.stop()
        liked = star.isChecked()
        d.deleteLater()
        lab.preload()
        if liked != bool(meta.get("star")):
            lab.update_record(k, star=liked)
        if accepted:
            lab.navigate("monitor")

    def details(self):
        lab = self.lab
        k = lab.focus
        meta = self.view_rows.get(k)
        if not meta:
            return
        g = lab.group(k)
        box = self.side
        clear(box)
        if self.mode == "notes":
            _, inner = scroller(box)
            label(
                inner, meta.get("notes") or tr("还没有实验笔记"), 13, INK, wrap=True
            ).setTextInteractionFlags(Qt.TextSelectableByMouse)
            button(
                box, tr("编辑笔记"), lambda: self.notes(k, meta, True), "link", "edit"
            )
        elif self.mode == "overview":
            _, inner = scroller(box)
            for name, value in (
                ("所属项目", meta.get("project")),
                ("实验标签", meta.get("tags")),
                ("来源", meta["origin"] or tr("本地导入")),
                ("SSH", meta.get("ssh")),
                ("日志目录", meta["path"]),
                ("归档状态", tr("未归档" if k in lab.live else meta["state"])),
                (
                    "归档时间",
                    time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(meta["created"]))
                    if k in lab.stored
                    else "",
                ),
                ("本地占用", size(meta.get("size"))),
                (
                    "已下载权重 / 清单",
                    f"{meta['local_weights']} / {meta['weight_count']}"
                    if k in lab.stored
                    else "",
                ),
            ):
                row = frame(inner, gap=10)
                label(row, tr(name), 12, GRAY).setFixedWidth(144)
                label(
                    row, value or "—", 13, INK, 450, 1, wrap=True
                ).setTextInteractionFlags(Qt.TextSelectableByMouse)
            if meta.get("warnings"):
                label(
                    inner,
                    tr("文件中存在未完整解析的记录，原始文件已保留。"),
                    12,
                    RED,
                    wrap=True,
                )
        elif not g:
            label(box, lab.failed.get(k, tr("正在读取实验数据…")), 13, GRAY, wrap=True)
            box.addStretch()
        elif self.mode == "weights":
            files = [f for f in g.metadata.get("files", []) if f["kind"] == "weights"]
            if files:
                t = table(box, [tr("权重文件"), tr("本地占用")], heights=38)
                t.setColumnWidth(1, 111)
                t.setRowCount(len(files))
                for i, f in enumerate(files):
                    cell(t, i, 0, f["name"], BLUE)
                    cell(
                        t, i, 1, size(f["size"]) if f["copied"] else tr("仅清单"), GRAY
                    )
                t.cellDoubleClicked.connect(lambda i, j: self.file_info(files[i]))
            else:
                label(
                    box,
                    tr("归档时可选择保存权重文件或仅记录清单。"),
                    13,
                    GRAY,
                    wrap=True,
                )
                box.addStretch()
        elif self.mode == "params":
            t = table(box, [tr("参数"), tr("数值")])
            params = sorted({p for opts in g.params.values() for p in opts})
            t.setRowCount(len(params))
            for i, name in enumerate(params):
                cell(t, i, 0, name, GRAY)
                cell(t, i, 1, analysis.config_value(g, name), BLUE)
            if not params:
                label(box, tr("暂无对应超参数"), 12, GRAY)

    def file_info(self, item):
        values = (
            item["name"],
            size(item["size"]),
            when(item["mtime"]),
            item.get("sha256") or tr("仅清单"),
        )
        QMessageBox.information(self, tr("权重文件"), "\n\n".join(values))

    def notes(self, key, meta, inline=False):
        text = memo(self, tr("实验笔记"), meta.get("notes", ""))
        if text is not None:
            if inline:
                meta["notes"] = text
                self.lab.book["records"].setdefault(key, {})["notes"] = text
                self.lab.save()
                self.details()
            else:
                self.lab.update_record(key, notes=text)

    def menu(self, anchor, key, meta):
        lab = self.lab
        menu = QMenu(self)

        def edit(field, title):
            text, ok = QInputDialog.getText(
                self, tr(title), tr(title), text=meta.get(field, "")
            )
            if ok and (field != "name" or text.strip()):
                lab.update_record(key, **{field: text.strip()[:128]})

        menu.addAction(tr("详情"), lambda: self.show_details(self.keys.index(key)))
        menu.addAction(tr("模型评估"), lambda: lab.start_evaluation(key))
        menu.addAction(
            tr("取消收藏" if meta.get("star") else "收藏"),
            lambda: lab.update_record(key, star=not meta.get("star")),
        )
        menu.addSeparator()
        menu.addAction(tr("重命名实验"), lambda: edit("name", "实验名称"))
        menu.addAction(tr("所属项目"), lambda: edit("project", "所属项目"))
        menu.addAction(tr("实验标签"), lambda: edit("tags", "实验标签"))
        menu.addAction(tr("编辑笔记"), lambda: self.notes(key, meta))
        if key in lab.stored:
            live = "live:" + key.split("@")[0]
            if "@" not in key and live in lab.live:
                menu.addAction(tr("更新归档"), lambda: lab.archive_jobs([live]))
            elif "@" not in key and not meta["origin"]:
                menu.addAction(tr("更新归档"), lambda: lab.import_local(meta["path"]))
            menu.addSeparator()
            menu.addAction(tr("删除本地归档"), lambda: self.remove(key, meta))
        else:
            menu.addAction(tr("打开 TensorBoard"), lambda: lab.open_board(key))
            n, j = lab.live[key]
            menu.addAction(tr("科研工具"), lambda: lab.w.activate(n, 10))
        menu.exec(anchor)
        menu.deleteLater()

    def remove(self, key, meta):
        lab = self.lab
        if not lab.w.ask(
            tr("删除所选本地归档及其权重？此操作不可撤销，原始日志与其他快照会保留。")
            + "\n\n"
            + meta["name"]
        ):
            return
        root = lab.root

        def done(_):
            lab.book["records"].pop(key, None)
            lab.save()
            lab.selected = [i for i in lab.selected if i != key]
            lab.loaded.pop(key, None)
            lab.reload()

        lab.w.ops.submit(
            ("archive-delete", key),
            lambda: archive.delete_version(root, key),
            done,
            lambda msg: QMessageBox.warning(lab, tr("删除失败"), tr(msg)),
            owner=lab,
        )
