"""Linux process helper. Executed over SSH without installing a service."""

import hashlib
import itertools
import os
import pwd
import re
import secrets
import stat
import sys
import shlex
import shutil
import signal
import socket
import subprocess
import time
from pathlib import Path

uid = os.geteuid()
user = pwd.getpwuid(uid).pw_name
hz = os.sysconf("SC_CLK_TCK")
uptime = float(Path("/proc/uptime").read_text().split()[0])


def info(pid, others=False):
    p = Path("/proc", str(pid))
    owner = p.stat().st_uid
    if pid <= 1 or pid == os.getpid() or (owner != uid and not others):
        return
    try:
        username = pwd.getpwuid(owner).pw_name
    except KeyError:
        username = str(owner)
    stat = (p / "stat").read_text(errors="replace")
    parts = stat.rsplit(")", 1)[1].split()
    if parts[0] in ("Z", "X", "x"):
        return
    name = stat[stat.index("(") + 1 : stat.rindex(")")][:128]
    start = int(parts[19])
    elapsed = max(0.01, uptime - start / hz)
    cpu = round(100 * (int(parts[11]) + int(parts[12])) / hz / elapsed, 1)
    try:
        cwd = os.readlink(p / "cwd")
    except OSError:
        cwd = "—"
    return {
        "pid": pid,
        "name": name,
        "user": username,
        "uid": owner,
        "foreign": owner != uid,
        "pgid": int(parts[2]),
        "ppid": int(parts[1]),
        "sid": int(parts[3]),
        "tty": int(parts[4]),
        "ticks": int(parts[11]) + int(parts[12]),
        "hz": hz,
        "start": start,
        "cwd": cwd,
        "rss": round(int(parts[21]) * os.sysconf("SC_PAGE_SIZE") / 1048576, 1),
        "cpu": cpu,
        "since": int(time.time() - elapsed),
    }


def processes(others=False):
    for p in Path("/proc").iterdir():
        if p.name.isdigit():
            try:
                row = info(int(p.name), others)
                if row:
                    yield row
            except (ValueError, IndexError, OSError):
                pass


def available(port):
    try:
        with socket.socket() as s:
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            s.bind(("127.0.0.1", port))
            s.listen()
            return True
    except OSError:
        return False


def owns_socket(base, inodes):
    for fd in (base / "fd").iterdir():
        try:
            if os.readlink(fd) in inodes:
                return True
        except OSError:
            pass
    return False


def inspect_port(port):
    inodes = set()
    owners = set()
    for f in ["/proc/net/tcp", "/proc/net/tcp6"]:
        if not os.path.isfile(f):
            continue
        with open(f) as stream:
            next(stream, None)
            for line in stream:
                parts = line.split()
                if int(parts[1].split(":")[1], 16) == port and parts[3] == "0A":
                    owners.add(int(parts[7]))
                    inodes.add("socket:[" + parts[9] + "]")
    if not inodes and available(port):
        return {"name": "空闲", "free": True}
    found = []
    for item in processes(others=uid == 0):
        base = Path("/proc", str(item["pid"]))
        try:
            if owns_socket(base, inodes):
                try:
                    with (base / "cmdline").open("rb") as args:
                        words = args.read(8192).decode(errors="replace").split("\0")
                    item["board"] = any(
                        os.path.basename(s) in ("tensorboard", "tensorboard.main")
                        for s in words[:5]
                    )
                    if item["board"]:
                        for i, s in enumerate(words[:-1]):
                            if s == "--logdir":
                                item["logdir"] = words[i + 1]
                            if s.startswith("--logdir="):
                                item["logdir"] = s[9:]
                except OSError:
                    pass
                found.append(item)
        except OSError:
            pass
    if uid != 0 and owners - {uid}:
        return {"name": "占用或无权限", "cwd": "—", "permission": True}
    if len(found) == 1:
        return found[0]
    return {
        "name": "多个进程共享" if found else "占用或无权限",
        "cwd": "—",
        "permission": not found and uid != 0 and bool(inodes),
    }


