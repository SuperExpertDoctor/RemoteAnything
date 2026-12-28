"""Settings panels for the local collector, rules and desktop AI providers."""

import time
import uuid
from pathlib import Path

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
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
from .paths import relocate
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
    samples = pathbox(out, "进程采样数据库", c["folder"])
    logs = pathbox(out, "会话日志目录", w.journals.folder)
    copy = toggle(out, "复制旧数据并校验后切换", True)
    label(
        out,
        tr("未勾选时仅写入新目录，原采样库可在历史页只读查询。远端训练文件不受影响。"),
        12,
        GRAY,
        wrap=True,
    )
    feed = label(out, "", 13, TEAL, wrap=True)
    out.addStretch()
    bar = frame(out)
    bar.addStretch()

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
        ("days", "历史保存期限", 1, 3650, "天"),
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
        tr("正常退出仅适用于本客户端启动且明确授权的任务。其他任务进入人工复核。"),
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
            e.run_ai(ai.draft_request(txt.toPlainText()), show, msg.setText, p)

        f.addStretch()
        button(f, tr("取消"), p.reject)
        button(f, tr("生成草案"), submit, "primary")
        run_dialog(p)

    button(row, tr("AI 草案"), draft, "", "bolt")
    button(row, tr("新建规则"), lambda: edit_rule(d.rule()), "primary", "add")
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
            if (
                not r["enabled"]
                and r["action"] == "stop"
                and not dlg.w.ask(tr("允许对已授权的受管任务自动请求退出？"))
            ):
                return
            e.set_rules(
                [dict(x, enabled=not x["enabled"]) if x is r else x for x in e.rules]
            )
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
    toggle(b, "启用 AI 管理", c["ai"], lambda v: e.configure(ai=v))
    label(
        b,
        tr("关闭后停止模型调用，基础监控与管理规则继续运行。启动时仅检查本机 CLI。"),
        12,
        GRAY,
        wrap=True,
    )
    automatic = toggle(b, "持续异常时自动分析", c["auto"])

    def authorize(v):
        if v and not dlg.w.ask(
            tr(
                "向所选模型服务发送脱敏的规则阈值、持续时间和资源数值？不传账号、目录、命令与凭据。"
            )
        ):
            automatic.setChecked(False)
            return
        e.configure(auto=v)

    automatic.toggled.connect(authorize)
    toggle(b, "弹出 AI 分析结果", c["ai_popup"], lambda v: e.configure(ai_popup=v))
    timeout = spin(b, "单次调用超时", c["timeout"], 10, 120, "秒")
    limit = spin(b, "每小时分析上限", c["budget"], 1, 120, "次")
    timeout.valueChanged.connect(lambda v: e.configure(timeout=v))
    limit.valueChanged.connect(lambda v: e.configure(budget=v))
    line(b)
    label(b, tr("分析提示词偏好"), 14, INK, 600)
    hint = QPlainTextEdit()
    hint.setPlainText(c["hint"])
    hint.setFixedHeight(82)
    hint.setPlaceholderText(tr("例如，优先说明资源回落趋势和样本是否充足。"))
    b.addWidget(hint)
    hint.textChanged.connect(lambda: e.configure(hint=hint.toPlainText()[:360]))
    state = label(b, "", 13, TEAL, wrap=True)
    tick = QTimer(dlg)
    tick.timeout.connect(
        lambda: state.setText(tr(e.ai_state or ("待命" if c["ai"] else "AI 已关闭")))
    )
    tick.start(500)
    b.addStretch()


