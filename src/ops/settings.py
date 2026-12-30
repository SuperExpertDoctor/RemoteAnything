"""Settings panels for the local collector, rules and desktop AI providers."""

import time
import uuid
from pathlib import Path

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QProgressBar,
    QDoubleSpinBox,
    QFileDialog,
    QFrame,
    QLineEdit,
    QPlainTextEdit,
    QScrollArea,
    QSpinBox,
)
from shiboken6 import isValid

from i18n import tr
from visual import BLUE, GRAY, INK, RED, TEAL, button, frame, label, layout, line, tone

from . import ai, store
from . import domain as d
from .paths import local_volumes, relocate
from .views import cell, combo, dialog, grid, run_dialog


def field(box, title, control):
    row = frame(box)
    label(row, tr(title), 13, INK, 500, 1)
    row.addWidget(control)
    return control


def spin(box, title, value, lo, hi, suffix=""):
    f = QSpinBox()
    f.setRange(lo, hi)
    f.setValue(value)
    f.setMinimumWidth(128)
    f.setSuffix(" " + tr(suffix))
    return field(box, title, f)


def toggle(box, title, val, action=None):
    cb = QCheckBox(tr(title))
    cb.setChecked(val)
    box.addWidget(cb)
    if action:
        cb.toggled.connect(action)
    return cb


def edit(box, title, value="", hint=""):
    f = QLineEdit(value)
    f.setMinimumWidth(240)
    f.setMaxLength(512)
    f.setPlaceholderText(tr(hint))
    return field(box, title, f)


def scroll(box):
    area = QScrollArea()
    area.setWidgetResizable(True)
    area.setFrameShape(QFrame.NoFrame)
    pane = QFrame()
    area.setWidget(pane)
    box.addWidget(area, 1)
    return layout(pane, True, (0, 0, 10, 0), 12)


def pathbox(b, title, text, example=""):
    label(b, tr(title), 13, INK, 600)
    row = frame(b)
    f = QLineEdit(str(text))
    f.setPlaceholderText(tr(example))
    row.addWidget(f, 1)

    def browse():
        path = QFileDialog.getExistingDirectory(f, tr(title), f.text())
        if path:
            f.setText(str(Path(path)))

    button(row, tr("浏览"), browse, "", "folder")
    return f