PROTECTED = {
    "systemd",
    "init",
    "sshd",
    "sshd-session",
    "sudo",
    "dbus-daemon",
    "tmux: server",
}


def ident(pid, others=False):
    try:
        return info(pid, others)
    except (ValueError, IndexError, OSError):
        return None


def marked(pid, token):
    if not token or not re.fullmatch("[a-f0-9]{24}", token):
        return False
    try:
        with open(f"/proc/{pid:d}/environ", "rb") as env:
            return ("RA_JOB=" + token).encode() in env.read(131072).split(b"\0")
    except OSError:
        return False


def receipt(token):
    return hashlib.sha256(token.encode("ascii")).hexdigest()


def matches_receipt(pid, item):
    if not item.get("boot") or item["boot"] != boot_id():
        return False
    try:
        with open(f"/proc/{pid:d}/environ", "rb") as env:
            match = re.search(rb"(?:^|\x00)RA_JOB=([a-f0-9]{24})\x00", env.read(131072))
        return bool(match and receipt(match[1].decode()) == item["receipt"])
    except OSError:
        return False


def same(now, item):
    return (
        now
        and (not item.get("boot") or item["boot"] == boot_id())
        and now["start"] == item["start"]
        and now["uid"] == item.get("uid", uid)
        and (
            marked(now["pid"], item["token"])
            if item.get("token")
            else matches_receipt(now["pid"], item) if item.get("receipt")
            else now["name"] == item["name"]
        )
    )


def act(item, port, force, validate=None):
    pid = int(item["pid"])
    fd = None
    try:
        if pid <= 1 or pid in {os.getpid(), os.getppid()}:
            return "受保护的进程"
        if hasattr(os, "pidfd_open") and hasattr(signal, "pidfd_send_signal"):
            try:
                fd = os.pidfd_open(pid)
            except OSError:
                pass
        now = ident(pid, uid == 0)
        if not same(now, item):
            return "身份已变化，已跳过"
        if now["name"] in PROTECTED:
            return "受保护的进程"
        if validate and not validate(now):
            return "关联已变化，已跳过"
        if port:
            owner = inspect_port(port)
            if owner.get("pid") != pid or not same(owner, item):
                return "端口已变化，已跳过"
        sig = signal.SIGKILL if force else signal.SIGTERM
        if (item.get("token") or item.get("receipt")) and now["pgid"] == pid and same(ident(pid), item):
            # A detached process group we created, never the client's SSH group.
            os.killpg(pid, sig)
        elif fd is not None:
            signal.pidfd_send_signal(fd, sig)
        elif same(ident(pid, uid == 0), item):
            os.kill(pid, sig)
        else:
            return "身份已变化，已跳过"
        return "已发送退出请求"
    except ProcessLookupError:
        return "已退出"
    except OSError:
        return "无法操作，请检查权限"
    finally:
        if fd is not None:
            os.close(fd)


