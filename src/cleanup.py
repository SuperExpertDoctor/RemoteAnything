"""User-initiated, local-only maintenance actions for the settings dialog."""

import re

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QMessageBox

from fleet import save_profiles
from i18n import tr
from vault import VaultError
from visual import GRAY, INK, button, label, line


def reset_archive(w):
    """Keep live connections. Retain a profile if its keyring entry cannot be erased."""
    if w.file.is_file():
        # Check profile storage before touching entries kept by the OS keyring.
        with w.file.open("r+b"):
            pass
    failed = []
    removed = []
    for node in w.nodes:
        if not node.archived:
            continue
        try:
            w.vault.remove(node.server)
        except VaultError:
            failed.append(node.server)
        else:
            removed.append(node)
    if hasattr(w, "templates"):
        w.templates.mask()
    w.form.clear_fields()
    # Write even an empty collection so an old settings.json cannot be reimported.
    save_profiles(w.file, failed)
    for node in removed:
        node.archived = False
        if not (node.active or node.conn or node.retry_at):
            w.nodes.remove(node)
            if w.filter is node:
                w.filter = None
    failures = len(failed)
    w.record_page = 0
    try:
        folder = w.record_dir
        if folder.exists():
            if folder.resolve() != folder.parent.resolve() / folder.name:
                return failures + 1
            for path in folder.iterdir():
                if not re.fullmatch(r"\d{8}-\d{6}-[a-f0-9]{10}\.json\.gz", path.name):
                    continue
                try:
                    if path.is_file() and not path.is_symlink():
                        path.unlink()
                except OSError:
                    failures += 1
    finally:
        w.form.suggest()
        w.refresh_profiles()
        if w.logbox:
            w.logbox.populate(w.logbox.key)
    return failures


def clear_logs(w):
    try:
        return w.journals.clear_all()
    finally:
        if w.logbox:
            w.logbox.populate(w.logbox.key)


def confirm(parent, title, description, action):
    dialog = QMessageBox(
        QMessageBox.Warning, title, tr("清理后不可复原。是否继续？"), parent=parent
    )
    dialog.setTextFormat(Qt.PlainText)
    dialog.setInformativeText(description)
    cancel = dialog.addButton(tr("取消"), QMessageBox.RejectRole)
    proceed = dialog.addButton(action, QMessageBox.DestructiveRole)
    proceed.setObjectName("stop")
    dialog.setDefaultButton(cancel)
    dialog.setEscapeButton(cancel)
    dialog.exec()
    approved = dialog.clickedButton() == proceed
    dialog.deleteLater()
    return approved


def add_cleanup(dialog, box, archives):
    title = tr("格式化存档信息") if archives else tr("清空日志缓存")
    description = (
        tr(
            "删除全部 SSH 存档、关联的登录凭据、任务配置和监控快照。现有连接转为临时会话。保留主机指纹、原始密钥文件、偏好设置和远端文件。"
        )
        if archives
        else tr(
            "清空本地应用日志、所有服务器会话日志和待写入的缓存。保留日志容量设置，不影响远端训练日志。"
        )
    )
    action = tr("确认格式化") if archives else tr("确认清空")
    done = tr("已格式化存档信息。") if archives else tr("已清空日志缓存。")

    def clean():
        result.clear()
        if not confirm(dialog, title, description, action):
            return
        try:
            failures = (reset_archive if archives else clear_logs)(dialog.w)
        except OSError:
            failures = 1
        if failures:
            QMessageBox.warning(
                dialog,
                title,
                tr("部分内容未能清理。请检查目录权限和系统密钥环后重试。"),
            )
        else:
            result.setText(done)

    box.addSpacing(12)
    line(box)
    label(box, title, 15, INK, 600)
    label(box, description + "\n" + tr("清理后不可复原。"), 13, GRAY, wrap=True)
    button(box, title, clean, "stop")
    result = label(box, "", 13, GRAY, wrap=True)
