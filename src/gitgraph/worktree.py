"""Single-shot, typed Git worktree operations for the connected Linux account."""

import hashlib
import os
import re
import signal
import subprocess
import threading

READ = {"status", "diff", "staged-diff"}
WRITE = {
    "stage",
    "unstage",
    "commit",
    "branch",
    "switch",
    "merge",
    "delete-branch",
    "rename-branch",
    "tag",
    "delete-tag",
    "stash",
    "apply",
    "pop",
    "drop",
    "cherry-pick",
    "revert",
    "fetch",
    "pull",
    "push",
    "merge-abort",
    "pick-abort",
    "revert-abort",
    "restore",
}
NETWORK = {"fetch", "pull", "push"}


def clean(value):
    # Error reports must not include credentials from configured remote URLs.
    text = value.decode("utf-8", "replace")
    text = re.sub(r"(?i)(https?://|ssh://)[^\s]+", r"\1…", text)
    return re.sub(r"(?i)(password|authorization|token)[=: ]+[^\n]+", r"\1 …", text)


def git(
    root,
    *args,
    optional=False,
    network=False,
    write=False,
    body=None,
    limit=512 * 1024,
    ok=(0,)
):
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(
        LC_ALL="C",
        GIT_OPTIONAL_LOCKS="0",
        GIT_TERMINAL_PROMPT="0",
        GIT_EDITOR=":",
        GIT_MERGE_AUTOEDIT="no",
        GIT_NO_LAZY_FETCH="1",
        GIT_ALLOW_PROTOCOL="https:ssh" if network else "",
        GIT_SSH_COMMAND="ssh -o BatchMode=yes -o ConnectTimeout=10 -o StrictHostKeyChecking=yes",
    )
    command = [
        "git",
        "--no-pager",
        "--literal-pathspecs",
        "--no-replace-objects",
        "-c",
        "core.fsmonitor=false",
        "-c",
        "color.ui=false",
        "-c",
        "credential.interactive=never",
        "-c",
        "core.quotePath=false",
    ]
    if not write:
        command.extend(["-c", "core.hooksPath=/dev/null"])
    command.extend(args)
    # Separate readers bound both pipes. A stalled helper, hook or network
    # transport cannot pin a worker indefinitely or fill the client heap.
    with subprocess.Popen(
        command,
        cwd=root,
        env=env,
        stdin=subprocess.PIPE if body else subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        start_new_session=True,
    ) as proc:

        def stop():
            if proc.poll() is not None:
                return
            try:
                if os.name == "posix":
                    os.killpg(proc.pid, signal.SIGKILL)
                else:
                    proc.kill()
            except OSError:
                pass

        def drain(stream, buf, maxsize):
            while True:
                block = stream.read1(32768)
                if not block:
                    break
                buf.extend(block)
                if len(buf) > maxsize:
                    stop()
                    break

        out, err = bytearray(), bytearray()
        readers = [
            threading.Thread(target=drain, args=(stream, data, cap), daemon=True)
            for stream, data, cap in [
                (proc.stdout, out, limit),
                (proc.stderr, err, 65536),
            ]
        ]
        for t in readers:
            t.start()
        timer = threading.Timer(40 if network else 10, stop)
        timer.start()
        try:
            if body:
                try:
                    proc.stdin.write(body)
                    proc.stdin.close()
                except BrokenPipeError:
                    pass
            status = proc.wait()
            for t in readers:
                t.join(1)
        finally:
            timer.cancel()
        if len(out) > limit or len(err) > 65536:
            raise ValueError("Git 输出超出预览上限，请在终端检查。")
        if status not in ok:
            if optional:
                return b""
            if status < 0:
                raise ValueError("Git 操作超时，请刷新确认结果。")
            raise ValueError(clean(err or out).strip()[:1900] or "Git 操作失败")
        return bytes(out)


