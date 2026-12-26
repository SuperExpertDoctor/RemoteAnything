"""Explicit, read-only GitHub branch checks. Grants never leave the active graph."""

import queue
from time import strftime

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QDialog
from shiboken6 import isValid
from i18n import tr
from notifications import GitStatus, git_alert
from session import background
from visual import BLUE, GRAY, INK, button, frame, icon, label, layout, line
from .client import Reader, ERRORS
from .watch import configure


def local_check(out, project, timeout):
    from .reader import github_heads

    try:
        out.put(github_heads(project, timeout))
    except Exception:
        out.put({"error": "network"})


class Controls:
    def __init__(self, graph):
        self.graph = graph
        self.w = graph.owner
        self.node = graph.node
        self.reader = Reader(graph, graph.reader.transport)
        self.timer = QTimer(graph)
        self.timer.timeout.connect(self.poll)
        self.route = None
        self.dialog = None
        self.identity = None
        self.generation = self.node.generation
        self.reset()

    def reset(self):
        self.reader.discard()
        self.timer.stop()
        self.local = None
        self.granted = False
        self.state = "检测 GitHub"
        self.note = ""
        self.checked = ""
        self.attempt = 0
        self.pending = False
        self.enabled = False
        self.busy = False
        if self.dialog:
            self.dialog.reject()

    def stop(self):
        self.reset()
        self.reader.stop()
        self.route = None

    def attach(self, top):
        self.route = button(top, "", self.clicked, "link")
        self.refresh = button(top, tr("刷新"), self.reload, "", "refresh")
        self.watch = button(top, "", self.configure, "", "bell")
        self.sync()

    def ready(self):
        return (
            not self.reader.stopped
            and self.node.active
            and self.node.generation == self.generation
            and self.graph.info
            and self.graph.refresh.isEnabled()
            and not self.graph.loading
        )

    def tick(self):
        if self.pending and self.foreground():
            self.ask()
        self.sync()

    def foreground(self):
        return (
            self.graph.isVisible()
            and not self.w.isMinimized()
            and self.w.isVisible()
            and self.ready()
        )

    def pref(self, key, default):
        return self.w.preferences.value("git/" + key, default, type=type(default))

    def sync(self):
        info = self.graph.info or {}
        identity = (info.get("root"), info.get("github"))
        if self.identity != identity:
            self.reset()
            self.identity = identity
        if self.route is None or not isValid(self.route):
            return
        sub = self.w.watches.entries.get((self.node, identity[0]))
        ready = bool(self.ready())
        self.refresh.setEnabled(ready)
        self.watch.setEnabled(ready)
        self.route.setVisible(bool(identity[1]))
        self.route.setEnabled(ready and not self.busy)
        color = {
            "服务器直连": "#059883",
            "本地网络辅助": BLUE,
            "检测 GitHub": GRAY,
            "正在检测": GRAY,
        }.get(self.state, "#DC4949")
        if getattr(self, "last", None) != (self.route, self.state):
            self.route.setIcon(icon("dot", color, 10))
            self.last = (self.route, self.state)
        self.route.setText(tr(self.state))
        self.route.setAccessibleDescription(self.note)
        caption = tr("监视提醒")
        if sub:
            caption = tr("检查失败") if sub.error else tr("监视中")
            if sub.unread:
                caption += f" ({sub.unread})"
        if self.watch.text() != caption:
            self.watch.setText(caption)
            self.watch.setIcon(icon("bell", BLUE if sub else GRAY))
            self.watch.setStyleSheet(
                "QPushButton{background:#E5F7F1;color:#007861;border:1px solid #A1D9C8;}"
                if sub
                else ""
            )
        self.watch.setAccessibleDescription((sub.error or sub.checked) if sub else "")

    def configure(self):
        if self.ready():
            configure(self.graph)
            if not self.reader.stopped:
                self.sync()

    def reload(self):
        if self.ready():
            self.graph.reload()

    def refreshed(self):
        sub = self.w.watches.entries.get((self.node, self.identity[0]))
        if sub:
            sub.unread = 0
        if self.enabled and not self.busy:
            self.check()

    def clicked(self):
        if not self.ready():
            return
        if self.state == "检测 GitHub":
            self.check()
        elif self.state == "直连失败" and self.pref("assist", True):
            self.ask()
        else:
            self.details()

    def check(self, force=False):
        if not self.ready() or not self.identity[1] or self.busy:
            return
        self.enabled = True
        self.busy = True
        self.state = "正在检测"
        self.attempt = 0
        self.sync()
        if self.granted and not force and not self.pref("autoReturn", True):
            self.use_local()
        else:
            self.direct()

    def timeout(self):
        return max(1, min(10, self.pref("timeout", 5)))

    def direct(self):
        self.attempt += 1
        root, project = self.identity
        self.reader.request(
            dict(
                action="network",
                exact=True,
                path=root,
                project=project,
                timeout=self.timeout(),
            ),
            self.received,
        )

    def received(self, result):
        if (
            self.reader.stopped
            or not self.node.active
            or self.generation != self.node.generation
        ):
            self.reset()
            return
        if result.get("error") == "network":
            if self.attempt < max(1, min(3, self.pref("attempts", 1))):
                self.direct()
                return
            self.busy = False
            self.state = "直连失败"
            self.note = tr("服务器无法连接 GitHub。已有提交仍可浏览。")
            if self.foreground():
                self.graph.notice(self.note)
            self.checked = strftime("%H:%M:%S")
            if self.pref("assist", True):
                if self.granted:
                    self.use_local()
                    return
                self.enabled = False
                if self.foreground():
                    self.ask()
                else:
                    self.pending = True
                    git_alert(
                        self.w,
                        self.node,
                        GitStatus.CONSENT,
                        self.identity[1],
                        self.note,
                    )
            self.sync()
            return
        self.finish(result, False)

    def use_local(self):
        if not self.granted or not self.pref("assist", True) or self.reader.stopped:
            return
        self.busy = True
        self.enabled = True
        self.state = "正在检测"
        self.sync()
        self.local = queue.SimpleQueue()
        background(local_check, self.local, self.identity[1], self.timeout())
        self.timer.start(100)

    def poll(self):
        if self.local is None or self.local.empty():
            return
        self.timer.stop()
        reply = self.local.get()
        self.local = None
        if self.node.generation != self.generation or not self.node.active:
            self.reset()
            return
        self.finish(reply, True)

    def finish(self, reply, local):
        self.checked = strftime("%H:%M:%S")
        self.busy = False
        error = reply.get("error")
        if error:
            self.state = "检测失败"
            self.note = tr(
                {
                    "denied": "仓库不存在或没有公开读取权限。",
                    "tls": "证书验证失败，已停止连接。",
                    "http": "GitHub 响应异常。",
                    "origin": "仓库来源已变化，请重新打开仓库。",
                    "network": "本机无法连接 GitHub。",
                }.get(error, ERRORS.get(error, ERRORS["read"]))
            )
            self.enabled = False
        else:
            self.state = "本地网络辅助" if local else "服务器直连"
            self.granted = local
            refs = reply["refs"]
            info = self.graph.info
            self.note = tr("GitHub 上共有 {0} 个分支").format(len(refs))
            branch = info.get("current", "").removeprefix("refs/heads/")
            if branch:
                match = (
                    tr("远端没有此分支")
                    if branch not in refs
                    else tr("提交一致")
                    if refs[branch] == info.get("head")
                    else tr("提交不同")
                )
                self.note += "   ·   " + branch + "   " + match
        self.sync()
        if self.foreground():
            self.graph.notice(
                tr(self.state) + "   ·   " + self.note + "   ·   " + self.checked
            )

    def ask(self):
        self.pending = False
        self.details(True)

    def revoke(self):
        self.reset()
        self.sync()
        if not self.graph.reader.stopped:
            self.graph.notice()

    def details(self, ask=False):
        if self.dialog or not self.ready():
            return
        d = QDialog(self.graph)
        self.dialog = d
        title = tr("允许使用本地网络吗？") if ask else tr("GitHub 访问详情")
        d.setWindowTitle(title)
        d.setMinimumWidth(470)
        box = layout(d, True, 22, 14)
        label(box, title, 18, INK, 650)
        label(box, tr(self.state) + "    " + self.checked, 13, BLUE, 600)
        for text in (
            self.node.server.display + "    ·    github.com/" + self.identity[1],
            self.note,
        ):
            label(box, text, 13, INK, wrap=True).setTextFormat(Qt.PlainText)
        line(box)
        label(
            box,
            tr(
                "仅查询当前仓库的公开分支，不发送 SSH 凭据，不修改 Git 配置。授权在切换仓库、恢复直连或断开 SSH 后失效。"
            ),
            13,
            GRAY,
            wrap=True,
        )
        row = frame(box)
        if self.granted:
            button(row, tr("停用辅助"), lambda: d.done(2), "stop")
        row.addStretch()
        button(row, tr("取消") if ask else tr("关闭"), d.reject)
        button(row, tr("使用本地网络") if ask else tr("重新检测"), d.accept, "primary")

        def done(answer):
            self.dialog = None
            d.deleteLater()
            if not self.ready():
                return
            if answer == 2:
                self.revoke()
            elif answer == 1:
                if ask and self.pref("assist", True):
                    self.granted = True
                    self.use_local()
                else:
                    self.check(True)

        d.finished.connect(done)
        d.open()


def revoke_all(window):
    for node in window.nodes:
        if 9 in node.tools:
            node.tools[9].controls.revoke()
