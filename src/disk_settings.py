"""Per SSH endpoint disk alarm policy and a live, non-blocking mount picker."""

import json
import math
from dataclasses import asdict, dataclass

from i18n import tr


@dataclass(frozen=True)
class Policy:
    enabled: bool = True
    limit: float = 5
    minimum: int = 0
    samples: int = 3
    mounts: tuple | None = None

    def evaluate(self, disks, complete):
        from telemetry import disk_condition

        unique = {
            d[0]: d
            for d in disks
            if isinstance(d, (list, tuple)) and d and isinstance(d[0], str)
        }
        if self.mounts is None:
            selected = list(unique.values())
            full = complete and len(unique) == len(disks)
        else:
            # An unrelated inaccessible mount cannot block an explicit selection.
            selected = [unique.get(m, (m, None, None)) for m in self.mounts]
            full = True
        hit, low = disk_condition(selected, full, self.limit, self.minimum)
        if not self.enabled:
            hit = False
        elif self.minimum > len(selected) or not selected:
            hit = None
        return hit, low, len(selected)


def policy_key(key):
    return "alerts/hosts/" + str(key) if key else "alerts/defaultDisk"


def load(prefs, key=None):
    try:
        previous = Policy(
            limit=min(100000, max(0, prefs.value("alerts/free", 5, type=float))),
            minimum=min(128, max(0, prefs.value("alerts/diskCount", 0, type=int))),
            samples=min(100, max(1, prefs.value("alerts/samples", 3, type=int))),
        )
    except (ValueError, TypeError, OverflowError):
        previous = Policy()
    for candidate in (None, key) if key else (None,):
        try:
            raw = prefs.value(policy_key(candidate), "")
            if not raw:
                continue
            data = json.loads(raw)
            mounts = data.get("mounts") if candidate else None
            if mounts is not None:
                if (
                    not isinstance(mounts, list)
                    or not 1 <= len(mounts) <= 128
                    or not all(isinstance(m, str) and 0 < len(m) <= 512 for m in mounts)
                ):
                    continue
                mounts = tuple(dict.fromkeys(mounts))
            size, num, required = (
                float(data["limit"]),
                int(data["minimum"]),
                int(data["samples"]),
            )
            if (
                math.isfinite(size)
                and 0 <= size <= 100000
                and 0 <= num <= 128
                and 1 <= required <= 100
            ):
                previous = Policy(
                    data.get("enabled") is True, size, num, required, mounts
                )
        except (
            KeyError,
            AttributeError,
            ValueError,
            TypeError,
            OverflowError,
            RecursionError,
        ):
            continue
    return previous


def save(prefs, key, policy):
    if policy.mounts is not None and not policy.mounts:
        raise ValueError("请至少选择一块磁盘")
    prefs.setValue(policy_key(key), json.dumps(asdict(policy), ensure_ascii=False))