def capabilities(req):
    """Read-only discovery. Never execute a workspace interpreter to list it."""
    home = Path.home()
    managers = {}
    envs = []
    seen = set()
    workspace = req.get("workspace", "")
    bases = [
        home / name
        for name in (
            "miniconda3",
            "anaconda3",
            "miniforge3",
            "mambaforge",
            "micromamba",
        )
    ]
    bases += [
        Path("/opt") / name
        for name in ("conda", "miniconda3", "anaconda3", "miniforge3")
    ]
    for v in ("CONDA_PREFIX", "MAMBA_ROOT_PREFIX"):
        if os.getenv(v):
            bases.insert(0, Path(os.environ[v]))
    search = [home / ".local/bin", home / ".pyenv/bin", home / ".cargo/bin"] + [
        b / "bin" for b in bases
    ]
    for key in (
        "tmux",
        "nohup",
        "bash",
        "python3",
        "python",
        "conda",
        "mamba",
        "micromamba",
        "uv",
        "poetry",
        "pipenv",
        "pyenv",
        "virtualenv",
        "pip",
        "pip3",
    ):
        exe = shutil.which(key)
        if not exe and key not in ("tmux", "nohup", "bash"):
            exe = shutil.which(key, path=os.pathsep.join(map(str, search)))
        if exe and os.path.isabs(exe):
            managers[key] = exe
    if managers.get("conda"):
        bases.insert(0, Path(managers["conda"]).parent.parent)

    def add(exe, kind, name):
        path = str(exe)
        if len(envs) >= 96 or path in seen or len(path) > 4096:
            return
        if os.path.isabs(path) and os.path.isfile(path) and os.access(path, os.X_OK):
            seen.add(path)
            envs.append({"source": kind, "name": name, "path": path})

    def env(prefix, kind):
        add(prefix / "bin/python", kind, prefix.name)

    def scan(parent, kind):
        try:
            for p in sorted(itertools.islice(parent.iterdir(), 128)):
                if len(envs) >= 96:
                    return
                env(p, kind)
        except OSError:
            pass

    for key in ("python3", "python"):
        if key in managers:
            add(managers[key], "PATH", key)
    if workspace and len(workspace) < 4096:
        root = Path(workspace).expanduser().absolute()
        for name in (".venv", "venv", "env"):
            env(root / name, "venv")
    if os.getenv("VIRTUAL_ENV"):
        env(Path(os.environ["VIRTUAL_ENV"]), "venv")
    try:
        with (home / ".conda/environments.txt").open() as stream:
            for line in stream.read(32768).splitlines()[:128]:
                if line.startswith("/"):
                    env(Path(line), "Conda")
    except (OSError, UnicodeError):
        pass
    for base in dict.fromkeys(bases):
        env(base, "Conda")
        scan(base / "envs", "Conda")
    for path, kind in [
        (home / ".conda/envs", "Conda"),
        (home / ".pyenv/versions", "pyenv"),
        (home / ".cache/pypoetry/virtualenvs", "Poetry"),
        (home / ".local/share/virtualenvs", "Pipenv"),
        (home / ".virtualenvs", "venv"),
        (home / ".local/share/uv/python", "uv"),
    ]:
        scan(path, kind)
    return {"tools": managers, "envs": envs}



def output_folder():
    # Only the SSH user may read these private, bounded nohup tails.
    folder = Path.home() / ".cache" / "remoteanything-output"
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    info = folder.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != uid or info.st_mode & 0o077:
        raise ValueError("日志目录权限无效")
    return folder


def start_detached(child, env, token):
    """A detached pipe reader keeps at most two 256 KiB segments per job."""
    directory = output_folder()
    tails = []
    for f in directory.glob("*.tail*"):
        if re.fullmatch(r"[0-9a-f]{64}\.tail(\.1)?", f.name):
            try:
                tails.append((f.lstat().st_mtime, f))
            except FileNotFoundError:
                continue
    for _, old in sorted(tails, reverse=True)[126:]:
        old.unlink(missing_ok=True)
    path = str(directory / (token + ".tail"))
    # Never inherit the SSH channel. The consumer exits at EOF even after a disconnect.
    reader = r"""
import os,sys
path=sys.argv[1]
fd=-1
size=0
while True:
    block=os.read(0,32768)
    if not block:break
    try:
        if fd<0 or size+len(block)>262144:
            if fd>=0:
                os.close(fd)
                fd=-1
                os.replace(path,path+'.1')
            fd=os.open(path,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600)
            size=0
        size+=os.write(fd,block)
    except OSError:
        # Keep draining so full disks cannot break the training script's pipe.
        if fd>=0: os.close(fd)
        while os.read(0,32768):pass
        break
"""
    r, w = os.pipe()
    try:
        null = (os.POSIX_SPAWN_OPEN, 2, os.devnull, os.O_WRONLY, 0)
        os.posix_spawn(sys.executable, [sys.executable, "-I", "-S", "-c", reader, path],
                       os.environ, setsid=True, file_actions=[
                           (os.POSIX_SPAWN_DUP2, r, 0), null, (os.POSIX_SPAWN_DUP2, 2, 1)])
        return os.posix_spawn("/bin/sh", child, env, setsid=True, file_actions=[
            (os.POSIX_SPAWN_OPEN, 0, os.devnull, os.O_RDONLY, 0),
            (os.POSIX_SPAWN_DUP2, w, 1), (os.POSIX_SPAWN_DUP2, w, 2)])
    finally:
        os.close(r)
        os.close(w)