def storage(dlg, b):
    e = dlg.w.ops
    w = dlg.w
    c = e.config
    section = frame(b)
    buttons = []
    pages = []

    def switch(which):
        for i, pg in enumerate(pages):
            pg.parentWidget().setVisible(which == i)
            btn = buttons[i]
            btn.setObjectName("primary" if i == which else "link")
            btn.style().unpolish(btn)
            btn.style().polish(btn)

    for i, name in enumerate(("保存位置", "采样策略", "数据清理")):
        buttons.append(button(section, tr(name), lambda i=i: switch(i), "link"))
        pages.append(frame(b, vertical=True, gap=12, stretch=1))
    section.addStretch()
    switch(0)
    out = pages[0]
    from host_charts import capacity

    label(out, tr("本机硬盘"), 14, INK, 650)
    pick = frame(out)
    volumes = QComboBox()
    volumes.setObjectName("localVolumes")
    volumes.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
    pick.addWidget(volumes, 1)

    def choose_volume():
        p = volumes.currentData()
        if p:
            root = Path(p) / "RemoteAnything-data"
            samples.setText(str(root / "samples"))
            logs.setText(str(root / "logs"))

    assign = button(pick, tr("使用此硬盘"), choose_volume, "link")
    assign.setEnabled(False)
    gauge = QProgressBar()
    gauge.setFixedHeight(6)
    gauge.setTextVisible(False)
    gauge.setRange(0, 1000)
    out.addWidget(gauge)

    def ready(data):
        volumes.clear()
        if not data:
            volumes.addItem(tr("请手动选择目录"))
            gauge.hide()
            return
        for p, free, total in data:
            volumes.addItem(
                f"{p}   ·   "
                + tr("可用 {0} / {1}").format(capacity(free), capacity(total)),
                str(p),
            )

        def change_volume(i):
            if 0 <= i < len(data):
                _, free, total = data[i]
                gauge.setValue(round((total - free) * 1000 / total))
                gauge.setStyleSheet(
                    "QProgressBar::chunk{background:"
                    + tone(RED if free < total * 0.1 else TEAL)
                    + ";}"
                )

        volumes.currentIndexChanged.connect(change_volume)
        path = Path(samples.text())
        volumes.setCurrentIndex(
            next(
                (
                    i
                    for i, (p, _, _) in enumerate(data)
                    if p in path.parents or p.drive and path.drive == p.drive
                ),
                0,
            )
        )
        change_volume(volumes.currentIndex())
        assign.setEnabled(True)

    samples = pathbox(out, "进程采样数据库", c["folder"])
    logs = pathbox(out, "会话日志目录", w.journals.folder)
    if not e.submit(
        ("volumes", id(dlg)), local_volumes, ready, lambda _: ready([]), owner=volumes
    ):
        ready([])
    copy = toggle(out, "复制旧数据并校验后切换", True)
    label(
        out,
        tr("未勾选时仅写入新目录，原采样库可在历史页只读查询。远端训练文件不受影响。"),
        12,
        GRAY,
        wrap=True,
    )
    line(out)
    retention = spin(out, "历史保存期限", c["days"], 1, 3650, "天")
    retention.valueChanged.connect(lambda v: e.configure(days=v))

    def open_limits():
        for i in range(dlg.list.count()):
            if dlg.list.item(i).text() == tr("日志管理"):
                dlg.list.setCurrentRow(i)
                dlg.log_view.limit.setFocus()
                return

    quota_row = frame(out)
    label(quota_row, tr("每台服务器的会话日志上限"), 13, INK, 500, 1)
    button(quota_row, tr("设置容量上限"), open_limits, "link")
    feed = label(out, "", 13, TEAL, wrap=True)
    out.addStretch()
    bar = frame(out)

    def restore():
        samples.setText(str(e.config["folder"]))
        logs.setText(str(w.journals.folder))
        feed.clear()

    bar.addStretch()
    button(bar, tr("还原路径"), restore, "link")

    def change():
        def result(msg):
            if isValid(feed):
                feed.setText(tr(msg))
                apply.setEnabled(True)

        try:
            apply.setEnabled(False)
            feed.setText(tr("正在检查目录…"))
            relocate(
                w,
                Path(samples.text().strip()),
                Path(logs.text().strip()),
                copy.isChecked(),
                result,
            )
        except (ValueError, OSError) as exc:
            result(str(exc))

    apply = button(bar, tr("校验并切换"), change, "primary", "save")
    out = scroll(pages[1])
    toggle(
        out, "连接后默认持续记录历史", c["enabled"], lambda v: e.configure(enabled=v)
    )
    toggle(
        out,
        "包括当前账号可见的其他用户进程",
        c["scope"],
        lambda v: e.configure(scope=v),
    )
    if w.nodes:
        host = combo(
            out,
            [(i, n.server.display) for i, n in enumerate(w.nodes)],
            w.nodes.index(w.filter) if w.filter in w.nodes else 0,
        )
        override = combo(
            out,
            [
                (None, "沿用全局配置"),
                (True, "此连接开启记录"),
                (False, "此连接关闭记录"),
            ],
        )

        def selected():
            key = "enabled/" + w.log_key(w.nodes[host.currentData()])
            override.blockSignals(True)
            value = e.load(key, None)
            override.setCurrentIndex(0 if value is None else 1 if value else 2)
            override.blockSignals(False)

        def write():
            n = w.nodes[host.currentData()]
            key = "enabled/" + w.log_key(n)
            if override.currentData() is None:
                w.preferences.remove("ops/" + key)
            else:
                e.save(key, override.currentData())
            e.reset(n, "记录状态变更")

        selected()
        host.currentIndexChanged.connect(selected)
        override.currentIndexChanged.connect(write)
    for key, title, lo, hi, unit in [
        ("interval", "进程采样间隔", 3, 3600, "秒"),
        ("disk_minutes", "目录统计间隔", 10, 1440, "分钟"),
        ("raw_hours", "原始采样明细", 1, 720, "小时"),
        ("quota", "单连接采样容量", 8, 65536, "MiB"),
        ("max_total", "全部连接采样容量", 16, 262144, "MiB"),
        ("retention", "事件与处置记录期限", 1, 3650, "天"),
    ]:
        f = spin(out, title, c[key], lo, hi, unit)
        f.valueChanged.connect(lambda v, k=key: e.configure(**{k: v}))
    label(
        out,
        tr("历史写入与实时监视独立。超出容量先淘汰最早样本，断线期间不补造数据。"),
        12,
        GRAY,
        wrap=True,
    )
    out.addStretch()
    out = pages[2]
    if not w.nodes:
        label(out, tr("请先选择服务器"), 14, GRAY)
        out.addStretch()
        return
    server = combo(
        out,
        [(i, n.server.display) for i, n in enumerate(w.nodes)],
        w.nodes.index(w.filter) if w.filter in w.nodes else 0,
    )
    kind = combo(
        out, [("history", "进程历史"), ("events", "异常事件"), ("audit", "处置记录")]
    )
    age = combo(out, [(30, "30 天前"), (7, "7 天前"), (1, "1 天前"), (0, "全部时间")])
    status = label(
        out,
        tr("仅清理当前采样目录。会话日志、通知与存档独立管理。"),
        13,
        GRAY,
        wrap=True,
    )
    out.addStretch()

    def clear():
        path = e.db(w.nodes[server.currentData()])
        k = kind.currentData()
        detail = (
            server.currentText()
            + "  ·  "
            + kind.currentText()
            + "  ·  "
            + age.currentText()
        )
        when = time.time() - age.currentData() * 86400

        def update(txt):
            status.setText(txt)
            go.setEnabled(True)

        def preview(count):
            if count == 0:
                return update(tr("没有可清理的记录"))
            desc = (
                f"{detail}\n{count} "
                + tr("条记录")
                + "\n"
                + tr("清理后无法恢复，确认继续？")
            )
            if not w.ask(desc):
                return update(tr("已取消"))
            if not e.submit(
                "cleanup",
                lambda: store.clean(path, k, when, True),
                lambda n: update(tr("已清理") + "  " + str(n)),
                update,
                dlg,
                e.writer,
            ):
                update(tr("任务繁忙，请稍后重试"))

        go.setEnabled(False)
        if not e.submit(
            "preview_data", lambda: store.clean(path, k, when), preview, update, dlg
        ):
            update(tr("任务繁忙，请稍后重试"))

    go = button(out, tr("预览并清理"), clear, "stop", "trash")


