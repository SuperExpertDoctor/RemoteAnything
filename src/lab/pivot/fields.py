"""Field library and drag targets. Every drag operation also has a menu path."""

from __future__ import annotations

from PySide6.QtCore import QMimeData, QSize, Qt
from PySide6.QtGui import QColor, QDrag, QIcon, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QStyledItemDelegate,
    QStyleOptionViewItem,
    QWidget,
)

from i18n import tr
from visual import (
    BLUE,
    GRAY,
    INK,
    TEAL,
    VIOLET,
    button,
    clear,
    frame,
    icon,
    label,
    layout,
    tone,
)

from .model import AXES, display, field_title

MIME = "application/x-remoteanything-dimension"
COLORS = {"rows": BLUE, "cols": VIOLET, "layers": TEAL, "filters": "#BD7015"}
ICONS = {"rows": "tasks", "cols": "all", "layers": "layers", "filters": "filter"}


def start_drag(src, key):
    mime = QMimeData()
    mime.setData(MIME, key.encode())
    drag = QDrag(src)
    drag.setMimeData(mime)
    drag.setPixmap(icon("layers", BLUE, 24).pixmap(24, 24))
    drag.exec(Qt.MoveAction)
    drag.deleteLater()


class Palette(QListWidget):
    def __init__(self):
        super().__init__()
        self.setDragEnabled(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setFrameShape(QFrame.NoFrame)
        self.setStyleSheet(
            "QListWidget{background:transparent;outline:0;border:none;}QListWidget::item{padding:2px 5px;border-radius:5px;}QListWidget::item:selected,QListWidget::item:hover{background:rgba(55,89,219,24);color:"
            + tone(BLUE)
            + ";}"
        )
        self.setMinimumSize(90, 40)
        self.setTextElideMode(Qt.ElideMiddle)
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Expanding)

    def keyPressEvent(self, event):
        if (
            event.key() in (Qt.Key_Space, Qt.Key_Enter, Qt.Key_Return)
            and self.currentItem() is not None
        ):
            event.accept()
            if not event.isAutoRepeat():
                self.itemClicked.emit(self.currentItem())
            return
        super().keyPressEvent(event)

    def startDrag(self, actions):
        item = self.currentItem()
        if item and item.data(Qt.UserRole):
            start_drag(self, item.data(Qt.UserRole))


class Checks(QStyledItemDelegate):
    """Paint checks consistently in light, dark and offscreen Qt styles."""

    def __init__(self, view):
        super().__init__(view)
        self.icons = []
        for on in (False, True):
            pix = QPixmap(48, 48)
            pix.fill(Qt.transparent)
            p = QPainter(pix)
            p.setRenderHint(QPainter.Antialiasing)
            color = QColor(tone(BLUE if on else GRAY))
            p.setPen(QPen(color, 3))
            p.setBrush(color if on else Qt.NoBrush)
            p.drawRoundedRect(4, 4, 40, 40, 11, 11)
            if on:
                p.setPen(QPen(Qt.white, 5, Qt.SolidLine, Qt.RoundCap))
                p.drawLine(13, 24, 21, 32)
                p.drawLine(21, 32, 35, 16)
            p.end()
            self.icons.append(QIcon(pix))
        view.setIconSize(QSize(16, 16))
        view.setItemDelegate(self)

    def initStyleOption(self, option, index):
        super().initStyleOption(option, index)
        features = QStyleOptionViewItem.ViewItemFeature
        if option.features & features.HasCheckIndicator:
            option.features = (
                option.features & ~features.HasCheckIndicator
            ) | features.HasDecoration
            option.icon = self.icons[int(option.checkState == Qt.Checked)]

    def editorEvent(self, event, model, option, index):
        return False


class Chip(QPushButton):
    def __init__(self, key, title, role):
        super().__init__()
        self.key = key
        self.origin = None
        self.setAccessibleName(title)
        self.setCursor(Qt.PointingHandCursor)
        color = tone(COLORS[role])
        self.setStyleSheet(
            "QPushButton{font-size:12px;min-height:26px;max-height:26px;border:0;border-radius:6px;padding:0 7px;color:"
            + color
            + ";background:#18"
            + color.lstrip("#")
            + ";}QPushButton:hover{border:1px solid "
            + color
            + ";}QPushButton:focus{border:1px solid "
            + color
            + ";}"
        )
        self.setText(
            self.fontMetrics().elidedText(title, Qt.ElideMiddle, 142).replace("&", "&&")
        )
        self.setIcon(icon("chevronDown", COLORS[role], 13))
        self.setIconSize(QSize(13, 13))
        self.setLayoutDirection(Qt.RightToLeft)

    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton:
            self.origin = e.position()
        super().mousePressEvent(e)

    def mouseMoveEvent(self, e):
        if (
            self.origin is not None
            and e.buttons() & Qt.LeftButton
            and (e.position() - self.origin).manhattanLength()
            > QApplication.startDragDistance()
        ):
            self.origin = None
            self.setDown(False)
            start_drag(self, self.key)
        else:
            super().mouseMoveEvent(e)


