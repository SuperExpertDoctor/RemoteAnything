"""Dashboard preferences and alert rules, keyed by endpoint + directory."""

from PySide6.QtWidgets import (
    QDialog,
    QFormLayout,
    QCheckBox,
    QDoubleSpinBox,
    QFontComboBox,
    QComboBox,
    QScrollArea,
    QWidget,
    QLineEdit,
    QMessageBox,
    QListWidget,
    QSpinBox,
    QColorDialog,
)
from PySide6.QtGui import QColor, QFont
from dialogs import choice
from visual import frame, button, label, line, layout, GRAY, BLUE
from i18n import tr


class Form(QDialog):
    def __init__(self, w, title, caption):
        super().__init__(w)
        self.setWindowTitle(tr(title))
        self.resize(560, min(695, w.height() - 20))
        box = layout(self, True, 18, 12)
        label(box, tr(title), 19, weight=700)
        label(box, caption, 13, GRAY, wrap=True)
        area = QScrollArea()
        area.setWidgetResizable(True)
        area.setFrameShape(QScrollArea.NoFrame)
        box.addWidget(area, 1)
        panel = QWidget()
        area.setWidget(panel)
        self.body = layout(panel, True, 6, 10)
        self.form = QFormLayout()
        self.form.setVerticalSpacing(9)
        self.form.setFieldGrowthPolicy(QFormLayout.AllNonFixedFieldsGrow)
        self.body.addLayout(self.form)
        line(box)
        row = frame(box)
        row.addStretch()
        button(row, tr("取消"), self.reject)
        button(row, tr("应用"), self.accept, "primary", "save")
        self.inputs = {}

    def add(self, k, title, initial, items=None, limits=None):
        if items is not None:
            c = choice([(tr(a), b) for a, b in items], initial)
            get = c.currentData
        elif isinstance(initial, bool):
            c = QCheckBox()
            c.setChecked(initial)
            get = c.isChecked
        elif limits:
            c = QDoubleSpinBox() if isinstance(limits[0], float) else QSpinBox()
            c.setRange(*limits)
            if isinstance(c, QDoubleSpinBox):
                c.setDecimals(8)
            c.setValue(initial)
            get = c.value
        else:
            c = QLineEdit(str(initial))
            c.setMaxLength(1024)
            get = c.text
        self.form.addRow(tr(title), c)
        self.inputs[k] = get
        return c

    def collect(self):
        try:
            if self.exec():
                return {k: fn() for k, fn in self.inputs.items()}
        finally:
            self.deleteLater()


def set_style(s, tag):
    src = s.current
    opt = src.config
    style = opt.get("styles", {}).get(tag, {})
    d = Form(s.w, "指标与图表样式", tag)
    d.add("name", "显示名称", s.caption(src, tag))
    d.add("scale", "数值倍率", style.get("scale", 1), limits=(1e-8, 1e10))
    d.add("unit", "单位", style.get("unit", ""))
    d.add("digits", "有效数字", style.get("digits", 5), limits=(2, 12))
    d.add(
        "high",
        "优化方向",
        style.get(
            "high",
            not any(
                k in tag.lower()
                for k in ("loss", "err", "perplex", "wer", "mae", "rmse")
            ),
        ),
        [("越大越好", True), ("越小越好", False)],
    )
    d.add("fixed", "固定纵轴", style.get("fixed", False))
    d.add("min", "纵轴最小值", style.get("min", 0), limits=(-1e20, 1e20))
    d.add("max", "纵轴最大值", style.get("max", 1), limits=(-1e20, 1e20))
    d.add("axis", "导出横轴标题", opt.get("axis", ""))
    d.add("grid", "网格线", opt.get("grid", True))
    d.add("width", "线宽", opt.get("width", 2), limits=(1, 8))
    d.add("dpi", "PNG DPI", opt.get("dpi", 300), [("300", 300), ("600", 600)])
    d.add("ratio", "图表宽高比", opt.get("ratio", 1.75), limits=(1.0, 3.0))
    font = QFontComboBox()
    font.setCurrentFont(QFont(opt.get("font", s.w.font().family())))
    d.form.addRow(tr("导出字体"), font)
    d.inputs["font"] = lambda: font.currentFont().family()
    d.add("fontsize", "导出字号", opt.get("fontsize", 15), limits=(9, 26))
    v = d.collect()
    if not v:
        return
    if v["fixed"] and v["min"] >= v["max"]:
        QMessageBox.warning(s.w, tr("请检查配置"), tr("纵轴最大值应大于最小值"))
        return
    for k in ("grid", "axis", "font", "fontsize", "dpi", "width", "ratio"):
        opt[k] = v.pop(k)
    opt.setdefault("styles", {})[tag] = v
    s.save_view()