def rule_editor(dlg, initial, accept):
    e = dlg.w.ops
    p, b, bar = dialog(dlg, "规则详情", 754, 715)
    name = edit(b, "规则名称", initial["name"])
    row = frame(b)
    hosts = [("", "所有连接")] + [
        (dlg.w.log_key(n), n.server.display) for n in dlg.w.nodes
    ]
    if initial.get("server") and initial["server"] not in dict(hosts):
        hosts.append((initial["server"], "原连接已移除"))
    server = combo(row, hosts, initial.get("server"))
    b.setSpacing(10)
    scope = combo(row, list(d.SCOPES.items()), initial["scope"])
    join = combo(row, [("all", "全部满足"), ("any", "任意满足")], initial["join"])
    conds = []
    top = frame(b)
    label(top, tr("触发条件"), 14, INK, 650, 1)
    cond = frame(b, vertical=True, gap=6)

    def add(x=("rss", ">", 32)):
        if len(conds) >= 8:
            return
        row = frame(cond)
        field = combo(row, [(k, v[0]) for k, v in d.METRICS.items()], x[0])
        field.setMinimumWidth(165)
        op = combo(row, [(k, k) for k in d.OPS], x[1])
        v = QDoubleSpinBox()
        v.setDecimals(2)
        v.setRange(0, 1e9)
        v.setValue(x[2])
        row.addWidget(v, 1)
        unit = label(row, tr(d.METRICS[field.currentData()][1]), 13, GRAY)
        unit.setMinimumWidth(44)
        field.currentIndexChanged.connect(
            lambda: unit.setText(tr(d.METRICS[field.currentData()][1]))
        )
        parts = (field, op, v)
        conds.append(parts)

        def remove():
            if len(conds) > 1:
                conds.remove(parts)
                row.parentWidget().hide()
                row.parentWidget().deleteLater()

        button(row, "", remove, "icon", "trash", tr("移除"))

    button(top, tr("添加条件"), add, "link", "add")
    for values in initial["conditions"]:
        add(values)
    include = edit(
        b, "仅匹配", initial.get("include", ""), "可选，名称、成员、方式或路径"
    )
    exclude = edit(b, "排除", initial.get("exclude", ""), "多个关键字用逗号分隔")
    row = frame(b)
    hold = spin(row, "持续", initial["hold"], 1, 2592000, "秒")
    cool = spin(row, "冷却", initial["cooldown"], 1, 2592000, "秒")
    row = frame(b)
    action = combo(row, d.ACTIONS.items(), initial["action"])
    delay = spin(row, "退出宽限期", initial["grace"], 15, 86400, "秒")
    delay.setEnabled(action.currentData() == "stop")
    action.currentIndexChanged.connect(
        lambda: delay.setEnabled(action.currentData() == "stop")
    )
    label(
        b,
        tr(
            "仅完全自主运行可自动请求退出。还需启用 AI、授权规则，并在启动任务时明确允许。"
        ),
        12,
        GRAY,
        wrap=True,
    )
    row = frame(b)
    enabled = toggle(row, "启用规则", initial["enabled"])
    allow = toggle(row, "允许 AI 辅助分析", initial.get("ai", True))
    row.addStretch()
    status = label(b, "", 13, BLUE, wrap=True)
    b.addStretch()

    def confirm(trial=False):
        r = dict(
            initial,
            version=initial["version"] + 1,
            name=name.text().strip()[:80],
            conditions=[
                [a.currentData(), o.currentData(), v.value()] for a, o, v in conds
            ],
            join=join.currentData(),
            include=include.text().strip(),
            exclude=exclude.text().strip(),
            server=server.currentData(),
            scope=scope.currentData(),
            grace=delay.value(),
            action=action.currentData(),
            ai=allow.isChecked(),
            enabled=enabled.isChecked(),
            hold=hold.value(),
            cooldown=cool.value(),
        )
        try:
            r = d.checked(r)
        except ValueError as exc:
            return status.setText(tr(str(exc)))
        if trial:
            hits = sum(
                d.matches(r, x) is True
                for n, s in e.states.items()
                if not r["server"] or s.key == r["server"]
                for x in s.groups.get(r["scope"], [])
            )
            status.setText(tr("本轮样本命中 {0} 个对象，未执行操作。").format(hits))
            paths = [
                e.db(n)
                for n in dlg.w.nodes
                if (not r["server"] or r["server"] == dlg.w.log_key(n))
                and e.db(n).is_file()
            ]
            prefix = status.text()
            if paths:
                e.submit(
                    ("trial", id(p)),
                    lambda: sum(store.simulate(path, r) for path in paths),
                    lambda num: status.setText(
                        prefix
                        + "  "
                        + tr("近 24 小时历史试算命中 {0} 个对象").format(num)
                    ),
                    status.setText,
                    p,
                )
            return
        if (
            r["action"] == "stop"
            and r["enabled"]
            and not dlg.w.ask(tr("宽限期后允许对已授权的受管任务请求正常退出？"))
        ):
            return
        accept(r)
        p.accept()

    button(bar, tr("试算"), lambda: confirm(True), "", "chart")
    bar.addStretch()
    button(bar, tr("取消"), p.reject)
    button(bar, tr("保存规则"), confirm, "primary", "save")
    run_dialog(p)


