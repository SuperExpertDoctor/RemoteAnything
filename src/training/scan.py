"""Read a bounded sample without starting TensorBoard or moving a dashboard cursor."""

from queue import Queue
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QDialog, QTreeWidget, QTreeWidgetItem, QHeaderView
from visual import button, frame, layout, label, GRAY, BLUE
from i18n import tr
from session import background
from .reader import Reader, RemoteUnavailable


def sample(reader, transport, result):
    try:
        delta = reader.read(transport)
        result.put((delta, None))
    except Exception as error:
        result.put(({}, error))
    finally:
        reader.close()


def preview(parent, transport, path):
    dialog = QDialog(parent)
    dialog.setWindowTitle(tr("扫描并预览"))
    dialog.resize(620, 454)
    box = layout(dialog, True, 19, 10)
    label(box, tr("扫描结果"), 18, weight=650)
    label(box, path, 13, GRAY, wrap=True)
    status = label(box, tr("正在扫描事件文件…"), 13, BLUE, wrap=True)
    table = QTreeWidget()
    table.setRootIsDecorated(False)
    table.setHeaderLabels([tr("实验"), "Tag", "Step", tr("最新值")])
    table.header().setSectionResizeMode(1, QHeaderView.Stretch)
    box.addWidget(table, 1)
    row = frame(box)
    alt = button(row, tr("改用本机解析"), lambda: begin("sftp"), "link")
    alt.hide()
    row.addStretch()
    button(row, tr("关闭"), dialog.accept, "primary")
    timer = QTimer(dialog)
    result = Queue()
    reader = None

    def begin(mode):
        nonlocal reader
        reader = Reader(path, mode=mode)
        alt.hide()
        status.setText(tr("正在扫描事件文件…"))
        background(sample, reader, transport, result)
        timer.start(100)

    def check():
        if result.empty():
            return
        timer.stop()
        data, error = result.get()
        if isinstance(error, RemoteUnavailable):
            status.setText(tr("远端解析不可用。使用 SFTP 预览会产生额外流量。"))
            alt.show()
        elif error:
            status.setText(tr("读取失败") + " · " + tr(str(error))[:240])
        else:
            count = sum(len(tags) for tags in data.values())
            caption = tr("{0} 个事件文件 · {1} 次运行 · {2} 项标量").format(
                reader.files, len(reader.runs), count
            )
            status.setText(
                caption + "  ·  " + tr("首批样本，完整增量读取请保存后进入看板。")
            )
            for run, tags in data.items():
                for tag, samples in tags.items():
                    if samples and table.topLevelItemCount() < 500:
                        step, _, v = samples[-1]
                        table.addTopLevelItem(
                            QTreeWidgetItem([run, tag, str(step), f"{v:.6g}"])
                        )
            if not count:
                status.setText(
                    caption
                    + "  ·  "
                    + tr("未发现可读取的标量，请检查目录、写入状态或访问权限。")
                )

    timer.timeout.connect(check)
    begin("auto")
    try:
        dialog.exec()
    finally:
        timer.stop()
        background(reader.close)
        dialog.deleteLater()
