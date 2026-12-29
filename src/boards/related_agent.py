"""Linux-only, appended to the board and process helpers by boards.related.

Use the task agent's process identity, ancestry and single-PID signal checks.
Never send command lines, process environments or event contents to the UI.
"""

import os
import stat
import time
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from boards.worker import canonical, describe, endpoint, session_name
    from tasks.agent import (
        PROTECTED,
        act,
        annotate,
        boot_id,
        ident,
        panes,
        processes,
        same,
        uid,
    )


def directory_key(folder):
    path = canonical(folder)
    if not os.path.isdir(path) or not os.access(path, os.R_OK | os.X_OK):
        raise ValueError("无法读取日志目录，请检查远端路径和权限。")
    props = os.stat(path)
    # JSON clients on mobile must not round large filesystem identifiers.
    return path, [str(props.st_dev), str(props.st_ino)]


def writable_events(pid, path, deadline):
    """Only open, writable, still-linked event files strictly inside this tree."""
    matches = {}
    proc = Path("/proc", str(pid))
    with os.scandir(proc / "fd") as entries:
        for entry in entries:
            if time.monotonic() > deadline:
                raise TimeoutError
            try:
                target = os.readlink(entry.path)
                if not os.path.basename(target).startswith("events.out.tfevents."):
                    continue
                if (
                    not os.path.isabs(target)
                    or os.path.commonpath([path, target]) != path
                ):
                    continue
                with (proc / "fdinfo" / entry.name).open() as handle:
                    flags = next(
                        int(s.split()[1], 8) for s in handle if s.startswith("flags:")
                    )
                if (flags & os.O_ACCMODE) not in (os.O_WRONLY, os.O_RDWR):
                    continue
                props = os.stat(entry.path)
                if not stat.S_ISREG(props.st_mode) or not os.path.samestat(
                    props, os.stat(target)
                ):
                    continue
                matches[target] = props.st_mtime
                if len(matches) >= 8:
                    break
            except (OSError, StopIteration, ValueError, IndexError):
                continue
    if matches:
        return dict(
            files=[os.path.relpath(f, path)[:512] for f in matches],
            modified=max(matches.values()),
        )


def association(row, path, deadline):
    if (
        not row
        or row["uid"] != uid
        or row["name"] in PROTECTED
        or row["pid"] == os.getppid()
    ):
        return
    service = row.pop("_service") if "_service" in row else describe(row["pid"])
    if service:
        if service["path"] == path and int(service["birth"]) == row["start"]:
            try:
                port = endpoint(row, service)
            except OSError:
                port = 0
            return dict(kind="board", port=port, configured=service["port"])
        return
    files = writable_events(row["pid"], path, deadline)
    if files:
        return dict(kind="writer", **files)


def related_scan(folder, owner, services_only=False):
    path, key = directory_key(folder)
    boot = boot_id()
    deadline = time.monotonic() + 6
    rows, partial = [], False
    # Check service commands first: a large training job may hold many FDs.
    candidates, services = [], []
    for row in processes():
        if time.monotonic() > deadline or len(candidates) >= 16384:
            partial = True
            break
        row["_service"] = describe(row["pid"])
        if row["_service"]:
            services.append(row)
        candidates.append(row)
    check = (
        services
        if services_only
        else services + [r for r in candidates if not r["_service"]]
    )
    for row in check:
        if time.monotonic() > deadline or len(rows) >= 128:
            partial = True
            break
        try:
            link = association(row, path, deadline)
        except (PermissionError, TimeoutError):
            partial = True
            continue
        except OSError:
            continue
        if link and same(ident(row["pid"]), row):
            row.update(link, boot=boot, directory=key)
            rows.append(row)
    if rows:
        # Restrict the more expensive provenance lookup to matches and their parents.
        by_pid = {r["pid"]: r for r in candidates}
        lineage = {}
        for row in rows:
            current = row
            for _ in range(48):
                if not current or current["pid"] in lineage:
                    break
                lineage[current["pid"]] = current
                current = by_pid.get(current["ppid"])
        annotate(list(lineage.values()), panes())
    keys = (
        "pid",
        "name",
        "uid",
        "user",
        "boot",
        "start",
        "kind",
        "directory",
        "port",
        "configured",
        "files",
        "modified",
        "script",
        "rss",
        "cpu",
        "since",
        "origin",
        "cwd",
    )
    result = []
    for row in rows:
        item = {k: row[k] for k in keys if k in row}
        pane = row.get("tmux", {})
        item["managed"] = bool(
            row.get("_marked")
            or (
                row["kind"] == "board"
                and owner
                and pane.get("leader") == row["pid"]
                and pane.get("session") == session_name(path, owner)
            )
        )
        result.append(item)
    return dict(rows=result, path=path, partial=partial, now=time.time())


def still_related(folder, item, now):
    if not now or now["uid"] != uid or not same(now, item):
        return False
    try:
        path, key = directory_key(folder)
        if item.get("directory") != key:
            return False
        link = association(now, path, time.monotonic() + 1)
    except (ValueError, OSError):
        return False
    if not link or link["kind"] != item["kind"]:
        return False
    if link["kind"] == "board":
        return (link["port"], link["configured"]) == (item["port"], item["configured"])
    return True


def dispatch_related(req):
    folder, action = req["folder"], req["action"]
    if action in ("scan", "services"):
        return related_scan(folder, req["owner"], action == "services")
    items = req["items"]
    if not 1 <= len(items) <= 64 or len({v["pid"] for v in items}) != len(items):
        raise ValueError("一次最多操作 64 个进程")
    if action == "verify" and len(items) == 1:
        item = items[0]
        return bool(
            item.get("port")
            and item["kind"] == "board"
            and still_related(folder, item, ident(int(item["pid"])))
        )
    if action != "stop":
        raise ValueError("操作无效")
    results, pending = [], []
    for item in items:
        # Do not pass task tokens/receipts: this dialog only acts on explicit PIDs.
        target = {k: item[k] for k in ("pid", "uid", "name", "start", "boot")}
        state = act(
            target,
            0,
            req["force"],
            lambda now, item=item: still_related(folder, item, now),
        )
        result = dict(pid=target["pid"], state=state)
        results.append(result)
        if state == "已发送退出请求":
            pending.append((target, result))
    until = time.monotonic() + 2
    while pending and time.monotonic() < until:
        time.sleep(0.1)
        pending = [(t, r) for t, r in pending if same(ident(t["pid"]), t)]
    for result in results:
        if result["state"] == "已发送退出请求":
            result["state"] = "已退出"
    for _, result in pending:
        result["state"] = "仍在运行"
    return results
