"""One workspace per OS user. A second launch only requests window activation."""

import hashlib
import os
import time
from pathlib import Path

from PySide6.QtCore import QLockFile, QStandardPaths
from PySide6.QtNetwork import QLocalServer, QLocalSocket


class Instance:
    def __init__(self, name="RemoteAnything"):
        user = (
            str(os.getuid()) if hasattr(os, "getuid") else str(Path.home()).casefold()
        )
        self.name = name + "-" + hashlib.sha256(user.encode()).hexdigest()[:20]
        folder = Path(
            QStandardPaths.writableLocation(QStandardPaths.GenericCacheLocation)
        )
        folder.mkdir(parents=True, exist_ok=True)
        self.lock = QLockFile(str(folder / (self.name + ".lock")))
        self.lock.setStaleLockTime(0)
        self.server = QLocalServer()
        self.server.setSocketOptions(QLocalServer.UserAccessOption)
        self.server.newConnection.connect(self.incoming)
        self.restore = None
        self.pending = False

    def start(self):
        deadline = time.monotonic() + 3
        while not self.lock.tryLock(0):
            if self.lock.error() != QLockFile.LockFailedError:
                raise OSError("无法创建单实例锁，请检查用户缓存目录权限。")
            client = QLocalSocket()
            client.connectToServer(self.name)
            if client.waitForConnected(150):
                client.disconnectFromServer()
                return False
            if time.monotonic() >= deadline:
                raise OSError("已有 RemoteAnything 实例正在启动或退出，请稍后重试。")
            time.sleep(0.05)
        # Only the lock owner may clean up a socket left by an interrupted exit.
        QLocalServer.removeServer(self.name)
        if not self.server.listen(self.name):
            self.lock.unlock()
            raise OSError(self.server.errorString())
        return True

    def incoming(self):
        while self.server.hasPendingConnections():
            sock = self.server.nextPendingConnection()
            sock.close()
            sock.deleteLater()
        if self.restore:
            self.restore()
        else:
            self.pending = True

    def ready(self, restore):
        self.restore = restore
        if self.pending:
            self.pending = False
            restore()

    def close(self):
        self.server.close()
        if self.lock.isLocked():
            self.lock.unlock()