def toggle_rule(w, rule):
    """Keep the same opt-in for automated exits in settings and the incident view."""
    if (
        not rule["enabled"]
        and rule["action"] == "stop"
        and not w.ask(tr("完全自主运行时，允许对已授权的受管任务请求正常退出？"))
    ):
        return
    if rule in w.ops.rules:
        w.ops.set_rules(
            [
                dict(r, enabled=not r["enabled"]) if r["id"] == rule["id"] else r
                for r in w.ops.rules
            ]
        )


def policy(dlg, out):
    e = dlg.w.ops
    row = frame(out)
    label(row, tr("先试算，再启用。"), 13, GRAY, 500, 1)

    def edit_rule(r):
        def apply(value):
            rules = [x for x in e.rules if x["id"] != value["id"]]
            e.set_rules([value, *rules])
            fill()

        rule_editor(dlg, r, apply)

    def draft():
        p, b, f = dialog(dlg, "AI 生成规则草案", 560, 370)
        txt = QPlainTextEdit()
        txt.setPlaceholderText(
            tr("例如，每个成员最多使用 2 张 GPU，持续 5 分钟后提醒。")
        )
        b.addWidget(txt)
        msg = label(b, tr("仅发送当前输入，请勿包含口令或私钥。"), 12, GRAY, wrap=True)

        def show(raw):
            try:
                v = ai.parse_draft(raw)
            except ValueError as err:
                return msg.setText(str(err))
            p.accept()
            edit_rule(v)

        def submit():
            msg.setText(tr("正在分析"))
            try:
                query = ai.draft_request(txt.toPlainText())
            except ValueError as exc:
                return msg.setText(tr(str(exc)))
            e.run_ai(query, show, msg.setText, p)

        f.addStretch()
        button(f, tr("取消"), p.reject)
        button(f, tr("生成草案"), submit, "primary")
        run_dialog(p)

    button(row, tr("AI 草案"), draft, "", "bolt")
    button(row, tr("新建规则"), lambda: edit_rule(d.rule(action="triage")), "primary", "add")
    table = grid(
        out,
        [("名称", 134), ("状态", 70), ("条件", 180), ("持续", 70), ("动作", 88)],
        2,
    )
    table.setSelectionMode(QAbstractItemView.SingleSelection)
    summary = frame(out, vertical=True, pad=12, gap=5)
    summary.parentWidget().setObjectName("ruleInfo")
    summary.parentWidget().setStyleSheet(
        "QFrame#ruleInfo{background:rgba(75,106,213,.068);border-radius:9px}"
    )
    title = label(summary, "", 14, INK, 650, wrap=True)
    proof = label(summary, "", 13, BLUE, 550, wrap=True)
    desc = label(summary, "", 12, GRAY, wrap=True)
    note = label(out, "", 12, GRAY, wrap=True)

    def explain(item, *args):
        if item is None:
            return
        r = next((v for v in e.rules if v["id"] == item.data(0, Qt.UserRole)), None)
        if r:
            title.setText(tr(r["name"]) + "    ·    v" + str(r["version"]))
            proof.setText(d.describe(r, tr))
            stamp = max(
                (
                    s.latest.get(r["id"], 0)
                    for s in e.states.values()
                    if not r.get("server") or r["server"] == s.key
                ),
                default=0,
            )
            recent = (
                (
                    tr("最近触发")
                    + " "
                    + time.strftime("%H:%M:%S", time.localtime(stamp))
                )
                if stamp
                else ""
            )
            desc.setText(
                "   ·   ".join(
                    (
                        tr(d.SCOPES[r["scope"]]),
                        tr("持续") + " " + str(r["hold"]) + " s",
                        tr("冷却") + " " + str(r["cooldown"]) + " s",
                        tr(d.ACTIONS[r["action"]]),
                        *([recent] if recent else []),
                    )
                )
            )

    table.currentItemChanged.connect(explain)

    def fill():
        was = table.currentItem().data(0, Qt.UserRole) if table.currentItem() else ""
        table.clear()
        summary.parentWidget().setVisible(bool(e.rules))
        for r in e.rules:
            cell(
                table,
                [
                    r["name"],
                    tr("已启用" if r["enabled"] else "已停用"),
                    d.describe(r, tr),
                    str(r["hold"]) + " s",
                    tr(d.ACTIONS[r["action"]]),
                ],
                r["id"],
                TEAL if r["enabled"] else GRAY,
                1,
            )
        if table.topLevelItemCount():
            table.setCurrentItem(
                table.topLevelItem(
                    next((i for i, r in enumerate(e.rules) if r["id"] == was), 0)
                )
            )
        note.setText(
            tr("已启用")
            + " "
            + str(sum(r["enabled"] for r in e.rules))
            + " / "
            + str(len(e.rules))
        )

    fill()

    def change(what):
        item = table.currentItem()
        if not item:
            return
        r = next(x for x in e.rules if x["id"] == item.data(0, Qt.UserRole))
        if what == "edit":
            edit_rule(r)
        if what == "copy":
            edit_rule(
                dict(
                    r,
                    id=uuid.uuid4().hex,
                    version=0,
                    name=r["name"] + " 2",
                    enabled=False,
                )
            )
        if what == "toggle":
            toggle_rule(dlg.w, r)
        if what == "delete" and dlg.w.ask(tr("确认删除规则？") + "  " + r["name"]):
            e.set_rules([x for x in e.rules if x is not r])
        fill()

    table.itemDoubleClicked.connect(lambda *_: change("edit"))
    bar = frame(out)
    for action, title in [
        ("toggle", "启用 / 停用"),
        ("edit", "编辑"),
        ("copy", "复制"),
        ("delete", "删除"),
    ]:
        button(
            bar,
            tr(title),
            lambda a=action: change(a),
            "stop" if action == "delete" else "",
        )
    bar.addStretch()


