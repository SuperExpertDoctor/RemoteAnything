"""Self-contained Python 3 helper, passed to the host over SSH (never installed)."""

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import threading

PAGE = 200
LIMIT = 1024 * 1024


class Problem(Exception):
    pass


def git(*args, **opts):
    # Do not write optional locks, invoke a pager, use credentials, or fetch
    # missing objects from a partial clone (also deny all transport protocols).
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(
        GIT_OPTIONAL_LOCKS="0",
        GIT_TERMINAL_PROMPT="0",
        GIT_NO_LAZY_FETCH="1",
        GIT_ALLOW_PROTOCOL="",
        LC_ALL="C",
    )
    command = [
        "git",
        "--no-pager",
        "--literal-pathspecs",
        "--no-replace-objects",
        "-c",
        "log.showSignature=false",
        "-c",
        "core.fsmonitor=false",
        "-c",
        "core.hooksPath=/dev/null",
        "-c",
        "color.ui=false",
        "-c",
        "diff.submodule=short",
        *args,
    ]
    limit = opts.get("limit", LIMIT)
    with subprocess.Popen(
        command,
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
    ) as proc:
        timer = threading.Timer(12, proc.kill)
        timer.start()
        try:
            if "lookup" in opts:
                raw = locate(proc.stdout, *opts["lookup"])
            else:
                raw = proc.stdout.read(limit + 1)
            if isinstance(raw, bytes) and len(raw) > limit:
                proc.kill()
                if opts.get("preview"):
                    return raw
                raise Problem("large")
            status = proc.wait()
        finally:
            timer.cancel()
        if status:
            if status < 0:
                raise Problem("timeout")
            if opts.get("optional"):
                return b""
            raise Problem(opts.get("error", "read"))
        return raw


def text(raw):
    return raw.decode("utf-8", "replace")


def revision(value):
    if not re.fullmatch(r"[0-9a-f]{40}(?:[0-9a-f]{24})?", value):
        raise Problem("read")
    return value


def locate(stream, query, position, direction):
    """Scan on the server, retaining only the nearest and wraparound matches."""
    query = query.casefold()
    found = wrap = None
    i = 0
    while True:
        raw = stream.readline(LIMIT + 1)
        if not raw:
            return found if found is not None else wrap
        if len(raw) > LIMIT:
            raise Problem("large")
        oid, author, subject = text(raw).rstrip("\n").split("\0", 2)
        if any(
            query in part.casefold() for part in (oid, author[:128], subject[:1024])
        ):
            if direction > 0:
                if wrap is None:
                    wrap = i
                if i > position and found is None:
                    found = i
            else:
                wrap = i
                if i < position:
                    found = i
        i += 1


def github_project():
    # Never return credentials or an arbitrary server-provided URL to the GUI.
    url = text(
        git(
            "config", "--local", "--get", "remote.origin.url", optional=True, limit=4096
        )
    ).strip()
    m = re.fullmatch(
        r"(?:https://github\.com/|git@github\.com:|ssh://git@github\.com/)([a-zA-Z0-9-]{1,39})/([a-zA-Z0-9_.-]{1,104})/?",
        url,
        re.I,
    )
    if m:
        name = re.sub(r"\.git$", "", m.group(2), flags=re.I)
        if name and name not in (".", ".."):
            return m.group(1) + "/" + name
    return ""


def activity():
    """Bounded native reflog records. A moving HEAD alone does not prove a push."""
    raw = git(
        "log",
        "-g",
        "--all",
        "--date=raw",
        "-n",
        "256",
        "--no-notes",
        "--format=%H%x00%gD%x00%gs%x00%s",
        "--",
        limit=512 * 1024,
    )
    events = []
    for line in raw.splitlines():
        fields = text(line).split("\0")
        if len(fields) != 4:
            continue
        sha, sel, reason, subject = fields
        ref, _, when = sel.rpartition("@{")
        if ref.startswith("refs/heads/") and re.match(
            r"^commit(?: \((?:initial|amend|merge)\))?:", reason
        ):
            event, branch = "commit", ref[11:]
        elif ref.startswith("refs/remotes/") and reason == "update by push":
            event, branch = "push", ref[13:]
        else:
            continue
        events.append([event, branch[:256], revision(sha), when[:32], subject[:180]])
    return {"events": events}


def github_heads(project, timeout):
    """Read only public ref advertisements over validated HTTPS. No redirects."""
    import http.client
    import ssl

    if (
        not isinstance(project, str)
        or not re.fullmatch(r"[a-zA-Z0-9-]{1,39}/[a-zA-Z0-9_.-]{1,104}", project)
        or project.split("/")[-1] in (".", "..")
    ):
        return {"error": "origin"}
    client = http.client
    conn = client.HTTPSConnection("github.com", timeout=timeout)
    try:
        conn.request(
            "GET",
            "/" + project + ".git/info/refs?service=git-upload-pack",
            headers={"User-Agent": "RemoteAnything"},
        )
        response = conn.getresponse()
        if response.status != 200:
            return {"error": "denied" if response.status in (401, 403, 404) else "http"}
        if (
            response.getheader("Content-Type", "").split(";")[0]
            != "application/x-git-upload-pack-advertisement"
        ):
            return {"error": "http"}
        data = response.read(1048577)
        if len(data) > 1048576:
            return {"error": "large"}
        refs = {}
        while len(data) >= 4:
            size = int(data[:4], 16)
            if size == 0:
                data = data[4:]
                continue
            if not 4 <= size <= len(data):
                return {"error": "http"}
            entry = data[4:size].split(b"\0", 1)[0].rstrip(b"\n")
            data = data[size:]
            match = re.fullmatch(
                rb"([a-f0-9]{40}|[a-f0-9]{64}) refs/heads/([^\s]+)", entry
            )
            if match:
                refs[text(match.group(2))] = text(match.group(1))
        return {"refs": refs}
    except ssl.SSLError:
        return {"error": "tls"}
    except (ValueError, client.HTTPException):
        return {"error": "http"}
    except OSError:
        return {"error": "network"}
    finally:
        conn.close()


