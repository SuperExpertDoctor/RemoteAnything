"""Detect local IDEs and launch a project without passing SSH secrets."""

from dataclasses import dataclass
from pathlib import Path
import hashlib
import os
import re
import shutil
import subprocess
import sys
from urllib.parse import quote, urlencode

from PySide6.QtCore import QObject, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QComboBox, QMessageBox

from i18n import tr
from session import background
from visual import button

WIN = sys.platform == "win32"


@dataclass(frozen=True)
class Editor:
    path: str = ""
    error: str = ""


def vscode_cli(exe):
    # VS Code ships both unversioned and commit-specific Windows installations.
    root = exe.parent
    launcher = root / "bin/code.cmd"
    if launcher.is_file():
        match = re.search(
            r"\\([a-fA-F0-9]{7,40})\\resources", launcher.read_text(errors="replace")
        )
        if match:
            return root / match[1] / "resources/app/out/cli.js"
    return root / "resources/app/out/cli.js"


EDITOR_KEYS = {"VS Code": "ide/vscode", "PyCharm": "ide/pycharm"}
EDITOR_ENV = {
    "VS Code": ("VSCODE_PATH", "VSCODE_HOME"),
    "PyCharm": ("PYCHARM_PATH", "PYCHARM_HOME"),
}


def candidates(name, override):
    """An explicit location is authoritative. Never auto-launch another IDE in its place."""
    if name == "VS Code":
        files = ("Code.exe", "code.cmd") if WIN else ("code",)
    else:
        files = ("pycharm64.exe", "pycharm.exe") if WIN else ("pycharm", "pycharm.sh")
    configured = [override] if override else [os.getenv(k) for k in EDITOR_ENV[name]]
    paths = [(p, True) for p in configured]
    if not override:
        paths.extend((p, False) for p in os.get_exec_path())
    seen = set()
    for directory, include_bin in paths:
        if not directory:
            continue
        folder = Path(
            os.path.expandvars(os.path.expanduser(directory.strip().strip('"')))
        )
        if not folder.is_absolute() or folder in seen:
            continue
        seen.add(folder)
        if folder.name.lower() in files:
            yield folder
        for parent in (folder, folder / "bin") if include_bin else (folder,):
            for file in files:
                yield parent / file


def find_editor(name, override):
    for path in candidates(name, override):
        try:
            if not path.is_file():
                continue
            exe = path.resolve()
            if name == "VS Code":
                if WIN:
                    if exe.suffix.lower() == ".cmd":
                        exe = exe.parent.parent / "Code.exe"
                    if not exe.is_file() or not vscode_cli(exe).is_file():
                        continue
                if "cursor" in str(exe).lower():
                    continue
            if os.access(exe, os.X_OK):
                return exe
        except (OSError, RuntimeError, ValueError):
            continue
    return None


def detect(overrides=None):
    overrides = overrides or {}
    code = Editor(error="未检测到有效的 VS Code")
    pycharm = Editor(error="未检测到有效的 PyCharm")
    exe = find_editor("VS Code", overrides.get("VS Code", ""))
    if exe:
        extensions = Path(
            os.environ.get("VSCODE_EXTENSIONS", Path.home() / ".vscode/extensions")
        )
        portable = exe.parent / "data/extensions"
        if portable.is_dir():
            extensions = portable
        reason = ""
        if not any(
            (p / "package.json").is_file()
            for p in extensions.glob("ms-vscode-remote.remote-ssh-[0-9]*")
        ):
            reason = "缺少 VS Code Remote - SSH 扩展"
        code = Editor(str(exe), reason)
    exe = find_editor("PyCharm", overrides.get("PyCharm", ""))
    if exe:
        pycharm = Editor(str(exe))
    if pycharm.path:
        ready = False
        if WIN:
            import winreg

            try:
                with winreg.OpenKey(
                    winreg.HKEY_CLASSES_ROOT, r"jetbrains-gateway\shell\open\command"
                ) as key:
                    ready = bool(winreg.QueryValue(key, None))
            except OSError:
                pass
        elif shutil.which("xdg-mime"):
            try:
                ready = bool(
                    subprocess.check_output(
                        [
                            "xdg-mime",
                            "query",
                            "default",
                            "x-scheme-handler/jetbrains-gateway",
                        ],
                        timeout=3,
                        env=child_env(),
                    ).strip()
                )
            except (OSError, subprocess.SubprocessError):
                pass
        if not ready:
            pycharm = Editor(pycharm.path, "请先在 PyCharm 中配置 JetBrains Gateway")
    if code.path and not shutil.which("ssh"):
        code = Editor(code.path, "未检测到 OpenSSH")
    return {"VS Code": code, "PyCharm": pycharm}


class Editors(QObject):
    changed = Signal()
    scanned = Signal(dict)

    def __init__(self, window):
        super().__init__(window)
        self.scanned.connect(self.finish)
        self.busy = False
        self.pending = False
        self.items = {}
        self.refresh()

    def refresh(self):
        if self.busy:
            self.pending = True
            return
        self.busy = True
        values = {
            name: self.parent().preferences.value(key, "").strip()
            for name, key in EDITOR_KEYS.items()
        }
        self.changed.emit()
        background(self.worker, values)

    def worker(self, values):
        try:
            result = detect(values)
        except (OSError, ValueError):
            result = {}
        try:
            self.scanned.emit(result)
        except RuntimeError:
            pass  # the application already exited

    def finish(self, items):
        self.busy = False
        if self.pending:
            self.pending = False
            self.refresh()
            return
        self.items = items
        self.changed.emit()