def ai_panel(dlg, b):
    e = dlg.w.ops
    c = e.config
    top = frame(b)
    master = toggle(top, "启用 AI 管理", c["ai"])
    master.setObjectName("apiEnabled")
    top.addStretch()
    power_status = label(top, "", 12, TEAL, 500)
    link = frame(b, "card", True, 14, 10)
    title = frame(link)
    label(title, tr("服务连接"), 15, INK, 650, 1)
    label(title, tr("兼容 OpenAI 接口"), 12, BLUE, 500)
    url = QLineEdit(c["api_url"])
    url.setObjectName("apiEndpoint")
    url.setMaxLength(420)
    url.setPlaceholderText("https://api.example.com/v1")
    label(link, tr("服务地址 URL"), 12, GRAY)
    link.addWidget(url)
    pair = frame(link, gap=12)
    k = frame(pair, vertical=True, gap=5, stretch=1)
    label(k, "API Key", 12, GRAY)
    secret = QLineEdit()
    secret.setObjectName("apiSecret")
    secret.setEchoMode(QLineEdit.Password)
    secret.setMaxLength(1024)
    k.addWidget(secret)
    m = frame(pair, vertical=True, gap=5, stretch=1)
    label(m, tr("模型"), 12, GRAY)
    model = combo(m, [])
    model.setObjectName("apiModel")
    model.setEditable(True)
    model.setInsertPolicy(type(model).NoInsert)
    model.lineEdit().setPlaceholderText(tr("留空自动识别，或输入模型名"))
    model.lineEdit().setMaxLength(128)
    model.setEditText(c["model"])
    options = frame(link)
    remember = toggle(
        options, "使用系统凭据库保存 API Key", bool(c["api_slot"]) or not e.session_key
    )
    options.addStretch()
    status = label(link, "", 13, GRAY, wrap=True)
    checks = frame(link)
    phases = [label(checks, "", 12, GRAY, 500) for _ in range(3)]
    checks.addStretch()
    flag = {
        "busy": False,
        "dirty": False,
        "passed": e.verified and time.monotonic() < e.expires,
        "error": False,
    }

    def indicators():
        waiting = flag["busy"]
        msg = e.ai_state if waiting else ""
        if flag["passed"]:
            completed = 3
        elif waiting and msg == "密钥验证通过 · 正在测试模型":
            completed = 2
        elif waiting and msg == "网络可达 · 正在验证密钥":
            completed = 1
        else:
            completed = 0
        for i, (name, badge) in enumerate(zip(("网络", "密钥", "模型"), phases)):
            ok = i < completed
            checking = waiting and i == completed
            badge.setText(("✓ " if ok else "… " if checking else "○ ") + tr(name))
            badge.setStyleSheet(
                "font-size:12px;color:"
                + tone(TEAL if ok else BLUE if checking else GRAY)
            )
        status.setStyleSheet(
            "font-size:12px;color:"
            + tone(RED if flag["error"] else TEAL if flag["passed"] else GRAY)
        )

    def fill():
        power_status.setText(
            tr(ai.MODES[c["review_mode"]]) if c["ai"] else tr("已关闭")
        )
        indicators()
        stored = bool(c["api_slot"] or e.session_key)
        forget.setEnabled(stored and not flag["busy"])
        secret.setPlaceholderText(
            tr("已配置，留空沿用")
            if stored and url.text() == c["api_url"]
            else tr("请输入 API Key")
        )
        master.setEnabled(not flag["busy"] and not flag["dirty"] and e.verified)

    def power(v):
        if v and not dlg.w.ask(
            tr(
                "启用当前审核模式？模型将收到脱敏数值、规则条件与分析偏好。请勿在偏好中输入敏感信息。"
            )
        ):
            master.setChecked(False)
            return
        e.configure(ai=v)
        fill()

    def invalidate(*_):
        flag.update(dirty=True, passed=False, error=False)
        if master.isChecked():
            master.setChecked(False)
        fill()
        status.setText(tr("配置已变更，请重新测试"))

    def url_changed(*_):
        secret.clear()
        invalidate()

    def lock(busy):
        flag["busy"] = busy
        for widget in (
            url,
            model,
            secret,
            test,
            remember,
            advanced,
            mode.parentWidget(),
        ):
            widget.setEnabled(not busy)
        fill()

    def finish(name, models, msg):
        if not isValid(status):
            return
        model.blockSignals(True)
        model.clear()
        model.addItems(models)
        model.setEditText(name)
        model.blockSignals(False)
        url.setText(c["api_url"])
        secret.clear()
        flag.update(dirty=False, passed=True, error=False)
        lock(False)
        status.setText(tr(msg))

    def error(msg):
        if isValid(status):
            master.setChecked(c["ai"])
            flag.update(passed=False, error=True)
            lock(False)
            status.setText(tr(msg))

    def check():
        flag.update(passed=False, error=False)
        lock(True)
        status.setText(tr("正在测试 HTTPS 连接"))
        e.test_api(
            url.text(),
            model.currentText(),
            secret.text(),
            remember.isChecked(),
            finish,
            error,
        )

    def remove():
        if not dlg.w.ask(tr("移除已保存的 API Key 并关闭 AI 管理？")):
            return
        master.setChecked(False)
        secret.clear()
        e.forget_api()
        invalidate()
        status.setText(tr("请填写 API Key"))

    forget = button(options, tr("移除密钥"), remove, "link")
    test = button(checks, tr("测试并保存"), check, "primary", "refresh")
    test.setAccessibleName(tr("测试连接"))
    master.toggled.connect(power)
    url.textEdited.connect(url_changed)
    secret.textEdited.connect(invalidate)
    model.currentTextChanged.connect(invalidate)
    remember.toggled.connect(invalidate)
    status.setText(
        tr(
            e.ai_result
            or (
                "上次测试通过，分析前将重新验证。"
                if e.verified
                else "测试将发出一次简短模型请求，可能消耗少量额度。"
            )
        )
    )
    fill()
    mode = frame(b, "settingGroup", True, 12, 8)
    header = frame(mode)
    label(header, tr("审核模式"), 14, INK, 600, 1)
    label(header, tr("切换后撤销待执行操作"), 12, GRAY)
    choices = frame(mode, gap=5)
    items = {}
    help_text = {
        "manual": "人工决定每次处置。仅在你点击「分析事件」时请求模型。",
        "assisted": "AI 自动复核低风险事件。涉及退出、风险升高、证据不足或规则要求人工确认时交给你。",
        "autonomous": "AI 可复核低、中风险事件。仅对明确授权且持续高风险的受管任务，在宽限期后请求正常退出。",
    }

    def select(key):
        old = c["review_mode"]
        if (
            key == "autonomous"
            and old != key
            and not dlg.w.ask(
                tr(
                    "启用完全自主运行？仅当规则与本次任务均授权、AI 建议退出且通过本地核验时，才在宽限期后请求正常退出。不会强制结束或提权。"
                )
            )
        ):
            key = old
        e.configure(review_mode=key)
        for name, item in items.items():
            item.setChecked(name == key)
            item.setObjectName("primary" if name == key else "")
            item.style().unpolish(item)
            item.style().polish(item)
        description.setText(tr(help_text[key]))
        fill()

    for key, name in ai.MODES.items():
        control = button(choices, tr(name), lambda value=key: select(value))
        control.setCheckable(True)
        control.setProperty("reviewChoice", key)
        control.setAccessibleName(tr(name))
        choices.setStretchFactor(control, 1)
        items[key] = control
    description = label(mode, "", 12, INK, wrap=True)
    select(c["review_mode"])
    toggle(mode, "弹出 AI 分析结果", c["ai_popup"], lambda v: e.configure(ai_popup=v))
    advanced = QFrame()
    options_row = frame(b)
    label(
        options_row, tr("分析内容不含 SSH 凭据、命令或目录。"), 12, GRAY, 400, 1, True
    )
    expand = button(
        options_row,
        tr("更多设置"),
        lambda: advanced.setVisible(advanced.isHidden()),
        "link",
    )
    expand.setCheckable(True)
    expand.toggled.connect(lambda on: expand.setText(tr("收起" if on else "更多设置")))
    b.addWidget(advanced)
    advanced.hide()
    details = layout(advanced, True, 0, 9)
    timeout = spin(details, "单次调用超时", c["timeout"], 10, 120, "秒")
    limit = spin(details, "每小时分析上限", c["budget"], 1, 120, "次")
    timeout.valueChanged.connect(lambda v: e.configure(timeout=v))
    limit.valueChanged.connect(lambda v: e.configure(budget=v))
    label(
        details,
        tr(
            "仅处理授权规则。模型离线、证据不完整或输出不合规时保留人工复核，不执行退出。"
        ),
        12,
        GRAY,
        wrap=True,
    )
    label(details, tr("分析提示词偏好"), 14, INK, 600)
    hint = QPlainTextEdit()
    hint.setPlainText(c["hint"])
    hint.setFixedHeight(74)
    hint.setPlaceholderText(tr("例如，优先说明资源回落趋势和样本是否充足。"))
    details.addWidget(hint)
    hint_state = label(details, "", 12, GRAY, wrap=True)
    hint_state.hide()

    def apply_hint():
        try:
            e.configure(hint=hint.toPlainText())
            hint_state.hide()
        except ValueError as exc:
            hint_state.setText(tr(str(exc)))
            hint_state.show()

    hint.textChanged.connect(apply_hint)

    def inspect():
        p, body, footer = dialog(dlg, "审核提示词", 710, 565)
        selector = combo(body, [("review", "异常审核"), ("draft", "规则草案")])
        preview = QPlainTextEdit()
        preview.setReadOnly(True)
        preview.setPlainText(ai.SYSTEM)
        selector.currentIndexChanged.connect(
            lambda i: preview.setPlainText(ai.DRAFT if i else ai.SYSTEM)
        )
        body.addWidget(preview, 1)
        label(
            body,
            tr(
                "只接受预定义动作。风险和置信度需通过本地规则校验，模型文本不会作为命令执行。"
            ),
            12,
            GRAY,
            wrap=True,
        )
        footer.addStretch()
        button(footer, tr("关闭"), p.accept, "primary")
        run_dialog(p)

    exp = frame(details)
    label(exp, tr("偏好会发给模型，请勿填写敏感信息。"), 12, GRAY, 400, 1, True)
    button(exp, tr("查看提示词"), inspect, "link")

    def refresh():
        if flag["busy"] and "analysis" not in e.busy:
            lock(False)
        if status.isVisible() and flag["busy"]:
            indicators()
            if e.ai_state:
                status.setText(tr(e.ai_state))

    tick = QTimer(dlg)
    tick.timeout.connect(refresh)
    tick.start(350)
    refresh()
    b.addStretch()