def page(request):
    refs = git(
        "for-each-ref",
        "--format=%(refname)%00%(objectname)%00%(*objectname)",
        "refs/heads",
        "refs/remotes",
        "refs/tags",
    )
    current = git("symbolic-ref", "-q", "HEAD", optional=True).strip()
    head = git("rev-parse", "--verify", "-q", "HEAD", optional=True).strip()
    stamp = hashlib.sha256(refs + b"\0" + current + b"\0" + head).hexdigest()
    if request.get("stamp") and request["stamp"] != stamp:
        raise Problem("changed")
    targets = {}
    for line in refs.splitlines():
        name, obj, peeled = line.split(b"\0")
        targets[text(name)] = revision(text(peeled or obj))
    branch = request.get("branch")
    if branch and branch not in targets:
        if request.get("stamp"):
            raise Problem("changed")
        branch = ""
    tips = [targets[branch]] if branch else ["--branches", "--remotes", "--tags"]
    if head and not branch:
        tips.append(revision(text(head)))
    skip = max(0, int(request.get("skip", 0)))
    result = {"root": os.getcwd(), "stamp": stamp, "rows": [], "more": False}
    if not request.get("stamp"):
        result["github"] = github_project()
        result.update(
            refs=targets, current=text(current), head=text(head), branch=branch
        )
    if not (targets or head):
        return result
    log = [
        "log",
        "--topo-order",
        "--no-notes",
        "--no-patch",
        "--no-decorate",
        "--encoding=UTF-8",
    ]
    if request.get("lookup"):
        match = git(
            *log, "--format=%H%x00%an%x00%s", *tips, "--", lookup=request["lookup"]
        )
        if match is None:
            return {"error": "absent"}
        skip = match // PAGE * PAGE
        result.update(skip=skip, selected=match - skip)
    raw = git(
        *log,
        "-z",
        "--format=%H%x00%P%x00%an%x00%ct%x00%s",
        "--skip=" + str(skip),
        "--max-count=" + str(PAGE + 1),
        *tips,
        "--",
    )
    fields = raw.split(b"\0")[:-1]
    if len(fields) % 5:
        raise Problem("read")
    result["more"] = len(fields) > PAGE * 5
    for i in range(0, min(len(fields), PAGE * 5), 5):
        sha, parents, author, date, message = fields[i : i + 5]
        result["rows"].append(
            [
                revision(text(sha)),
                text(parents).split(),
                text(author)[:128],
                int(date),
                text(message)[:1024],
            ]
        )
    return result


def changes(request):
    commit = revision(request["commit"])
    parent = request.get("parent")
    revs = [revision(parent), commit] if parent else ["--root", commit]
    args = [
        "diff-tree",
        "-r",
        "--no-commit-id",
        "--no-renames",
        "--no-color",
        "--no-textconv",
        "--no-ext-diff",
        "--no-relative",
    ]
    if request["action"] == "diff":
        name = request["file"]
        if not name or "\0" in name:
            raise Problem("read")
        limit = 192 * 1024
        raw = git(*args, "-p", *revs, "--", name, limit=limit, preview=True)
        lines = text(raw[:limit]).split("\n")
        clipped = (
            len(raw) > limit or len(lines) > 4000 or any(len(s) > 2048 for s in lines)
        )
        return {"patch": "\n".join(s[:2048] for s in lines[:4000]), "clipped": clipped}
    # With -z, tabs and newlines in a path are data. Raw entries precede numstat.
    fields = git(*args, "--raw", "--numstat", "-z", *revs, "--").split(b"\0")[:-1]
    files = []
    i = 0
    while i < len(fields) and fields[i].startswith(b":"):
        files.append([text(fields[i + 1]), text(fields[i].split()[-1]), None, None])
        i += 2
    if len(files) > 2000:
        raise Problem("large")
    for file, stat in zip(files, fields[i:]):
        a, b, name = stat.split(b"\t", 2)
        if text(name) != file[0]:
            raise Problem("read")
        if a != b"-":
            file[2:] = [int(a), int(b)]
    return {"files": files}


def run(request):
    path = os.path.expanduser(request["path"])
    try:
        os.chdir(path)
    except (NotADirectoryError, FileNotFoundError):
        raise Problem("directory")
    except PermissionError:
        raise Problem("permission")
    if not shutil.which("git"):
        raise Problem("missing")
    reason = "permission" if os.path.lexists(".git") else "repository"
    root = git("rev-parse", "--show-toplevel", error=reason, limit=16384).rstrip(
        b"\r\n"
    )
    if request.get("exact") and not os.path.samefile(os.fsdecode(root), "."):
        return {"error": "subfolder", "parent": os.fsdecode(root)}
    os.chdir(os.fsdecode(root))
    if request["action"] == "activity":
        return activity()
    if request["action"] == "network":
        project = github_project()
        if not project or project != request.get("project"):
            return {"error": "origin"}
        return github_heads(project, max(1, min(10, int(request.get("timeout", 5)))))
    return page(request) if request["action"] == "page" else changes(request)


if __name__ == "__main__":
    try:
        response = run(json.loads(sys.argv[1]))
    except Problem as exc:
        response = {"error": str(exc)}
    except (ValueError, OSError, KeyError, IndexError):
        response = {"error": "read"}
    print("RA_GIT " + json.dumps(response, ensure_ascii=True, separators=(",", ":")))
