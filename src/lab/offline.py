"""Use the standard media player with the archive's local, read-only TFRecords."""

import base64
import threading
from types import SimpleNamespace
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog, QSlider
from i18n import tr
from visual import GRAY, button, layout, frame, label, clear
from training import events
from training.rich_data import merge
from training.rich_chart import RichChart
from training.media import MediaPool
from .archive import read_json, safe_path
from .controls import combo
from .views import COLORS


class LocalReader:
    def __init__(self, folder):
        self.folder = folder
        self.stopped = False

    def close(self):
        self.stopped = True

    def media(self, unused, locator):
        if self.stopped or not 0 < locator["bytes"] <= events.MEDIA_LIMIT:
            raise ValueError(tr("预览失败"))
        root = safe_path(self.folder, "events")
        safe_path(root, locator["file"])
        result = events.fetch_media(
            {"path": root.as_posix(), "media": locator}, events.Local
        )
        raw = base64.b64decode(result["data"], validate=True)
        if self.stopped or len(raw) != locator["bytes"]:
            raise ValueError(tr("预览失败"))
        return raw


class Replay(QDialog):
    def __init__(self, parent, folder, group, run, step):
        super().__init__(parent)
        self.setWindowTitle(group.name + " · " + tr("离线回放"))
        self.resize(820, 575)
        self.w = parent
        self.media = MediaPool(self)
        self.media.local_reader = lambda: LocalReader(folder)
        self.src = SimpleNamespace(
            key=group.key,
            node=SimpleNamespace(generation=0, active=False),
            job=SimpleNamespace(
                board=SimpleNamespace(name=group.name, logdir=str(folder / "events"))
            ),
            generation=0,
            config={},
            kind="all",
            cursor=step,
            preview_mode={},
            fallback=False,
            cancel=threading.Event(),
            rich={},
            points=group.points,
        )
        self.sources = [self.src]
        self.initial_run = run
        self.chart = None
        ui = layout(self, True, 14, 10)
        self.row = frame(ui)
        self.body = frame(ui, "card", True, 12, 6, 1)
        self.status = label(self.body, tr("正在读取实验数据…"), 13, GRAY)
        self.footer = frame(ui)
        self.step_text = label(self.footer, "", 12, GRAY)
        self.slider = QSlider(Qt.Horizontal)
        self.slider.valueChanged.connect(self.seek)
        self.footer.addWidget(self.slider, 1)
        button(self.footer, tr("关闭"), self.accept)

        def load():
            return merge({}, read_json(folder / "summaries.json"))

        parent.lab.w.ops.submit(
            ("replay", id(self)),
            load,
            self.ready,
            lambda msg: self.status.setText(tr(msg)),
            owner=self,
        )
        self.finished.connect(self.stop)

    def stop(self):
        self.src.cancel.set()
        self.media.suspend()
        self.media.clear()

    def ready(self, data):
        if not data:
            self.status.setText(tr("未记录可回放的非标量指标。"))
            return
        self.src.rich = data
        runs = sorted({k[0] for k in data})
        self.runs = combo(
            self.row, [(r, r) for r in runs], self.initial_run, self.choose, name="运行"
        )
        self.tag_box = frame(self.row, stretch=2)
        self.choose(self.runs.currentData())

    def choose(self, run):
        clear(self.tag_box)
        tags = sorted(t for r, t in self.src.rich if r == run)
        self.tags = combo(
            self.tag_box, [(t, t) for t in tags], None, self.build, name="指标"
        )
        self.build(tags[0])

    def kind_of(self, tag):
        return tag.rsplit("  · ", 1)[-1]

    def chosen(self, src):
        return [self.runs.currentData()]

    def color(self, src, run):
        return COLORS[0]

    def build(self, tag):
        clear(self.body)
        self.sequence = [p[0] for p in self.src.rich[self.runs.currentData(), tag]]
        self.slider.blockSignals(True)
        self.slider.setRange(0, len(self.sequence) - 1)
        self.slider.blockSignals(False)
        self.chart = RichChart(self, self.src, tag, True)
        self.body.addWidget(self.chart, 1)
        if self.kind_of(tag) == "histogram":
            button(self.body, tr("直方图 / 分布"), self.chart.toggle, "link")
        self.link()

    def link(self):
        s = self.src.cursor
        i = (
            min(range(len(self.sequence)), key=lambda i: abs(self.sequence[i] - s))
            if s is not None
            else len(self.sequence) - 1
        )
        self.slider.setValue(i)
        self.seek(i)

    def seek(self, i):
        if self.chart:
            self.src.cursor = self.sequence[i]
            self.step_text.setText("Step " + str(self.src.cursor))
            self.media.seek(self.src, self.src.cursor)
            self.chart.sync_step()