def build(dlg, page):
    e = dlg.w.ops
    storage(dlg, page("采样与存储"))
    policy(dlg, page("管理规则"))
    ai_panel(dlg, page("AI 管理"))
    out = page("异常提醒")
    label(out, tr("通知方式"), 15, INK, 650)
    modes = frame(out, "settingGroup", True, (14, 11, 14, 11), 8)
    for index, (key, title, help_text) in enumerate(
        (
            ("popup", "应用内弹窗", "窗口打开时在右下角显示 5 秒，悬停可暂停。"),
            (
                "system_popup",
                "系统通知",
                "最小化到任务栏或收至系统托盘时使用系统通知。",
            ),
            (
                "system_private",
                "隐藏系统通知详情",
                "仅显示提醒类型，服务器与任务详情保留在通知中心。",
            ),
        )
    ):
        if index:
            line(modes)
        row = frame(modes, gap=15)
        control = toggle(
            row, title, e.config[key], lambda v, k=key: e.configure(**{k: v})
        )
        control.setObjectName("ops/" + key)
        control.setMinimumWidth(166)
        control.setAccessibleDescription(tr(help_text))
        label(row, tr(help_text), 12, GRAY, 400, 1, wrap=True)
    label(
        out,
        tr("关闭弹窗不影响通知中心。系统横幅及停留时间由操作系统控制。"),
        12,
        GRAY,
        wrap=True,
    )
    line(out)
    label(out, tr("提醒类别"), 15, INK, 650)
    for key, title in (
        ("POLICY", "资源规范异常"),
        ("ANALYSIS", "AI 分析完成"),
        ("OPERATION", "操作失败"),
    ):
        control = toggle(
            out,
            title,
            dlg.w.preferences.value("notify/" + key, True, type=bool),
            lambda v, k=key: dlg.w.preferences.setValue("notify/" + k, v),
        )
        control.setObjectName("notify/" + key)
    label(
        out,
        tr(
            "AI 结果还需在 AI 管理中启用弹窗。已读与清空通知不会改变复核状态或删除处置记录。"
        ),
        13,
        GRAY,
        wrap=True,
    )
    out.addStretch()
