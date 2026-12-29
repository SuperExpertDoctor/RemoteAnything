"""Reuse the audited per-server review interface and its existing action guards."""

from PySide6.QtWidgets import QWidget
from i18n import tr
from visual import label, button, frame, layout, GRAY, INK
from .controls import combo


class Incidents(QWidget):
    def __init__(self, lab):
        super().__init__()
        self.lab = lab
        self.w = lab.w
        self.node = getattr(lab, "incident_node", None)
        if self.node not in self.w.nodes:
            self.node = next(
                (n for n in self.w.nodes if n.active),
                self.w.nodes[0] if self.w.nodes else None,
            )
        self.review = None
        box = layout(self, True)
        if self.node:
            from ops.review import Review

            self.review = Review(self.w, self.node)
            box.addWidget(self.review, 1)
        else:
            card = frame(box, "card", True, 22, 12)
            label(card, tr("请先选择服务器"), 17, INK, 650)
            label(
                card,
                tr("关联服务器后，可在此查看与训练时段相关的异常记录。"),
                13,
                GRAY,
                wrap=True,
            )
            button(card, tr("服务器管理"), self.w.manage, "primary", "server")
            box.addStretch()

    def buttons(self, bar):
        bar.addStretch()
        if self.node:
            combo(
                bar,
                [(i, n.server.name) for i, n in enumerate(self.w.nodes)],
                self.w.nodes.index(self.node),
                self.pick,
                name="选择服务器",
                width=232,
            )
            button(bar, tr("管理规则"), self.settings, "", "controls")

    def pick(self, i):
        self.lab.incident_node = self.w.nodes[i]
        self.lab.sync(True)

    def settings(self):
        from preferences import settings

        settings(self.w, "管理规则")
        self.refresh()

    def refresh(self):
        if self.review:
            self.w.ops.view = self.review
            self.review.update_target()