def child_env():
    env = os.environ.copy()
    if getattr(sys, "frozen", False):
        if not WIN:
            original = env.pop("LD_LIBRARY_PATH_ORIG", None)
            env.pop("LD_LIBRARY_PATH", None)
            if original:
                env["LD_LIBRARY_PATH"] = original
        env["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
    return env


def ssh_target(server, config, confirm):
    """Use an isolated Host name for a non-default port or a specific key."""
    user, host = server.user, server.host
    if not re.fullmatch(r"[a-zA-Z0-9_][\w.-]*\$?", user) or not re.fullmatch(
        r"[\w:][\w.:-]*", host
    ):
        raise ValueError(tr("IDE 不支持该主机名或用户名。"))
    key = Path(server.key).expanduser().resolve() if server.auth == "key" else None
    if not key and server.ssh == 22 and ":" not in host:
        return user + "@" + host
    if key and (not key.is_file() or any(c in str(key) for c in '"\n\r%$')):
        raise ValueError(tr("请检查密钥文件路径。"))
    content = f"    HostName {host}\n    User {user}\n    Port {int(server.ssh)}\n"
    if key:
        content += f'    IdentityFile "{key.as_posix()}"\n    IdentitiesOnly yes\n'
    name = "remoteanything-" + hashlib.sha256(content.encode()).hexdigest()[:16]
    block = f"Host {name}\n" + content
    if config.is_symlink():
        raise ValueError(tr("SSH 配置是符号链接，请手动配置。"))
    original = config.read_bytes() if config.exists() else b""
    text = original.decode("utf-8-sig").replace("\r\n", "\n")
    if block in text:
        return name
    if name in text:
        raise ValueError(tr("同名 SSH 配置已修改，请手动核对。"))
    if not confirm(
        tr(
            "为使用指定端口或密钥，是否将以下独立配置追加至 {0}？不写入密码或私钥正文。"
        ).format(config)
        + "\n\n"
        + block
    ):
        return None
    config.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    if (config.read_bytes() if config.exists() else b"") != original:
        raise ValueError(tr("同名 SSH 配置已修改，请手动核对。"))
    with open(
        config, "ab", opener=lambda name, flags: os.open(name, flags, 0o600)
    ) as stream:
        stream.write(("\n" + block).encode())
    return name


def gateway_url(server, directory, backend=""):
    params = dict(
        type="ssh",
        host=server.host,
        user=server.user,
        port=server.ssh,
        projectPath=directory,
        deploy="false" if backend else "true",
    )
    if backend:
        params["idePath"] = backend
    else:
        params["ideProductCode"] = "PY"
    return "jetbrains-gateway://connect#" + urlencode(params, quote_via=quote)


class Launcher(QObject):
    def __init__(self, pane, window, node):
        super().__init__(pane)
        self.pane, self.w, self.node = pane, window, node
        self.combo = QComboBox()
        self.combo.addItems(["VS Code", "PyCharm"])
        pane.layout().addWidget(self.combo)
        self.go = button(
            pane.layout(), tr("访问远端目录"), self.launch, "primary", "open"
        )
        self.combo.setCurrentIndex(
            int(window.preferences.value("ide/editor", "VS Code") == "PyCharm")
        )
        self.combo.currentIndexChanged.connect(self.update)
        self.combo.activated.connect(
            lambda i: window.preferences.setValue("ide/editor", self.combo.itemText(i))
        )
        window.editors.changed.connect(self.update)
        pane.directoryChanged.connect(self.update)
        pane.loading.connect(self.update)
        self.update()

    def update(self):
        editors = self.w.editors
        for i in range(self.combo.count()):
            name = self.combo.itemText(i)
            entry = editors.items.get(
                name, Editor(error="正在检测…" if editors.busy else "未检测到编辑器")
            )
            item = self.combo.model().item(i)
            item.setEnabled(not entry.error)
            item.setAccessibleDescription(tr(entry.error) or entry.path)
        if not self.combo.model().item(self.combo.currentIndex()).isEnabled():
            for i in range(self.combo.count()):
                if self.combo.model().item(i).isEnabled():
                    self.combo.setCurrentIndex(i)
                    return
        item = self.combo.model().item(self.combo.currentIndex())
        available = (
            self.node.active and self.pane.tree.isEnabled() and bool(self.pane.path)
        )
        self.go.setEnabled(bool(available and item.isEnabled() and not editors.busy))
        tip = (
            item.accessibleDescription()
            if available
            else tr("请先连接服务器并等待目录加载完成。")
        )
        self.go.setAccessibleDescription(tip)
        self.combo.setAccessibleDescription(tip)

    def launch(self):
        self.update()
        if not self.go.isEnabled():
            return
        path, server = self.pane.path, self.node.server
        editor = self.w.editors.items[self.combo.currentText()]
        try:
            if not Path(editor.path).is_file():
                self.w.editors.refresh()
                raise ValueError(tr("未检测到编辑器"))
            if self.combo.currentText() == "PyCharm":
                url = gateway_url(
                    server, path, self.w.preferences.value("ide/backend", "").strip()
                )
                if not QDesktopServices.openUrl(QUrl.fromEncoded(url.encode())):
                    raise ValueError(tr("请先在 PyCharm 中配置 JetBrains Gateway"))
                return
            target = ssh_target(server, Path.home() / ".ssh/config", self.w.ask)
            if not target or not self.node.active:
                return
            env = child_env()
            command = [editor.path]
            if WIN:
                env["ELECTRON_RUN_AS_NODE"] = "1"
                command.append(str(vscode_cli(Path(editor.path))))
            command.extend(["--new-window", "--remote", "ssh-remote+" + target, path])
            subprocess.Popen(
                command,
                env=env,
                creationflags=subprocess.CREATE_NO_WINDOW if WIN else 0,
            )
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self.w, tr("无法打开远端目录"), str(exc))