class DropZone(QFrame):
    def __init__(self, page, role):
        super().__init__()
        self.page = page
        self.role = role
        self.setAcceptDrops(True)
        self.setObjectName("dropZone")
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        row = layout(self, False, (6, 3, 3, 3), 5)
        self.heading = label(row, tr(AXES[role]), 12, COLORS[role], 650)
        self.strip = QScrollArea()
        self.strip.setFrameShape(QFrame.NoFrame)
        self.strip.setWidgetResizable(True)
        self.strip.setFixedHeight(39)
        self.strip.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.strip.setStyleSheet(
            "QScrollArea{background:transparent;}QScrollBar:horizontal{height:6px;margin:0;background:transparent;}QScrollBar::handle:horizontal{background:#BCC9DB;border-radius:3px;min-width:18px;}QScrollBar::add-line:horizontal,QScrollBar::sub-line:horizontal{width:0;}"
        )
        body = QWidget()
        self.box = layout(body, False, gap=4)
        self.box.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        self.strip.setWidget(body)
        body.setAutoFillBackground(False)
        self.strip.setMinimumWidth(32)
        row.addWidget(self.strip, 1)
        button(
            row, "", lambda: page.add_field(self.role), "icon", "add", tr("添加字段")
        )
        self.reset()

    def reset(self):
        self.setStyleSheet(
            "QFrame#dropZone{border:1px solid transparent;border-radius:8px;background:transparent;}"
        )

    def populate(self):
        plan = self.page.plan
        clear(self.box)
        self.chips = []
        names = getattr(plan, self.role)
        for key in names:
            title = field_title(key)
            values = plan.pick.get(key)
            if values:
                title += " · " + (
                    display(key, values[0])
                    if len(values) == 1
                    else tr("{0} 项").format(len(values))
                )
            elif self.role == "filters":
                title += " · " + tr("全部")
            if key in plan.directions:
                title += " ↑" if plan.directions[key] == 1 else " ↓"
            chip = Chip(key, title, self.role)
            chip.clicked.connect(lambda _, f=key: self.page.configure(f))
            self.chips.append(chip)
            self.box.addWidget(chip)
        if not names:
            label(self.box, tr("拖入字段"), 12, GRAY)

    def field(self, event):
        if event.source() is not None and self.page.isAncestorOf(event.source()):
            field = bytes(event.mimeData().data(MIME)).decode(errors="ignore")
            if field in self.page.dataset.dimensions(self.page.plan):
                return field

    def dragEnterEvent(self, e):
        if self.field(e):
            self.setStyleSheet(
                "QFrame#dropZone{border:1px dashed #3759DB;border-radius:8px;background:rgba(55,89,219,14);}"
            )
            e.setDropAction(Qt.MoveAction)
            e.accept()

    def dragLeaveEvent(self, e):
        self.reset()

    def dropEvent(self, e):
        key = self.field(e)
        self.reset()
        if not key:
            return
        x = e.position().x()
        index = sum(
            1
            for b in self.chips
            if b.key != key and b.mapTo(self, b.rect().center()).x() < x
        )
        e.setDropAction(Qt.MoveAction)
        e.accept()
        self.page.move_field(key, self.role, index)


class Fields(QWidget):
    def __init__(self, page):
        super().__init__()
        self.page = page
        box = layout(self, True, gap=0)
        wrap = frame(box, "card", True, (10, 12, 10, 9), 6, 1)
        top = frame(wrap, gap=4)
        label(top, tr("字段库"), 15, INK, 650, 1)
        button(top, "", page.edit_runs, "icon", "edit", tr("编辑运行维度"))
        self.search = QLineEdit()
        self.search.setClearButtonEnabled(True)
        self.search.setPlaceholderText(tr("搜索字段或 Tag"))
        self.search.textChanged.connect(self.populate)
        wrap.addWidget(self.search)
        self.names = label(wrap, "", 12, GRAY)
        self.items = Palette()
        self.items.setAccessibleName(tr("维度"))
        self.items.itemClicked.connect(lambda it: page.configure(it.data(Qt.UserRole)))
        wrap.addWidget(self.items, 5)
        bar = frame(wrap)
        self.tag_label = label(bar, "", 12, GRAY, 550, 1)
        button(bar, "", page.metrics, "icon", "controls", tr("配置指标"))
        self.tags = Palette()
        self.tag_checks = Checks(self.tags)
        self.tags.setDragEnabled(False)
        self.tags.setAccessibleName(tr("指标曲线"))
        self.tags.itemClicked.connect(lambda it: page.toggle_tag(it.data(Qt.UserRole)))
        wrap.addWidget(self.tags, 3)
        self.total = label(wrap, "", 11, GRAY, wrap=True)
        self.setMinimumWidth(155)

    def populate(self):
        data = self.page.dataset
        plan = self.page.plan
        if data is None or not plan:
            return
        search = self.search.text().casefold()
        before = (
            self.items.verticalScrollBar().value(),
            self.tags.verticalScrollBar().value(),
        )
        self.items.clear()
        self.tags.blockSignals(True)
        self.tags.clear()
        for k in data.dimensions(plan):
            title = field_title(k)
            role = plan.role(k)
            if search not in (title + " " + k).casefold():
                continue
            item = QListWidgetItem(
                icon(ICONS.get(role, "add"), COLORS.get(role, GRAY), 14), title
            )
            item.setData(Qt.UserRole, k)
            item.setSizeHint(QSize(50, 30))
            self.items.addItem(item)
        selected = {m.tag for m in plan.metrics}
        tags = [tag for tag in data.tags if search in tag.casefold()]
        for tag in sorted(tags, key=lambda t: t not in selected)[:400]:
            item = QListWidgetItem(tag)
            item.setData(Qt.UserRole, tag)
            item.setFlags(item.flags() & ~Qt.ItemIsUserCheckable)
            item.setCheckState(Qt.Checked if tag in selected else Qt.Unchecked)
            item.setSizeHint(QSize(50, 31))
            self.tags.addItem(item)
        self.tags.blockSignals(False)
        self.names.setText(tr("维度") + "   " + str(self.items.count()))
        self.tag_label.setText(tr("指标曲线") + "   " + str(len(tags)))
        self.total.setText(
            tr("{0} 次运行 · {1} 个点").format(len(data.runs), f"{data.count:,}")
        )
        self.items.verticalScrollBar().setValue(before[0])
        self.tags.verticalScrollBar().setValue(before[1])