def safe_name(name):
    if (
        not isinstance(name, str)
        or len(name) > 240
        or name.startswith(("-", "/", "."))
        or not re.fullmatch(r"[\w./+-]+", name)
        or ".." in name
        or "//" in name
        or name.endswith(("/", "."))
    ):
        raise ValueError("分支或标签名称无效")
    return name


def status(root):
    raw = git(
        root,
        "status",
        "--porcelain=v1",
        "--no-renames",
        "--ignore-submodules=all",
        "--untracked-files=all",
        "-z",
    )
    entries = raw.split(b"\0")[:-1]
    head = git(root, "rev-parse", "--verify", "HEAD", optional=True).strip()
    current = git(root, "symbolic-ref", "--short", "-q", "HEAD", optional=True).strip()
    refs = git(
        root,
        "for-each-ref",
        "--format=%(objectname) %(refname)",
        "refs/heads",
        "refs/tags",
        "refs/remotes",
    )
    stash = git(root, "stash", "list", "-n", "80", "--format=%H %s")
    staged = git(
        root,
        "diff",
        "--cached",
        "--raw",
        "--no-abbrev",
        "-z",
        "--no-renames",
        "--no-ext-diff",
        "--no-textconv",
        "--ignore-submodules=all",
        "--",
    )
    stat = os.stat(root)
    stamp = hashlib.sha256(
        b"\0".join(
            [
                str((stat.st_dev, stat.st_ino)).encode(),
                head,
                current,
                refs,
                stash,
                raw,
                staged,
            ]
        )
    )
    files = []
    for entry in entries[:2000]:
        code, path = entry[:2].decode("ascii"), entry[3:].decode("utf-8")
        try:
            s = os.lstat(os.path.join(root, path))
            stamp.update(str((s.st_ino, s.st_size, s.st_mtime_ns)).encode())
        except FileNotFoundError:
            pass
        files.append([code, path])
    return dict(
        head=head.decode(),
        branch=current.decode(),
        stamp=stamp.hexdigest(),
        files=files,
        total=len(entries),
        refs=[line.split(" ", 1) for line in refs.decode("utf-8").splitlines()[:1500]],
        stashes=[s[:350] for s in stash.decode("utf-8", "replace").splitlines()],
        remotes=git(root, "remote").decode("utf-8").splitlines()[:60],
    )


