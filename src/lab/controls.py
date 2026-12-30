"""Responsive controls shared by the desktop experiment pages."""

from PySide6.QtCore import Qt, QRectF, QEvent, QPointF
from PySide6.QtGui import QColor, QPen, QPainter
from PySide6.QtWidgets import QStyledItemDelegate, QStyle
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QDialog,
    QFrame,
    QHeaderView,
    QPlainTextEdit,
    QScrollArea,
    QSizePolicy,
    QTableWidget,
    QTableWidgetItem,
    QWidget,
)
from i18n import tr
from visual import BLUE, GRAY, INK, button, frame, label, layout, tone


class Rows(QStyledItemDelegate):
    """Use the same row highlights and checks in every native desktop theme."""

    def paint(self, p, opt, index):
        from .charts import shade
        from visual import icon, DARK

        p.save()
        p.setRenderHint(QPainter.Antialiasing)
        box = opt.rect
        if opt.state & QStyle.State_Selected:
            p.fillRect(box, QColor("#283D64" if DARK else "#EAF0FF"))
        elif opt.state & QStyle.State_MouseOver:
            p.fillRect(box, shade(BLUE, 16))
        elif index.row() % 2:
            p.fillRect(box, shade(GRAY, 8))
        p.setPen(shade(GRAY, 36))
        p.drawLine(box.bottomLeft(), box.bottomRight())
        flag = index.data(Qt.CheckStateRole)
        left = box.left() + 9
        if flag is not None:
            r = QRectF(left, box.center().y() - 7, 15, 15)
            on = flag == Qt.Checked.value
            p.setPen(QPen(shade(BLUE if on else GRAY, 210 if on else 128), 1))
            p.setBrush(shade(BLUE) if on else Qt.NoBrush)
            p.drawRoundedRect(r, 4, 4)
            if on:
                p.setPen(QPen(QColor("white"), 1.7, Qt.SolidLine, Qt.RoundCap))
                p.drawLine(
                    r.topLeft() + QPointF(3, 7.5), r.topLeft() + QPointF(6, 10.5)
                )
                p.drawLine(r.topLeft() + QPointF(6, 10.5), r.topLeft() + QPointF(12, 4))
            left += 24
        title, sep, sub = (index.data() or "").partition("\n")
        right = box.right() - 7
        if (
            index.model().parent().objectName() == "metricMapping"
            and 0 < index.column() < index.model().columnCount() - 1
        ):
            icon("chevronDown", GRAY, 14).paint(
                p, right - 15, box.center().y() - 7, 14, 14
            )
            right -= 20
        if title:
            f = index.data(Qt.FontRole) or opt.font
            f.setPixelSize(13)
            if sep:
                f.setWeight(f.Weight.DemiBold)
            p.setFont(f)
            p.setPen(
                index.data(Qt.ForegroundRole).color()
                if index.data(Qt.ForegroundRole)
                else shade(INK)
            )
            width = max(0, right - left)
            p.drawText(
                left,
                box.center().y() - (20 if sep else 11),
                width,
                22,
                Qt.AlignVCenter,
                p.fontMetrics().elidedText(title, Qt.ElideMiddle, width),
            )
            if sep:
                f.setPixelSize(11)
                f.setWeight(f.Weight.Normal)
                p.setFont(f)
                p.setPen(shade(GRAY))
                p.drawText(
                    left,
                    box.center().y() + 2,
                    width,
                    20,
                    Qt.AlignVCenter,
                    p.fontMetrics().elidedText(sub, Qt.ElideMiddle, width),
                )
        p.restore()

    def editorEvent(self, event, model, option, index):
        flag = index.data(Qt.CheckStateRole)
        if (
            flag is not None
            and event.type() == QEvent.MouseButtonRelease
            and event.button() == Qt.LeftButton
            and event.position().x() < option.rect.left() + 33
        ):
            return model.setData(
                index,
                Qt.Unchecked.value if flag == Qt.Checked.value else Qt.Checked.value,
                Qt.CheckStateRole,
            )
        return super().editorEvent(event, model, option, index)


def combo(box, items, current=None, callback=None, *, name="", width=None, stretch=1):
    c = QComboBox()
    c.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
    c.setMinimumContentsLength(1)
    c.setMinimumWidth(58)
    c.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
    if width:
        # An Ignored policy reserves zero layout space for a fixed combo.
        c.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Preferred)
        c.setFixedWidth(width)
    if name:
        c.setAccessibleName(tr(name))
    for code, title in items:
        c.addItem(str(title), code)
    if current is not None and c.findData(current) >= 0:
        c.setCurrentIndex(c.findData(current))
    if callback:
        c.activated.connect(lambda _: callback(c.currentData()))
    if box is not None:
        box.addWidget(c, stretch)
    return c


