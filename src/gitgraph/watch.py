"""Session-scoped subscriptions independent of Git Graph's foreground reader."""

import posixpath
import queue
import threading
import time
from dataclasses import dataclass

from i18n import tr
from notifications import GitStatus, git_alert
from session import background


@dataclass
class Subscription:
    branch: str = ""
    seconds: int = 30
    commits: bool = True
    pushes: bool = True
    previous: list | None = None
    due: float = 0
    error: str = ""
    checked: str = ""
    unread: int = 0

    def changes(self, rows):
        old = self.previous
        self.previous = rows[:256]
        if old is None:
            return []
        known = {tuple(r[:4]) for r in old}
        changes = []
        # Multiple refs can change in the same second. A familiar entry can
        # precede a new one in the combined reflog, so scan the whole window.
        for event in self.previous:
            kind, ref, _, _, _ = event
            if tuple(event[:4]) in known:
                continue
            known.add(tuple(event[:4]))
            branch = ref.partition("/")[2] if kind == "push" else ref
            if self.branch and branch != self.branch:
                continue
            if (kind == "push" and self.pushes) or (kind == "commit" and self.commits):
                changes.append(event)
        return changes[::-1]


def poll_repository(transport, path, cancel, results, token):
    from .client import query

    try:
        reply = query(
            transport, {"path": path, "action": "activity", "exact": True}, cancel
        )
    except Exception:
        reply = {"error": "ssh"}
    results.put((token, reply))


class Watches:
    """One work item per repository, up to three SSH queries across all tabs."""

    def __init__(self, w):
        self.w = w
        self.entries = {}
        self.pending = {}
        self.results = queue.Queue(maxsize=3)

    def clear(self):
        self.entries.clear()
        for _, _, _, cancel in self.pending.values():
            cancel.set()

    def remove(self, n):
        self.disconnect(n)
        for key in list(self.entries):
            if key[0] is n:
                del self.entries[key]

    def disconnect(self, n):
        for key, _, _, cancel in self.pending.values():
            if key[0] is n:
                cancel.set()
        for key, sub in self.entries.items():
            if key[0] is n:
                sub.due = 0

    def tick(self):
        if self.w.closing:
            return
        for key in list(self.entries):
            if key[0] not in self.w.nodes:
                self.entries.pop(key)
        now = time.monotonic()
        while not self.results.empty():
            token, reply = self.results.get_nowait()
            key, sub, generation, cancel = self.pending.pop(token)
            n, path = key
            if (
                cancel.is_set()
                or self.entries.get(key) is not sub
                or n.generation != generation
                or not n.active
            ):
                continue
            sub.due = now + sub.seconds
            if not isinstance(reply, dict) or not isinstance(reply.get("events"), list):
                sub.error = tr("检查失败，将自动重试")
                continue
            sub.error = ""
            sub.checked = time.strftime("%H:%M:%S")
            changes = sub.changes(reply["events"])
            # Coalesce large catch-ups by type rather than flooding the inbox.
            sub.unread += len(changes)
            for kind, label in (("commit", GitStatus.COMMIT), ("push", GitStatus.PUSH)):
                items = [event for event in changes if event[0] == kind]
                for _, ref, sha, _, subject in items if len(items) <= 4 else items[-1:]:
                    detail = sha[:8] + "  " + subject[:140]
                    if len(items) > 4:
                        detail = tr("共 {0} 项 · 最新 ").format(len(items)) + detail
                    git_alert(
                        self.w,
                        n,
                        label,
                        posixpath.basename(path) + "  ·  " + ref,
                        detail,
                    )
        busy = {task[0] for task in self.pending.values()}
        for key, sub in sorted(self.entries.items(), key=lambda pair: pair[1].due):
            if len(self.pending) >= 3:
                break
            n, path = key
            if key in busy or not n.active or not n.conn or sub.due > now:
                continue
            token = object()
            cancel = threading.Event()
            self.pending[token] = (key, sub, n.generation, cancel)
            background(
                poll_repository, n.conn.transport, path, cancel, self.results, token
            )


def configure(graph):
    from PySide6.QtWidgets import QDialog, QCheckBox, QComboBox, QSpinBox
    from visual import frame, label, button, layout, GRAY, INK, line

    w, n = graph.owner, graph.node
    root = graph.info["root"]
    key = n, root
    active = w.watches.entries.get(key)
    prefs = w.preferences
    sub = active or Subscription(
        seconds=prefs.value("git/seconds", 30, type=int),
        commits=prefs.value("git/commits", True, type=bool),
        pushes=prefs.value("git/pushes", True, type=bool),
    )
    dialog = QDialog(w)
    dialog.setWindowTitle(tr("Git 监视提醒"))
    dialog.setMinimumWidth(470)
    box = layout(dialog, True, 20, 14)
    label(box, tr("Git 监视提醒"), 18, INK, 650)
    label(box, n.server.name + "   ·   " + root, 13, GRAY, wrap=True)
    line(box)
    row = frame(box)
    label(row, tr("监视分支"))
    branches = QComboBox()
    branches.addItem(tr("全部本地分支"), "")
    for ref in sorted(graph.info["refs"]):
        if ref.startswith("refs/heads/"):
            branches.addItem(ref[11:], ref[11:])
    if branches.findData(sub.branch) < 0:
        branches.addItem(sub.branch, sub.branch)
    branches.setCurrentIndex(branches.findData(sub.branch))
    row.addWidget(branches, 1)
    label(row, tr("检查间隔"))
    period = QSpinBox()
    period.setRange(5, 3600)
    period.setValue(sub.seconds)
    period.setSuffix(tr(" 秒"))
    row.addWidget(period)
    commits = QCheckBox(tr("本地提交"))
    pushes = QCheckBox(tr("推送成功"))
    for control, flag in [(commits, sub.commits), (pushes, sub.pushes)]:
        control.setChecked(flag)
        box.addWidget(control)
    label(
        box,
        tr("仅读取服务器仓库的引用日志。没有推送记录时无法确认推送成功。"),
        13,
        GRAY,
        wrap=True,
    )
    label(
        box, tr("主窗口打开时进入通知中心，最小化后发送系统通知。"), 13, GRAY, wrap=True
    )
    row = frame(box)
    if active:
        button(row, tr("停止监视"), lambda: dialog.done(2), "stop")
    row.addStretch()
    button(row, tr("取消"), dialog.reject)
    ok = button(
        row,
        tr("保存设置") if active else tr("开启监视"),
        dialog.accept,
        "primary",
        "bell",
    )

    def validate():
        ok.setEnabled(commits.isChecked() or pushes.isChecked())

    for cb in (commits, pushes):
        cb.toggled.connect(validate)
    validate()
    generation = n.generation
    if active:
        label(
            box,
            active.error or (tr("最近检查") + "  " + (active.checked or "—")),
            12,
            GRAY,
        )
    answer = dialog.exec()
    if answer == 1 and n.active and generation == n.generation:
        updated = Subscription(
            branches.currentData(),
            period.value(),
            commits.isChecked(),
            pushes.isChecked(),
        )
        if active:
            updated.previous = active.previous
            updated.unread = active.unread
        w.watches.entries[key] = updated
        w.watches.tick()
    elif answer == 2:
        w.watches.entries.pop(key, None)
    dialog.deleteLater()