def dispatch(req):
    action = req["action"]
    writable = req.get("writable") is True
    if action not in READ and (not writable or action not in WRITE):
        raise ValueError("只读模式禁止此操作")
    root = req["path"]
    if not os.path.isabs(root) or any(c in root for c in "\n\r\0"):
        raise ValueError("仓库路径无效")
    original = os.fsdecode(git(root, "rev-parse", "--show-toplevel").rstrip(b"\r\n"))
    if not os.path.samefile(root, original):
        raise ValueError("仓库路径已变化，请重新打开")
    if action == "status":
        return status(root)
    paths = req.get("paths", [])
    if not isinstance(paths, list) or len(paths) > 256:
        raise ValueError("一次最多选择 256 个文件")
    for path in paths:
        if (
            not isinstance(path, str)
            or not path
            or len(path) > 4096
            or "\0" in path
            or path.startswith("/")
            or set(path.split("/")).intersection({"", ".", "..", ".git"})
        ):
            raise ValueError("文件路径无效")
    if action in ("diff", "staged-diff"):
        if len(paths) != 1:
            raise ValueError("请选择一个文件")
        args = [
            "diff",
            "--no-ext-diff",
            "--no-textconv",
            "--no-color",
            "--ignore-submodules=all",
        ]
        if action == "staged-diff":
            args.append("--cached")
        if req.get("untracked"):
            full = os.path.join(original, paths[0])
            if (
                not os.path.isfile(full)
                or os.path.islink(full)
                or os.path.commonpath(
                    [os.path.realpath(full), os.path.realpath(original)]
                )
                != os.path.realpath(original)
            ):
                raise ValueError("无法预览此文件")
            args.extend(["--no-index", "--", "/dev/null", paths[0]])
        else:
            args.extend(["--", paths[0]])
        raw = git(root, *args, ok=(0, 1), limit=220 * 1024)
        return {"diff": raw.decode("utf-8", "replace")}

    now = status(root)
    if req.get("stamp") != now["stamp"]:
        raise ValueError("工作区已变化，请刷新并重新确认")
    branch = now["branch"]
    refs = {ref: oid for oid, ref in now["refs"]}
    name = req.get("name", "")
    oid = req.get("oid", "")
    if oid and not re.fullmatch("[a-f0-9]{40}(?:[a-f0-9]{24})?", oid):
        raise ValueError("提交哈希无效")
    msg = req.get("message", "").strip()
    if len(msg) > 4096 or "\0" in msg:
        raise ValueError("提交说明过长或无效")
    body = None
    if action in {"stage", "unstage", "restore"}:
        changed = dict((p, s) for s, p in now["files"])
        if not paths or any(p not in changed for p in paths):
            raise ValueError("文件状态已变化")
        if action == "stage":
            args = ["add", "--", *paths]
        elif action == "unstage":
            if any(changed[p][0] in " ?" for p in paths):
                raise ValueError("请选择已暂存的文件")
            args = (
                ["reset", "-q", "HEAD", "--", *paths]
                if now["head"]
                else ["rm", "--cached", "--", *paths]
            )
        else:
            if any(changed[p][1] not in "MD" for p in paths):
                raise ValueError("仅能还原已跟踪文件的未暂存修改")
            args = ["restore", "--worktree", "--", *paths]
    elif action == "commit":
        if not msg:
            raise ValueError("请填写提交说明")
        args = ["commit", "-F", "-"]
        body = msg.encode()
    elif action in {"branch", "tag"}:
        args = [action, safe_name(name), oid or "HEAD"]
    elif action == "delete-tag":
        if "refs/tags/" + name not in refs:
            raise ValueError("标签已变化")
        args = ["tag", "-d", safe_name(name)]
    elif action in {"switch", "merge", "delete-branch", "rename-branch"}:
        if "refs/heads/" + name not in refs:
            raise ValueError("分支已变化")
        target = safe_name(name)
        if action == "switch":
            args = ["switch", "--no-guess", target]
        elif action == "merge":
            args = ["merge", "--no-edit", "refs/heads/" + target]
        elif action == "rename-branch":
            args = ["branch", "-m", target, safe_name(req["new"])]
        else:
            args = ["branch", "-d", target]
    elif action in {"cherry-pick", "revert"}:
        if not oid:
            raise ValueError("请选择提交")
        args = (
            [action, oid] if action == "cherry-pick" else ["revert", "--no-edit", oid]
        )
    elif action in {"merge-abort", "pick-abort", "revert-abort"}:
        args = [
            {
                "merge-abort": "merge",
                "pick-abort": "cherry-pick",
                "revert-abort": "revert",
            }[action],
            "--abort",
        ]
    elif action == "stash":
        args = ["stash", "push", "-u", "-m", msg or "RemoteAnything"]
    elif action in {"apply", "pop", "drop"}:
        index = int(req.get("stash", -1))
        if not 0 <= index < len(now["stashes"]):
            raise ValueError("暂存栈已变化")
        args = ["stash", action, "stash@{%d}" % index]
    elif action in NETWORK:
        remote = req.get("remote", "")
        if remote not in now["remotes"]:
            raise ValueError("请检查远端仓库名称")
        remote = safe_name(remote)
        if action == "fetch":
            args = ["fetch", "--no-recurse-submodules", remote]
        elif action == "pull":
            args = [
                "pull",
                "--no-rebase",
                "--ff-only",
                "--no-recurse-submodules",
                remote,
                safe_name(branch),
            ]
        else:
            args = [
                "push",
                "--no-force",
                "--recurse-submodules=no",
                remote,
                "HEAD:refs/heads/" + safe_name(branch),
            ]
    else:
        raise ValueError("操作无效")
    message = git(root, *args, write=True, network=action in NETWORK, body=body)
    return {"message": clean(message).strip()[:1500]}