def cli_panel(dlg, b):
    e = dlg.w.ops
    row = frame(b)
    label(row, tr("默认分析工具"), 13, INK, 600)
    choice = combo(
        row, [(k, v[0]) for k, v in ai.PROVIDERS.items()], e.config["provider"]
    )
    choice.setMinimumWidth(160)

    def choose():
        cfg = e.provider(choice.currentData())
        e.configure(provider=cfg["provider"], binary=cfg["binary"], probe=cfg["probe"])

    choice.currentIndexChanged.connect(choose)
    row.addStretch()
    button(row, tr("重新识别"), e.discover, "", "refresh")
    label(
        b,
        tr(
            "测试将连接服务并请求一次简短回复，可能消耗少量额度。自动识别不会调用模型。"
        ),
        12,
        GRAY,
        wrap=True,
    )
    pane = scroll(b)
    refresh = []

    def entry(provider, title):
        row = frame(pane)
        label(row, title, 14, INK, 650)
        result = label(row, "", 12, GRAY, 500, 1, True)
        desc = label(pane, "", 12, GRAY, wrap=True)

        def path():
            cfg = e.provider(provider)
            p, inside, bar = dialog(dlg, "指定 CLI", 623, 344)
            lineedit = QLineEdit(cfg["binary"])
            lineedit.setPlaceholderText(tr("留空自动读取 PATH"))
            r = frame(inside)
            r.addWidget(lineedit, 1)

            def select():
                location, _ = QFileDialog.getOpenFileName(p, tr("选择程序"))
                if location:
                    lineedit.setText(location)

            button(r, tr("浏览"), select)
            host = edit(inside, "HTTPS 检测域名", cfg["probe"], "留空使用服务默认地址")
            label(
                inside,
                tr("请仅选择受信任的本机程序。测试会调用其登录配置。"),
                12,
                GRAY,
                wrap=True,
            )
            inside.addStretch()

            def save():
                profiles = e.config.get("cli", {}).copy()
                profiles[provider] = {
                    "binary": lineedit.text().strip(),
                    "probe": host.text().strip(),
                }
                e.configure(
                    cli=profiles,
                    **(profiles[provider] if provider == e.config["provider"] else {}),
                )
                e.discover(provider)
                p.accept()

            bar.addStretch()
            button(bar, tr("取消"), p.reject)
            button(bar, tr("保存"), save, "primary")
            run_dialog(p)

        setpath = button(row, "", path, "icon", "settings", tr("指定 CLI"))
        test = button(
            row, tr("测试连接"), lambda: e.test_provider(provider), "", "network"
        )

        last = None

        def update():
            nonlocal last
            state = dict(e.cli_state.get(provider, {}))
            busy = any((action, provider) in e.busy for action in ("scan", "check"))
            if last == (state, busy):
                return
            last = state, busy
            ready = state.get("ok")
            result.setText(
                tr(state.get("stage", "等待识别"))
                + (f" · {state['seconds']:.1f}s" if ready else "")
            )
            color = (
                TEAL
                if ready
                else BLUE
                if busy
                else GRAY
                if state.get("usable") and not state.get("error")
                else RED
            )
            result.setStyleSheet(f"color:{tone(color)};font-size:12px;font-weight:600;")
            desc.setText(
                "   ·   ".join(
                    v
                    for v in (
                        state.get("version"),
                        state.get("host") if ready else "",
                        state.get("path"),
                    )
                    if v
                )
                or tr("可手动指定安装位置")
            )
            setpath.setEnabled(not busy)
            test.setEnabled(bool(state.get("path")) and not busy)

        update()
        refresh.append(update)
        line(pane)

    for k, v in ai.PROVIDERS.items():
        entry(k, v[0])
    pane.addStretch()
    timer = QTimer(dlg)
    timer.timeout.connect(
        lambda: [fn() for fn in refresh] if choice.isVisible() else None
    )
    timer.start(380)


def build(dlg, page):
    e = dlg.w.ops
    storage(dlg, page("采样与存储"))
    policy(dlg, page("管理规则"))
    ai_panel(dlg, scroll(page("AI 管理")))
    cli_panel(dlg, page("CLI 与连接测试"))
    out = page("异常提醒")
    toggle(
        out,
        "显示前台弹窗与托盘系统通知",
        e.config["popup"],
        lambda v: e.configure(popup=v),
    )
    for key, title in (
        ("POLICY", "资源规范异常"),
        ("ANALYSIS", "AI 分析完成"),
        ("OPERATION", "操作失败"),
    ):
        toggle(
            out,
            title,
            dlg.w.preferences.value("notify/" + key, True, type=bool),
            lambda v, k=key: dlg.w.preferences.setValue("notify/" + k, v),
        )
    label(
        out,
        tr(
            "前台使用应用通知，最小化后发送系统通知。已读与清空消息不会删除历史或处置记录。"
        ),
        13,
        GRAY,
        wrap=True,
    )
    out.addStretch()
