"""Non-blocking folder completion for the current SSH connection."""

import posixpath
import queue
import time
from itertools import islice

from PySide6.QtCore import QEvent, QStringListModel, Qt, QTimer, Signal
from PySide6.QtWidgets import QCompleter

from session import background
from visual import BLUE, icon


def remote_path(path, base):
    if path in ("~", "."):
        return "."
    if path.startswith("~/"):
        return path[2:].lstrip("/") or "."
    return posixpath.join(base, path) if base else path


def directory_names(entries):
    return sorted(
        (
            name
            for name in entries
            if name not in ("", ".", "..") and not any(c in name for c in "/\r\n\0")
        ),
        key=lambda name: (name.startswith("."), name.casefold()),
    )


def read_names(read, parent, results):
    names = None
    try:
        names = read(parent)
    except (OSError, ValueError, EOFError):
        # A partial path may not exist yet. Explicit navigation reports errors.
        return
    except Exception as error:
        # Do not cold-load the SSH stack on successful cached/custom reads.
        from paramiko import SFTPError, SSHException
        if not isinstance(error, (SSHException, SFTPError)):
            raise
    finally:
        results.put((parent, names))


class FolderModel(QStringListModel):
    def __init__(self, parent):
        super().__init__(parent)
        self.folder = icon("folder", BLUE)

    def data(self, index, role=Qt.DisplayRole):
        if role == Qt.DecorationRole:
            return self.folder
        return super().data(index, role)


class RemoteFolders(QCompleter):
    picked = Signal(str)

    def __init__(self, edit, read):
        super().__init__(edit)
        self.edit, self.read = edit, read
        self.base = ""
        self.listed = ()
        self.cache = None
        self.busy = False
        self.wanted = None
        self.results = queue.Queue(maxsize=1)
        self.delay = QTimer(self)
        self.delay.setSingleShot(True)
        self.delay.timeout.connect(self.suggest)
        self.poll = QTimer(self)
        self.poll.timeout.connect(self.receive)
        self.setModel(FolderModel(self))
        self.setMaxVisibleItems(7)
        self.popup().setObjectName("remoteFolders")
        self.popup().setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        # Keep QLineEdit from inserting a basename or changing the input on hover.
        self.setWidget(edit)
        self.activated[str].connect(self.choose)
        edit.textEdited.connect(self.schedule)

    def seed(self, base, entries):
        self.base = base
        self.listed = directory_names(entries)
        self.cache = None

    def cancel(self):
        self.wanted = None
        self.delay.stop()
        self.popup().hide()

    def stop(self):
        self.cancel()
        self.poll.stop()
        self.read = None
        self.cache = None
        self.listed = ()

    def schedule(self, text):
        self.cancel()
        if (
            not self.read
            or not text
            or len(text) > 4096
            or any(c in text for c in "\r\n\0")
        ):
            return
        self.wanted = text
        self.delay.start(160)

    def suggest(self):
        if (
            not self.wanted
            or self.edit.text() != self.wanted
            or not self.edit.hasFocus()
        ):
            return
        head, slash, leaf = self.wanted.rpartition("/")
        self.prefix = head + slash
        if self.wanted == "~":
            self.prefix, leaf = "~/", ""
        parent = remote_path(self.prefix, self.base) or "."
        parent = parent.rstrip("/") or "/"
        if self.base and parent == self.base:
            names = self.listed
        elif (
            self.cache and self.cache[0] == parent and self.cache[1] > time.monotonic()
        ):
            names = self.cache[2]
        elif not self.busy:
            self.busy = True
            background(read_names, self.read, parent, self.results)
            self.poll.start(40)
            return
        else:
            return
        key = leaf.casefold()
        matches = (name + "/" for name in names if name.casefold().startswith(key))
        rows = list(islice(matches, 100))
        self.model().setStringList(rows)
        if rows:
            self.complete()

    def receive(self):
        try:
            parent, names = self.results.get_nowait()
        except queue.Empty:
            return
        self.busy = False
        self.poll.stop()
        self.cache = (
            parent,
            time.monotonic() + (8 if names is not None else 1),
            names or (),
        )
        if not self.delay.isActive():
            self.suggest()

    def choose(self, name):
        if self.wanted is None or self.edit.text() != self.wanted:
            return
        path = self.prefix + name
        if self.base and not path.startswith(("/", "~/")):
            path = posixpath.join(self.base, path)
        self.cancel()
        self.edit.setText(path)
        self.picked.emit(path)

    def eventFilter(self, obj, event):
        if event.type() == QEvent.KeyPress:
            if event.key() == Qt.Key_Escape and self.wanted:
                visible = self.popup().isVisible() or self.delay.isActive() or self.busy
                self.cancel()
                if visible:
                    return True
            popup = self.popup()
            if popup.isVisible():
                key = event.key()
                index = popup.currentIndex()
                if obj is self.edit and key in (Qt.Key_Up, Qt.Key_Down):
                    count = popup.model().rowCount()
                    step = 1 if key == Qt.Key_Down else -1
                    row = index.row() if index.isValid() else (-1 if step > 0 else 0)
                    popup.setCurrentIndex(popup.model().index((row + step) % count, 0))
                    return True
                # QCompleter normally forwards Return to the editor before
                # emitting activated, which would navigate to the partial path.
                if key == Qt.Key_Tab or (
                    key in (Qt.Key_Return, Qt.Key_Enter) and index.isValid()
                ):
                    self.choose(
                        index.data()
                        if index.isValid()
                        else self.model().index(0).data()
                    )
                    return True
        return super().eventFilter(obj, event)