def output(req):
    if len(req.get("items", [])) != 1:
        raise ValueError("缺少目标")
    item = req["items"][0]
    if req.get("pane_id"):
        pane = dispatch(dict(req, action="pane"))
        data = subprocess.check_output(
            ["tmux", "capture-pane", "-p", "-S", "-150", "-t", pane["pane_id"]],
            stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL, timeout=3)
    else:
        token = item.get("receipt") or receipt(item.get("token", ""))
        if item.get("mode") != "nohup" or not re.fullmatch("[0-9a-f]{64}", token):
            raise ValueError("无可读取的输出")
        data = b""
        for suffix in (".tail.1", ".tail"):
            try:
                fd = os.open(output_folder() / (token + suffix), os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
            except FileNotFoundError:
                continue
            try:
                meta = os.fstat(fd)
                if not stat.S_ISREG(meta.st_mode) or meta.st_uid != uid or meta.st_nlink != 1:
                    raise ValueError("日志文件无效")
                data += os.pread(fd, 32768, max(0, meta.st_size - 32768))
            finally:
                os.close(fd)
    return {"text": data[-32768:].decode("utf8", "replace").rstrip()}


def launch(d):
    path = Path(d["script"]).expanduser().absolute()
    if path.suffix.lower() not in (".sh", ".py") or not path.is_file():
        raise ValueError("找不到 .py 或 .sh 文件")
    if not os.access(path, os.R_OK):
        raise ValueError("脚本不可读")
    cwd = Path(d["cwd"]).expanduser().absolute() if d.get("cwd") else path.parent
    if not cwd.is_dir():
        raise ValueError("工作目录不存在")
    argv = d.get("args", [])
    if (
        not isinstance(argv, list)
        or len(argv) > 256
        or any(not isinstance(x, str) or "\0" in x for x in argv)
        or sum(map(len, argv)) > 16384
    ):
        raise ValueError("脚本参数无效或过长")
    py = path.suffix.lower() == ".py"
    interpreter = (d.get("interpreter") or "python3") if py else "bash"
    interpreter = os.path.expanduser(interpreter)
    if not interpreter.startswith("/") and interpreter not in (
        "python",
        "python3",
        "bash",
    ):
        raise ValueError("请提供解释器的绝对路径")
    exe = shutil.which(interpreter)
    if not exe or not os.path.isabs(exe):
        raise ValueError("找不到解释器")
    token = secrets.token_hex(12)
    session = ""
    if py and not re.fullmatch(r"python(?:\d+(?:\.\d+)*)?(?:t)?", Path(exe).name):
        raise ValueError("请指定 Python 解释器")
    extra = {}
    if py:
        prefix = Path(exe).parent.parent
        extra["PATH"] = (
            str(Path(exe).parent) + os.pathsep + os.environ.get("PATH", "/usr/bin:/bin")
        )
        if (prefix / "conda-meta").is_dir():
            extra.update(CONDA_PREFIX=str(prefix), CONDA_DEFAULT_ENV=prefix.name)
        elif (prefix / "pyvenv.cfg").is_file():
            extra["VIRTUAL_ENV"] = str(prefix)
    cmd = [exe, str(path)] + argv
    mode = d["mode"]
    null = subprocess.DEVNULL
    env = dict(os.environ, RA_JOB=token, RA_MODE=mode)
    env.update(extra)
    code = None
    if mode == "tmux":
        tmux = shutil.which("tmux")
        if not tmux:
            raise ValueError("未安装 tmux，请改用 nohup")
        session = "ra-job-" + token
        # Use a single quoted shell command; legacy tmux does not support -e.
        command = (
            "exec env RA_MODE=tmux RA_JOB="
            + token
            + " "
            + " ".join(
                shlex.quote(v) for v in [k + "=" + v for k, v in extra.items()] + cmd
            )
        )
        result = subprocess.run(
            [
                tmux,
                "new-session",
                "-d",
                "-s",
                session,
                "-c",
                str(cwd),
                "-P",
                "-F",
                "#{pane_pid}",
                command,
            ],
            check=False,
            stdin=null,
            stdout=subprocess.PIPE,
            stderr=null,
            timeout=5,
        )
        if result.returncode or not result.stdout.strip().isdigit():
            raise ValueError("tmux 启动失败，请检查版本或改用 nohup")
        pid = int(result.stdout)
    elif mode == "nohup":
        if not shutil.which("nohup"):
            raise ValueError("未安装 nohup")
        # The fixed wrapper never interprets data from argv as shell code.
        child = [
            "sh",
            "-c",
            'cd -- "$1" && shift && exec nohup "$@"',
            "ra",
            str(cwd),
        ] + cmd
        env["PYTHONUNBUFFERED"] = "1"
        pid = start_detached(child, env, receipt(token))
    else:
        raise ValueError("启动方式无效")
    time.sleep(0.16)
    row = None
    for _ in range(25):
        if mode == "nohup":
            done, status = os.waitpid(pid, os.WNOHANG)
            if done:
                code = (
                    os.waitstatus_to_exitcode(status)
                    if hasattr(os, "waitstatus_to_exitcode")
                    else status >> 8
                )
                break
        row = ident(pid)
        if not row or marked(pid, token):
            break
        time.sleep(0.04)
    if row and not marked(pid, token):
        raise ValueError("已发出启动请求，无法验证进程，请刷新列表")
    return {
        "pid": pid,
        "script": str(path),
        "interpreter": exe,
        "has_args": bool(argv),
        "cwd": str(cwd),
        "session": session,
        "boot": boot_id(),
        "mode": mode,
        "token": token,
        "receipt": receipt(token),
        "name": row["name"] if row else path.name,
        "start": row["start"] if row else -1,
        "uid": uid,
        "running": bool(row),
        "code": code,
    }


def boot_id():
    try:
        return Path("/proc/sys/kernel/random/boot_id").read_text().strip()
    except OSError:
        return ""


def panes():
    # A single lookup for the whole account. No window titles or command text.
    if not shutil.which("tmux"):
        return []
    try:
        fields = [
            "session_name",
            "window_index",
            "pane_index",
            "pane_pid",
            "pane_tty",
            "pane_id",
            "session_id",
            "pane_dead",
        ]
        cmd = [
            "tmux",
            "list-panes",
            "-a",
            "-F",
            "\t".join("#{" + k + "}" for k in fields),
        ]
        out = subprocess.run(
            cmd,
            check=False,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=2,
        )
        result = []
        for line in out.stdout[:131072].decode(errors="replace").splitlines():
            v = line.split("\t")
            if (
                len(v) == 8
                and v[7] == "0"
                and all(x.isdigit() for x in v[1:4])
                and re.fullmatch(r"%[0-9]+", v[5])
                and re.fullmatch(r"\$[0-9]+", v[6])
            ):
                result.append(
                    {
                        "session": v[0][:96],
                        "window": int(v[1]),
                        "pane": int(v[2]),
                        "leader": int(v[3]),
                        "tty": v[4],
                        "pane_id": v[5],
                        "session_id": v[6],
                    }
                )
        return result[:512]
    except (OSError, subprocess.TimeoutExpired):
        return []


def tty_name(r):
    try:
        dev = r["tty"]
        return (
            f"/dev/pts/{os.minor(dev):d}"
            if dev > 0 and 136 <= os.major(dev) <= 143
            else ""
        )
    except (ValueError, OverflowError):
        return ""


def clues(r):
    # Only return a launcher label or a basename. Never return argv / environ.
    p = Path("/proc", str(r["pid"]))
    try:
        with (p / "cmdline").open("rb") as f:
            words = f.read(4096).decode(errors="replace").split("\0")[:40]
    except OSError:
        words = []
    names = [os.path.basename(x) for x in words if x and not x.startswith("-")][:12]
    r["script"] = next(
        (x[:128] for x in names if x.endswith((".py", ".sh")) and "\n" not in x), ""
    )
    program = (r["name"] + " " + " ".join(names[:3])).lower()
    for k, v in (
        ("torchrun", "torchrun"),
        ("torch.distributed.run", "torchrun"),
        ("deepspeed", "DeepSpeed"),
        ("accelerate", "Accelerate"),
        ("mpirun", "MPI"),
        ("tensorboard", "TensorBoard"),
    ):
        if k in program:
            r["launcher"] = v
            break
    if r["uid"] == uid:
        try:
            with (p / "environ").open("rb") as f:
                env = f.read(65536)
                marker = re.search(rb"(?:^|\0)RA_MODE=(nohup|tmux)\0", env)
                if marker:
                    r["_marker"] = marker.group(1).decode()
                    r["_marked"] = bool(re.search(rb"(?:^|\0)RA_JOB=[a-f0-9]{24}\0", env))
        except OSError:
            pass
    try:
        with (p / "cgroup").open("rb") as f:
            cgroup = f.read(4096).decode(errors="ignore")
        if re.search(r"/(?:docker[/\-]|kubepods|cri-containerd-)", cgroup):
            r["container"] = "container"
        m = re.search(r"/([\w.@:-]+\.service)(?:/|\n|$)", cgroup)
        if m and not m[1].startswith(("user@", "sshd.", "ssh.")):
            r["service"] = m[1][:96]
    except OSError:
        pass
    if any(
        x in " ".join(words[:3]).lower() for x in (".vscode-server/", "/remote-cli/")
    ):
        r["_ide"] = "VS Code"
    if any(
        x in " ".join(words[:4]).lower()
        for x in ("pycharm_helpers", "pydevd.py", "pycharm/")
    ):
        r["_ide"] = "PyCharm"


def annotate(rows, sessions, managed=()):
    bypid = {r["pid"]: r for r in rows}
    byleader = {p["leader"]: p for p in sessions}
    for r in rows:
        clues(r)
    current_boot = boot_id()
    owners = {
        x["pid"]: x
        for x in managed
        if (x.get("token") or x.get("receipt"))
        and x.get("mode") in ("tmux", "nohup")
        and x["pid"] in bypid
        and (not x.get("boot") or x["boot"] == current_boot)
        and same(bypid[x["pid"]], x)
    }
    for r in rows:
        chain = []
        cur = r
        seen = set()
        while (
            cur
            and len(chain) < 48
            and cur["uid"] == r["uid"]
            and cur["pid"] not in seen
        ):
            seen.add(cur["pid"])
            chain.append(cur)
            parent = bypid.get(cur["ppid"])
            if parent and parent["start"] > cur["start"]:
                break
            cur = parent
        root = next((v for v in chain if v["pid"] in owners), None)
        matching = next(
            (byleader[v["pid"]] for v in chain if v["pid"] in byleader), None
        )
        pane = matching
        # A pane must be the process's ancestor, or a matching controlling PTY.
        # Do not inherit an interactive session after setsid().
        if pane and (
            r["uid"] != uid
            or (tty_name(r) != pane["tty"] and r["pid"] != pane["leader"])
        ):
            pane = None
        launcher = next((v for v in reversed(chain) if v.get("launcher")), None)
        if launcher:
            r["launcher"] = launcher["launcher"]
        # An explicitly executed script can own multiple launchers/workers.
        script_root = next((v for v in reversed(chain)
                            if v.get("script") and v["sid"] == r["sid"]
                            and v["pgid"] == r["pgid"] and v["name"] not in PROTECTED), None)
        group = root or script_root or launcher or r
        r.update(
            group=group["pid"],
            group_start=group["start"],
            origin="unknown",
            evidence="",
        )
        if root:
            r.update(
                origin=owners[root["pid"]]["mode"], evidence="record", managed=True
            )
        if pane:
            r["tmux"] = pane
            if not root:
                r.update(origin="tmux", evidence="pane")
        if r["origin"] != "unknown":
            continue
        if r.get("_marker") and r.get("_marked"):
            r.update(origin=r["_marker"], evidence="marker")
            continue
        for v in chain:
            name = v["name"].lower()
            how = v.get("_ide")
            if re.fullmatch(r"screen(?:-\d+(?:\.\d+)*)?", name):
                how = "screen"
            elif name in ("slurmstepd", "srun", "sbatch"):
                how = "Slurm"
            elif name.startswith("sshd") and r["tty"]:
                how = "SSH"
            if how:
                r.update(origin=how, evidence="ancestry")
                break
        if r["origin"] == "unknown":
            if r.get("service"):
                r.update(origin="systemd", evidence="cgroup")
            elif r.get("container"):
                r.update(origin="Container", evidence="cgroup")
    for r in rows:
        r.pop("_marker", None)
        r.pop("_marked", None)
        r.pop("_ide", None)
    return rows



# Shared with telemetry.sample_code. Keep the sampler self-contained.
def writable_disks():
    import os
    import re
    import shutil
    paths = [("/", "/"), ("~", os.path.expanduser("~"))]
    devices = {}
    missing = False
    try:
        with open("/proc/self/mountinfo", errors="replace") as mounts:
            for row in mounts:
                fields, sep, info = row.partition(" - ")
                left, right = fields.split(), info.split()
                if not sep or len(left) < 6 or len(right) < 2:
                    missing = True
                    continue
                fs, source = right[:2]
                if source.startswith("/dev/"):
                    devices.setdefault(left[2], source[:128])
                if "ro" in left[5].split(",") or fs in ("squashfs", "iso9660", "tmpfs", "devtmpfs", "proc", "sysfs", "ramfs", "autofs"):
                    continue
                target = re.sub(r"\\([0-7]{3})", lambda m: chr(int(m.group(1), 8)), left[4])
                if (source.startswith("/dev/") or fs == "zfs" or
                        (fs in ("9p", "drvfs") and re.fullmatch(r"/mnt/[a-zA-Z]", target))):
                    if not target.startswith(("/proc/", "/sys/", "/dev/", "/run/", "/var/lib/docker/")):
                        paths.append((target, target))
                if len(paths) >= 1024:
                    missing = True
                    break
    except OSError:
        missing = True
    disks, seen = [], set()
    for mount, path in paths:
        try:
            st = os.stat(path)
            if st.st_dev in seen or not os.path.isdir(path):
                continue
            usage = os.statvfs(path)
            if usage.f_flag & os.ST_RDONLY:
                continue
            size = shutil.disk_usage(path)
            if size.total <= 0:
                continue
            if len(disks) == 128:
                missing = True
                break
            device = devices.get("%s:%s" % (os.major(st.st_dev), os.minor(st.st_dev)), "")
            disks.append([mount[:512], max(0, size.free), size.total, size.used, device])
            seen.add(st.st_dev)
        except OSError:
            missing = True
    return disks, not missing and bool(disks)
# End shared disk sampler.

def survey(req):
    limit = min(4096, max(32, int(req.get("limit", 4096))))
    rows = list(itertools.islice(processes(bool(req.get("others"))), limit + 1))
    sessions = panes() if req.get("panes") is None else req["panes"][:512]
    complete = len(rows) <= limit
    rows = annotate(rows[:limit], sessions, req.get("items", ()))
    gpu = None
    if req.get("gpu") and shutil.which("nvidia-smi"):
        try:
            cmd = [
                "nvidia-smi",
                "--query-gpu=index,uuid,utilization.gpu",
                "--format=csv,noheader,nounits",
            ]
            cards = {}
            for line in (
                subprocess.check_output(cmd, stderr=subprocess.DEVNULL, timeout=4)
                .decode()
                .splitlines()
            ):
                i, uuid, util = map(str.strip, line.split(","))
                cards[uuid] = (int(i), int(util) if util.isdigit() else None)
            cmd[1] = "--query-compute-apps=gpu_uuid,pid,used_gpu_memory"
            procs = subprocess.check_output(
                cmd, stderr=subprocess.DEVNULL, timeout=4
            ).decode()
            gpu = []
            for line in procs.splitlines()[:4096]:
                uuid, pid, mem = map(str.strip, line.split(","))
                if uuid in cards and pid.isdigit():
                    i, util = cards[uuid]
                    gpu.append([int(pid), i, int(mem) if mem.isdigit() else None, util])
        except (ValueError, OSError, subprocess.SubprocessError):
            gpu = None
    boot = boot_id()
    if req.get("action") == "list":
        for row in rows:
            row["boot"] = boot
    return {
        "rows": rows,
        "panes": sessions,
        "storage": writable_disks() if req.get("storage") else None,
        "complete": complete,
        "boot": boot,
        "stamp": time.time(),
        "uptime": uptime,
        "uid": uid,
        "gpu": gpu,
    }


def directory(req):
    path = Path(req["path"]).expanduser().resolve(strict=True)
    if (
        not path.is_dir()
        or str(path) == "/"
        or not os.access(str(path), os.R_OK | os.X_OK)
    ):
        raise ValueError("目录不可用或未授权")
    size = None
    if req.get("measure"):
        result = subprocess.run(
            ["du", "-skx", "--", str(path)],
            check=False,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=11,
            stdin=subprocess.DEVNULL,
        )
        if result.returncode:
            raise ValueError("目录统计不完整")
        size = int(result.stdout.split()[0]) * 1024
    return {"path": str(path), "size": size}


def dispatch(req):
    action = req["action"]
    port = int(req.get("port", 0))
    if not 0 <= port <= 65535:
        raise ValueError("端口无效")
    items = req.get("items", [])
    if action in ("end", "pane", "status") and any(x.get("boot") and x["boot"] != boot_id() for x in items):
        raise ValueError("服务器已重启，请刷新")
    if len(items) > 64:
        raise ValueError("一次最多操作 64 个进程")
    if action == "capabilities":
        return capabilities(req)
    if action == "launch":
        return launch(req)
    if action == "status":
        return [same(ident(int(x["pid"])), x) is True for x in items]
    if action == "list":
        return survey(req)["rows"]
    if action == "survey":
        return survey(req)
    if action == "directory":
        return directory(req)
    if action == "output":
        return output(req)
    if action == "pane":
        if len(items) != 1:
            raise ValueError("缺少目标")
        row = ident(int(items[0]["pid"]))
        if not same(row, items[0]):
            raise ValueError("进程已变化")
        target = next(
            (
                p
                for p in panes()
                if p["tty"] == tty_name(row) and p["pane_id"] == req["pane_id"]
                and (not req.get("session_id") or req["session_id"] == p["session_id"])
            ),
            None,
        )
        if not target:
            raise ValueError("会话已失效，请刷新")
        return target
    if action == "inspect" and port:
        row = inspect_port(port)
        if not row.get("free"):
            row["suggest"] = next((i for i in range(6006, 6134) if available(i)), None)
        return row
    if action == "end" and items and (not port or len(items) == 1):
        if req.get("boot") and req["boot"] != boot_id():
            raise ValueError("服务器已重启，请重新选择进程")
        result = [
            str(x["pid"]) + " " + act(x, port, bool(req.get("force"))) for x in items
        ]
        pending = {
            i for i, line in enumerate(result) if line.endswith("已发送退出请求")
        }
        until = time.monotonic() + 1.8
        while pending and time.monotonic() < until:
            time.sleep(0.10)
            pending = {
                i
                for i in pending
                if same(ident(int(items[i]["pid"]), uid == 0), items[i])
            }
        for i in pending:
            result[i] += " · 仍在运行"
        if port and not pending and not inspect_port(port).get("free"):
            result[0] += " · 端口未释放"
        return result
    raise ValueError("操作无效")