def tag_combo(box, items, current="", hint="选择指标"):
    c = combo(box, items, current, name=hint)
    c.setEditable(True)
    c.setInsertPolicy(QComboBox.NoInsert)
    c.lineEdit().setPlaceholderText(tr(hint))
    c.completer().setFilterMode(Qt.MatchContains)
    c.completer().setCaseSensitivity(Qt.CaseInsensitive)
    c.lineEdit().setCursorPosition(0)
    return c


def table(box, titles, stretch=0, heights=38):
    t = QTableWidget(0, len(titles))
    t.setItemDelegate(Rows(t))
    t.setFrameShape(QFrame.NoFrame)
    t.setShowGrid(False)
    t.setHorizontalHeaderLabels(titles)
    t.setSelectionBehavior(QAbstractItemView.SelectRows)
    t.setSelectionMode(QAbstractItemView.SingleSelection)
    t.setEditTriggers(QAbstractItemView.NoEditTriggers)
    t.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
    t.setHorizontalScrollMode(QAbstractItemView.ScrollPerPixel)
    t.setWordWrap(False)
    t.setTextElideMode(Qt.ElideMiddle)
    t.verticalHeader().hide()
    t.verticalHeader().setDefaultSectionSize(heights)
    t.horizontalHeader().setMinimumSectionSize(48)
    t.horizontalHeader().setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
    t.horizontalHeader().setDefaultSectionSize(125)
    t.horizontalHeader().setSectionResizeMode(stretch, QHeaderView.Stretch)
    t.setStyleSheet(
        "QTableWidget {background:transparent;border:none;outline:0;}"
        "QTableWidget::item{padding:4px 7px;border-bottom:1px solid rgba(119,145,185,32);}"
        "QScrollBar:horizontal{height:9px;background:transparent;margin:0;}"
        "QScrollBar::handle:horizontal{background:#B9C6DC;border-radius:4px;min-width:26px;}"
        "QScrollBar::add-line:horizontal,QScrollBar::sub-line:horizontal{width:0;}"
        "QScrollBar::add-page:horizontal,QScrollBar::sub-page:horizontal{background:transparent;}"
        "QTableWidget::item:selected{background:rgba(76,111,248,28);color:"
        + tone(INK)
        + ";}"
        "QTableWidget::item:hover{background:rgba(76,111,248,12);}"
        "QHeaderView{background:transparent;}QHeaderView::section{padding:7px;background:rgba(124,148,193,24);color:"
        + tone(GRAY)
        + ";font-size:12px;border:0;}"
    )
    t.setMinimumSize(0, 80)
    t.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Expanding)
    if box is not None:
        box.addWidget(t, 1)
    return t


def cell(t, i, j, text, color=INK, bold=False, data=None):
    item = QTableWidgetItem(str(text))
    item.setForeground(QColor(tone(color)))
    if bold:
        f = item.font()
        f.setBold(True)
        item.setFont(f)
    if data is not None:
        item.setData(Qt.UserRole, data)
    t.setItem(i, j, item)
    return item


def choice(box, title, callback, selected=False, *, glyph=None):
    b = button(box, title, callback, "link", glyph)
    b.setCheckable(True)
    b.setChecked(selected)
    b.setStyleSheet(
        "QPushButton#link{padding:0 8px;min-height:28px;color:" + tone(GRAY) + ";}"
        "QPushButton#link:checked{color:"
        + tone(BLUE)
        + ";background:rgba(65,95,225,30);font-weight:600;}"
        "QPushButton#link:hover{background:rgba(65,95,225,20);}"
    )
    return b


def scroller(box):
    scroll = QScrollArea()
    scroll.setFrameShape(QFrame.NoFrame)
    scroll.setWidgetResizable(True)
    scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
    content = QWidget()
    inner = layout(content, True, gap=10)
    inner.setAlignment(Qt.AlignTop)
    scroll.setWidget(content)
    content.setAutoFillBackground(False)
    box.addWidget(scroll, 1)
    return scroll, inner


def memo(parent, title, existing):
    d = QDialog(parent)
    d.setWindowTitle(title)
    d.resize(520, 354)
    box = layout(d, True, 18, 10)
    label(box, title, 17, INK, 650)
    text = QPlainTextEdit()
    text.setAccessibleName(title)
    text.setPlainText(existing)
    box.addWidget(text, 1)
    row = frame(box)
    count = label(row, "", 12, GRAY, stretch=1)
    button(row, tr("取消"), d.reject)
    save = button(row, tr("保存"), d.accept, "primary", "save")

    def update():
        n = len(text.toPlainText())
        count.setText(f"{n} / 4000")
        save.setEnabled(n <= 4000)

    text.textChanged.connect(update)
    update()
    result = text.toPlainText() if d.exec() else None
    d.deleteLater()
    return result