def build(dlg, box, setting):
    from PySide6.QtCore import Qt, QTimer, QSize
    from PySide6.QtGui import QColor, QPainter
    from PySide6.QtWidgets import (
        QCheckBox,
        QComboBox,
        QDoubleSpinBox,
        QHeaderView,
        QSpinBox,
        QTreeWidget,
        QTreeWidgetItem,
        QStyledItemDelegate,
    )
    from host_charts import capacity
    from notifications import Event
    from visual import BLUE, GRAY, INK, RED, TEAL, button, frame, label, line, tone

    w = dlg.w
    prefs = w.preferences
    nodes = [None, *w.nodes]
    top = frame(box)
    label(top, tr("服务器硬盘"), 14, INK, 650)
    host = QComboBox()
    host.setObjectName("diskHost")
    host.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
    host.addItem(tr("全局默认"))
    for n in w.nodes:
        host.addItem(n.server.display)
    host.setCurrentIndex(nodes.index(w.filter) if w.filter in nodes else 0)
    top.addWidget(host, 1)
    reset = button(top, tr("沿用全局配置"), lambda: restore(), "link")
    bar = frame(box)
    enabled = QCheckBox(tr("硬盘空间预警"))
    enabled.setObjectName("diskEnabled")
    bar.addWidget(enabled, 1)
    scope = QComboBox()
    scope.setObjectName("diskScope")
    scope.addItems([tr("全部可写盘"), tr("手动选择")])
    bar.addWidget(scope)

    class Usage(QStyledItemDelegate):
        """One painter for the whole column, including large disk lists."""

        def sizeHint(self, opt, index):
            size = super().sizeHint(opt, index)
            return QSize(max(size.width(), 152), size.height())

        def paint(self, painter, opt, index):
            ratio = index.data(Qt.UserRole)
            if ratio is None or opt.rect.width() < 108:
                super().paint(painter, opt, index)
                return
            painter.save()
            painter.setRenderHint(QPainter.Antialiasing)
            area = opt.rect.adjusted(7, 0, -8, 0)
            text_width = max(57, opt.fontMetrics.horizontalAdvance("100.0%") + 6)
            width = max(16, area.width() - text_width)
            x, y = area.x(), area.center().y() - 3
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(123, 148, 192, 45))
            painter.drawRoundedRect(x, y, width, 6, 3, 3)
            color = QColor(tone(index.data(Qt.UserRole + 1) or BLUE))
            portion = min(width, max(0, round(width * ratio)))
            if portion:
                painter.setBrush(color)
                painter.drawRoundedRect(x, y, portion, 6, 3, 3)
            painter.setPen(QColor(tone(INK)))
            painter.setFont(opt.font)
            painter.drawText(area, Qt.AlignRight | Qt.AlignVCenter, index.data())
            painter.restore()

    table = QTreeWidget()
    table.setItemDelegateForColumn(1, Usage(table))
    table.setSelectionMode(QTreeWidget.NoSelection)
    table.setObjectName("diskMounts")
    table.setRootIsDecorated(False)
    table.setUniformRowHeights(True)
    table.setAlternatingRowColors(True)
    table.setHeaderLabels([tr("挂载点 / 设备"), tr("已用"), tr("可用空间"), tr("状态")])
    for i in range(4):
        table.header().setSectionResizeMode(
            i, QHeaderView.ResizeToContents if i else QHeaderView.Stretch
        )
    table.header().setStretchLastSection(False)
    table.header().setMinimumSectionSize(68)
    table.setStyleSheet("QTreeWidget::item{height:31px;}")
    box.addWidget(table)
    note = label(box, "", 12, GRAY, wrap=True)
    threshold = setting(box, "磁盘可用空间低于", QDoubleSpinBox())
    threshold.setObjectName("alerts/free")
    threshold.setRange(0, 100000)
    threshold.setDecimals(1)
    threshold.setSingleStep(0.1)
    threshold.setSpecialValueText(tr("仅剩 0 B"))
    threshold.setSuffix(" GiB")
    row = frame(box)
    label(row, tr("满足条件的磁盘数"), 13, INK, 500, 1)
    quota = QComboBox()
    quota.addItems([tr("全部选中盘"), tr("至少")])
    count = QSpinBox()
    count.setRange(1, 128)
    count.setObjectName("alerts/diskCount")
    row.addWidget(quota)
    row.addWidget(count)
    samples = setting(box, "连续满足", QSpinBox())
    samples.setObjectName("diskSamples")
    samples.setRange(1, 100)
    samples.setSuffix(" " + tr("次采样"))
    group = frame(box, "settingGroup", pad=10)
    summary = label(group, "", 13, BLUE, 600, wrap=True)
    summary.setObjectName("diskSummary")
    line(box)
    label(box, tr("GPU 显存预警"), 14, INK, 650)
    selected = None
    loading = False
    last = None

    def node():
        return nodes[host.currentIndex()]

    def key():
        return w.log_key(node()) if node() else None

    def values():
        return Policy(
            enabled.isChecked(),
            threshold.value(),
            count.value() if quota.currentIndex() else 0,
            samples.value(),
            selected,
        )

    def refresh(force=False):
        nonlocal last
        n = node()
        active = n is not None and n.active
        disks = n.host.disks if active else []
        complete = active and n.host.disk_complete
        rule = values()
        streak = w.training.resource.get((n, Event.DISK), 0)
        signature = (n, active, repr(disks), complete, rule, streak)
        if not force and last == signature:
            return
        last = signature
        hit, low, amount = rule.evaluate(disks, complete)
        under = {r[0] for r in low}
        mounts = {d[0]: d for d in disks}
        for m in selected or ():
            mounts.setdefault(m, None)
        scope.setVisible(n is not None)
        scope.setEnabled(bool(mounts))
        reset.setVisible(n is not None)
        reset.setEnabled(bool(prefs.value(policy_key(key()), "")))
        table.setVisible(bool(mounts))
        table.setFixedHeight(36 + min(len(mounts), 5) * 32)
        table.blockSignals(True)
        try:
            offset = table.verticalScrollBar().value()
            if table.topLevelItemCount() != len(mounts):
                table.clear()
            for index, (m, d) in enumerate(mounts.items()):
                checked = selected is None or m in selected
                data = (
                    d
                    and len(d) >= 3
                    and d[1] is not None
                    and d[2]
                    and 0 <= d[1] <= d[2]
                )
                usage = (d[3] if len(d) >= 4 else d[2] - d[1]) / d[2] if data else 0
                state = (
                    "已排除"
                    if not checked
                    else "-"
                    if not data
                    else "已满"
                    if not d[1]
                    else "低于阈值"
                    if m in under
                    else "正常"
                )
                name = m + ("   ·   " + d[4] if data and len(d) > 4 and d[4] else "")
                item = table.topLevelItem(index) or QTreeWidgetItem(table)
                for col, value in enumerate(
                    [
                        name,
                        f"{usage:.1%}" if data else "-",
                        capacity(d[1]) if data else "-",
                        tr(state),
                    ]
                ):
                    item.setText(col, value)
                item.setData(0, Qt.UserRole, m)
                item.setData(1, Qt.UserRole, usage if data else None)
                item.setData(
                    1,
                    Qt.UserRole + 1,
                    GRAY if not checked else RED if m in under else BLUE,
                )
                item.setCheckState(0, Qt.Checked if checked else Qt.Unchecked)
                item.setForeground(
                    3,
                    QColor(
                        tone(
                            (RED if m in under else TEAL) if data and checked else GRAY
                        )
                    ),
                )
            table.verticalScrollBar().setValue(offset)
        finally:
            table.blockSignals(False)
        note.setText(
            tr("仅统计可写文件系统，重复挂载只计一次。新挂载的磁盘自动加入。")
            if selected is None
            else tr("仅勾选的磁盘参与预警，缺失值显示为 -，不计为 0 B。")
        )
        count.setVisible(bool(quota.currentIndex()))
        for control in (threshold, quota, count, samples):
            control.setEnabled(rule.enabled)
        if not rule.enabled:
            status = tr("硬盘空间预警已关闭")
        elif n is None:
            status = tr("每台服务器独立判断。可在上方选择服务器单独设置。")
        elif not active or not amount:
            status = tr("等待服务器采样")
        elif rule.minimum > amount:
            status = tr("已选磁盘数量不足，请调整条件。")
        elif hit is None:
            status = tr("等待完整采样")
        elif hit:
            status = (
                tr("已触发预警，恢复前不再重复提醒")
                if streak >= rule.samples
                else tr("连续满足 {0} / {1} 次").format(streak, rule.samples)
            )
        else:
            status = tr("未触发预警") if low else tr("空间正常")
        summary.setText(
            (
                tr("{0} / {1} 块磁盘空间不足").format(len(low), amount) + "   ·   "
                if n and amount
                else ""
            )
            + status
        )

    def reset_counts():
        for n in w.nodes:
            if n is node() or (
                node() is None and not prefs.value(policy_key(w.log_key(n)), "")
            ):
                w.training.resource.pop((n, Event.DISK), None)

    def changed(*_):
        if loading:
            return
        save(prefs, key(), values())
        reset_counts()
        refresh(True)

    def sync(*_):
        nonlocal selected, loading
        loading = True
        rule = load(prefs, key())
        selected = rule.mounts
        enabled.setChecked(rule.enabled)
        threshold.setValue(rule.limit)
        quota.setCurrentIndex(int(rule.minimum > 0))
        count.setValue(max(rule.minimum, 1))
        samples.setValue(rule.samples)
        scope.setCurrentIndex(int(selected is not None))
        loading = False
        refresh(True)

    def restore():
        if node():
            prefs.remove(policy_key(key()))
            reset_counts()
            sync()

    def pick(*_):
        nonlocal selected
        if loading:
            return
        selected = (
            None
            if not scope.currentIndex()
            else tuple(
                table.topLevelItem(i).data(0, Qt.UserRole)
                for i in range(table.topLevelItemCount())
            )
            or None
        )
        changed()

    def check(*_):
        nonlocal selected
        if loading:
            return
        items = [table.topLevelItem(i) for i in range(table.topLevelItemCount())]
        chosen = tuple(
            it.data(0, Qt.UserRole) for it in items if it.checkState(0) == Qt.Checked
        )
        if not chosen or len(chosen) > 128:
            refresh(True)
            summary.setText(tr("请选择 1 至 128 块磁盘"))
            return
        selected = chosen
        scope.blockSignals(True)
        scope.setCurrentIndex(1)
        scope.blockSignals(False)
        changed()

    host.currentIndexChanged.connect(sync)
    scope.currentIndexChanged.connect(pick)
    enabled.toggled.connect(changed)
    for signal in (
        threshold.valueChanged,
        quota.currentIndexChanged,
        count.valueChanged,
        samples.valueChanged,
    ):
        signal.connect(changed)
    table.itemChanged.connect(check)
    sync()
    timer = QTimer(dlg)
    timer.timeout.connect(lambda: refresh() if host.isVisible() else None)
    timer.start(2000)
