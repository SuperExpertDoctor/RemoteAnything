"""User-initiated, local-only maintenance actions for the settings dialog."""

import re

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QMessageBox

from fleet import save_profiles
from i18n import tr
from vault import VaultError
from visual import GRAY, button, frame, label, line

SNAPSHOT = re.compile(r"\d{8}-\d{6}-[a-f0-9]{10}\.json\.gz")


def remove_profiles(w, nodes):
    """Remove selected saved profiles only. Keep a profile if its vault is locked."""
    selected = set(nodes)
    if w.file.is_file():
        with w.file.open("r+b"):
            pass
    failures = 0
    removed = set()
    for node in w.nodes:
        if not node.archived or node not in selected:
            continue
        try:
            w.vault.remove(node.server)
        except VaultError:
            failures += 1
        else:
            removed.add(node)
    # Keep an empty collection so an old settings.json cannot be reimported.
    save_profiles(
        w.file, [n.server for n in w.nodes if n.archived and n not in removed]
    )
    if getattr(w, "templates", None) and w.templates.node in removed:
        w.templates.mask()
    if w.form.filled and w.form.filled[0] in removed:
        w.form.clear_fields()
    for node in removed:
        node.archived = False
        if not (node.active or node.conn or node.retry_at):
            w.nodes.remove(node)
            if w.filter is node:
                w.filter = None
    w.refresh_profiles()
    for view in w.log_views:
        view.populate(view.key)
    return failures


def snapshot_paths(w):
    return (
        p
        for p in w.record_dir.glob("*.json.gz")
        if SNAPSHOT.fullmatch(p.name) and p.is_file() and not p.is_symlink()
    )


def remove_snapshots(w, paths):
    folder = w.record_dir
    if not folder.exists():
        return 0
    if folder.resolve() != folder.parent.resolve() / folder.name:
        return 1
    failures = 0
    for path in paths:
        if path.parent != folder or not SNAPSHOT.fullmatch(path.name):
            failures += 1
            continue
        try:
            if path.is_file() and not path.is_symlink():
                path.unlink()
            else:
                failures += 1
        except OSError:
            failures += 1
    return failures


def reset_archive(w):
    failures = remove_profiles(w, w.nodes)
    w.form.clear_fields()
    failures += remove_snapshots(w, list(snapshot_paths(w)))
    w.render()
    return failures


def clear_logs(w):
    try:
        return w.journals.clear_all()
    finally:
        for view in w.log_views:
            view.populate(view.key)


def confirm(parent, title, description, action, question=None):
    dialog = QMessageBox(
        QMessageBox.Warning,
        title,
        question or tr("清理后不可复原。是否继续？"),
        parent=parent,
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
        result.setText(tr("清理后不可复原。"))
        if not confirm(dialog, title, description, action):
            return
        try:
            failures = (reset_archive if archives else clear_logs)(dialog.w)
        except OSError:
            failures = 1
        if archives:
            dialog.archives.sync()
        if failures:
            QMessageBox.warning(
                dialog,
                title,
                tr("部分内容未能清理。请检查目录权限和系统密钥环后重试。"),
            )
        else:
            result.setText(done)

    line(box)

    row = frame(box)
    result = label(row, tr("清理后不可复原。"), 12, GRAY, stretch=1)
    action_button = button(row, title, clean, "stop", "trash")
    action_button.setAccessibleDescription(description)