def set_rules(s, tag):
    src = s.current
    run = next((r for r in s.chosen(src) if (r, tag) in src.points), None)
    pairs = sorted(src.points)
    if not pairs:
        return
    d = Form(
        s.w, "指标提醒", tr("按原始值判断。历史回放、断线和首次读取不触发达标提醒。")
    )
    box = QComboBox()
    for r, t in pairs:
        box.addItem(r + "  ·  " + t)
    box.setCurrentIndex(pairs.index((run, tag)) if (run, tag) in pairs else 0)
    d.form.addRow(tr("实验与指标"), box)
    rules = src.config.get("rules", [])
    controls = {}
    defaults = {}

    def control(k, t, value, **kw):
        controls[k] = d.add(k, t, value, **kw)
        defaults[k] = value

    control("enabled", "启用规则", False)
    control("invalid", "出现 NaN 或 Inf", True)
    control("target", "目标阈值", False)
    control("high", "条件", True, items=[("≥", True), ("≤", False)])
    control("value", "阈值（原始单位）", 0.0, limits=(-1e20, 1e20))
    control("rise", "相邻记录突增", False)
    control("percent", "增幅 (%)", 50, limits=(1, 10000))
    control("best", "刷新最佳值", False)
    control("repeat", "达标连续样本数", 1, limits=(1, 100))
    control("cool", "冷却时间（秒）", 300, limits=(0, 86400))
    control("stall", "指标停止更新", True)
    control("minutes", "无更新时长（分钟）", 10, limits=(1, 1440))

    def load():
        run, selected = pairs[box.currentIndex()]
        current = next(
            (item for item in rules if (item["run"], item["tag"]) == (run, selected)),
            {},
        )
        for k, widget in controls.items():
            v = current.get(k, defaults[k])
            if isinstance(widget, QCheckBox):
                widget.setChecked(v)
            elif isinstance(widget, QComboBox):
                widget.setCurrentIndex(0 if v else 1)
            else:
                widget.setValue(v)

    box.currentIndexChanged.connect(load)
    load()
    d.add("tail", "监视训练输出文件", src.config.get("tail", False))
    d.add("output", "远端输出文件", src.config.get("output", ""))
    d.add("finish", "训练结束标志", src.config.get("finish", "Training completed"))
    label(
        d.body,
        tr("可选输出监视只检查新写入的 CUDA OOM 与结束标志，不保存输出内容。"),
        12,
        GRAY,
        wrap=True,
    )
    v = d.collect()
    if v is None:
        return
    r, t = pairs[box.currentIndex()]
    for k in ("tail", "output", "finish"):
        src.config[k] = v.pop(k)
    src.tail_state = None
    rules = [q for q in rules if (q["run"], q["tag"]) != (r, t)]
    if v["enabled"]:
        rules.append(dict(v, run=r, tag=t))
    src.config["rules"] = rules
    src.detectors.pop((r, t), None)
    s.save_view()


def settings(s):
    src = s.current
    opt = src.config
    d = Form(s.w, "日志设置", src.job.board.logdir)
    d.add(
        "mode",
        "解析方式",
        opt.get("mode", "auto"),
        [
            ("自动（优先远端）", "auto"),
            ("远端 Python 3", "remote"),
            ("本机解析 · SFTP", "sftp"),
        ],
    )
    d.add("recursive", "递归扫描子目录", opt.get("recursive", True))
    d.add(
        "interval",
        "刷新间隔（秒）",
        opt.get("interval", s.prefs.value("train/interval", 10, type=int)),
        limits=(3, 3600),
    )
    d.add(
        "sampling",
        "显示降采样",
        opt.get("sampling", "minmax"),
        [("Min-Max", "minmax"), ("LTTB", "lttb")],
    )
    d.add(
        "columns",
        "每行图表",
        opt.get("columns", 0),
        [("自动", 0)] + [(str(i), i) for i in range(1, 5)],
    )
    label(d.body, tr("扫描结果"), 15, weight=600)
    label(
        d.body,
        tr("{0} 个事件文件 · {1} 次运行 · {2} 项标量").format(
            src.files, len(src.runs), len(src.tags)
        ),
        13,
        BLUE,
    )
    listing = QListWidget()
    listing.setMinimumHeight(160)
    for r in src.runs:
        listing.addItem(
            r + "   /   " + ", ".join(t for run, t in src.points if run == r)[:600]
        )
    d.body.addWidget(listing)
    label(
        d.body,
        tr("仅展示本地保留区间。跨目录对比请在看板工具栏选择日志源。"),
        12,
        GRAY,
        wrap=True,
    )
    v = d.collect()
    if not v:
        return
    reset = any(
        v[k] != opt.get(k, default)
        for k, default in [("recursive", True), ("mode", "auto")]
    )
    opt.update(v)
    s.store(src)
    if reset:
        src.close()
        s.pool.pop(src.key, None)
        s.comparing.discard(src)
        s.current = None
    else:
        src.next = 0
    s.w.render()


def compare_sources(s):
    d = Form(
        s.w, "跨服务器对比", tr("同名指标叠加在同一张图上。仅允许选择已连接的日志源。")
    )
    choices = {}
    for n in s.w.nodes:
        if not n.active:
            continue
        for j in n.jobs:
            if j.board.mode != "launch" or j is s.current.job:
                continue
            key = str(len(choices))
            choices[key] = (n, j)
            d.add(
                key,
                n.server.name + " · " + j.board.name,
                any(q.job is j for q in s.comparing),
            )
    if not choices:
        label(d.body, tr("请先添加其他日志目录。"), 14, GRAY)
    v = d.collect()
    if v is None:
        return
    s.comparing.clear()
    for k, on in v.items():
        if not on:
            continue
        src = s.get(*choices[k])
        if src is not None and src != s.current:
            s.comparing.add(src)
        else:
            QMessageBox.warning(
                s.w, tr("跨服务器对比"), tr("日志源重复或已达到监视上限。")
            )
    s.w.render()


def edit_run(s, run):
    src = s.current
    d = Form(s.w, "实验样式", run)
    d.add("name", "显示名称", src.config.get("aliases", {}).get(run, run))
    initial = s.color(src, run)
    color = d.add("color", "颜色", initial)

    def pick():
        v = QColorDialog.getColor(QColor(color.text()), d)
        if v.isValid():
            color.setText(v.name())

    button(d.body, tr("选择颜色"), pick, "link")
    d.resize(460, 280)
    v = d.collect()
    if v:
        src.config.setdefault("aliases", {})[run] = v["name"].strip() or run
        if QColor(v["color"]).isValid():
            src.config.setdefault("colors", {})[run] = QColor(v["color"]).name()
        s.save_view()
