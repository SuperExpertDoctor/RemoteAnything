"""Ephemeral web view for one live SSH tunnel. Never share the terminal's bridge."""

from functools import cache

from PySide6.QtCore import Qt, QTimer, QUrl
from PySide6.QtWidgets import QApplication, QFrame, QStackedWidget, QLineEdit

from feedback import LoadingPanel
from i18n import tr
from visual import button, frame, layout
from .notebook import ready


def local_url(url, port):
    return (
        url.scheme() in {"http", "ws"}
        and url.host() == "127.0.0.1"
        and url.port() == port
        and not url.userInfo()
    )


@cache
def _tunnel_type():
    # PySide retains meta-object data for every registered subclass. Share the
    # type, never the profile or port, and keep WebEngine off the startup path.
    from PySide6.QtWebEngineCore import QWebEngineUrlRequestInterceptor

    class OnlyTunnel(QWebEngineUrlRequestInterceptor):
        def __init__(self, port, profile):
            super().__init__(profile)
            self.port = port

        def interceptRequest(self, request):
            url = request.requestUrl()
            if url.scheme() not in ("data", "blob", "about") and not local_url(
                url, self.port
            ):
                request.block(True)

    return OnlyTunnel


class Website(QFrame):
    def __init__(self, studio, job, tab):
        super().__init__()
        self.setObjectName("tensorBoardWebsite")
        self.job = job
        self.book = studio.manager.book
        self.tab = tab
        self.address = job.worker.cfg.url
        self.port = job.worker.cfg.local
        self.view = self.profile = None
        self.disposed = False
        side = layout(self, True, 0, 8)
        bar = frame(side, "card", pad=(10, 4, 10, 4), gap=6)
        path = QLineEdit(self.address)
        path.setReadOnly(True)
        path.setAccessibleName(tr("本地访问"))
        path.setStyleSheet("border:none;background:transparent;")
        bar.addWidget(path, 1)
        button(
            bar,
            "",
            lambda: QApplication.clipboard().setText(self.address),
            "icon",
            "copy",
            tr("复制本地地址"),
        )
        button(bar, tr("刷新"), self.open, "link", "refresh")
        self.stack = QStackedWidget()
        side.addWidget(self.stack, 1)
        self.progress = LoadingPanel(tr("正在打开 TensorBoard…"), self.open)
        self.stack.addWidget(self.progress)
        self.timeout = QTimer(self)
        self.timeout.setSingleShot(True)
        self.timeout.setInterval(30000)
        self.timeout.timeout.connect(self.failed)
        QTimer.singleShot(16, self, self.open)

    def active(self):
        return (
            not self.disposed
            and self.book.current == self.tab
            and ready(self.job)
            and self.job.worker.cfg.url == self.address
        )

    def failed(self):
        self.timeout.stop()
        self.progress.show_status(
            tr("TensorBoard 暂时无法访问，请检查实例和端口映射。"), True
        )
        self.stack.setCurrentWidget(self.progress)

    def loaded(self, ok):
        if not self.active():
            return
        self.timeout.stop()
        if ok:
            self.stack.setCurrentWidget(self.view)
        else:
            self.failed()

    def remember(self, url):
        if self.active() and local_url(url, self.port):
            self.book.anchors[self.tab] = url.fragment()[:2048]

    def open(self):
        if not self.active():
            return
        self.progress.show_status(tr("正在打开 TensorBoard…"))
        self.stack.setCurrentWidget(self.progress)
        if not self.view:
            try:
                self.create_view()
            except (ImportError, RuntimeError):
                self.failed()
                return
        url = QUrl(self.address)
        url.setFragment(self.book.anchors.get(self.tab, ""))
        if not local_url(url, self.port):
            self.failed()
            return
        self.timeout.start()
        # Navigating to an already active #fragment can be a no-op and never
        # emit loadFinished, leaving the progress page stuck until timeout.
        if self.view.url() == url:
            self.view.reload()
        else:
            self.view.load(url)

    def create_view(self):
        from PySide6.QtWebEngineCore import QWebEngineProfile, QWebEngineSettings
        from PySide6.QtWebEngineWidgets import QWebEngineView

        OnlyTunnel = _tunnel_type()
        self.profile = QWebEngineProfile(QApplication.instance())
        self.guard = OnlyTunnel(self.port, self.profile)
        self.profile.setUrlRequestInterceptor(self.guard)
        self.profile.setHttpCacheMaximumSize(8 * 1024 * 1024)
        self.profile.downloadRequested.connect(lambda request: request.cancel())
        self.view = QWebEngineView(self.profile, self)
        self.view.destroyed.connect(self.profile.deleteLater)
        self.view.setContextMenuPolicy(Qt.NoContextMenu)
        for flag in (
            QWebEngineSettings.JavascriptCanOpenWindows,
            QWebEngineSettings.LocalContentCanAccessFileUrls,
            QWebEngineSettings.JavascriptCanAccessClipboard,
            QWebEngineSettings.AllowRunningInsecureContent,
        ):
            self.view.settings().setAttribute(flag, False)
        self.stack.addWidget(self.view)
        self.view.loadFinished.connect(self.loaded)
        self.view.urlChanged.connect(self.remember)

    def dispose(self):
        if self.disposed:
            return
        self.disposed = True
        self.timeout.stop()
        if self.view:
            self.view.stop()
        self.hide()
        self.deleteLater()


def show_website(studio, job, token):
    website = studio.website
    if not website or website.job is not job or not website.active():
        if website:
            website.dispose()
        website = studio.website = Website(studio, job, token)
    studio.w.stack.addWidget(website, 1)
    website.show()
    studio.w.hint.setText(tr("关闭标签只会关闭页面，停止服务请前往实例管理。"))
