"""Saved server profiles and long-lived, independent SSH workers."""

import json
import posixpath
import threading
import time
from collections import deque
from dataclasses import asdict, dataclass, field, replace
from pathlib import PurePosixPath

from boards.port_allocator import bind, switch
from monitor import DISCOVER, PROCESS_SCRIPT, Sampler, run_json
from remote import MANAGER, start_command
from session import (
    Config,
    LoginRejected,
    Tunnel,
    background,
    close_ssh,
    connect,
    gpu_query,
    read_available,
)
from telemetry import sample_code


def experiment_name(logdir):
    folder = PurePosixPath(logdir)
    parent = folder.parent.name
    return (parent if parent and parent != "~" else folder.name) or "TensorBoard"


@dataclass
class Board:
    name: str
    local: int
    remote: int
    env: str = "base"
    logdir: str = "~/runs"
    mode: str = "launch"
    conda: str | None = None
    auto_name: bool = False
    last_local: int = 0
    last_remote: int = 0
    last_open: float = 0
    last_success: float = 0
    good_env: str = ""
    good_conda: str | None = ""
    previous: list = field(default_factory=list)
    runtime: str = "tmux"

    def __post_init__(self):
        if self.mode == "launch" and (self.auto_name or self.name in ("", "默认实验")):
            self.auto_name = True
            self.name = experiment_name(self.logdir)
        if not self.name:
            self.name = "TensorBoard"


@dataclass
class Server:
    name: str
    host: str
    user: str
    ssh: int = 22
    auth: str = "password"
    key: str = ""
    interval: int = 3
    conda: str = ""
    boards: list[Board] = field(default_factory=list)
    watches: list = field(default_factory=list)
    credential_id: str = field(default="", compare=False)
    git_paths: list[str] = field(default_factory=list, compare=False)

    @property
    def default_name(self):
        return f"{self.host}-{self.user}-{self.ssh}"

    @property
    def display(self):
        if self.name == self.default_name:
            return self.name
        return f"{self.name}  ·  {self.user}@{self.host}:{self.ssh}"

    def config(self, task=None):
        kw = {
            k: getattr(self, k)
            for k in ("host", "user", "ssh", "auth", "key", "interval", "conda")
        }
        if task:
            kw.update(
                {
                    k: v
                    for k, v in asdict(task).items()
                    if k in Config.__dataclass_fields__ and v is not None
                }
            )
        else:
            kw["mode"] = "gpu"
        return Config(**kw)


def available_port(start, taken):
    for port in range(start, 65536):
        if port not in taken:
            return port
    raise ValueError("无可用端口。")


def ports(servers, server, exclude=None):
    used = [b for s in servers for b in s.boards if b is not exclude]
    return (
        {b.local for b in used},
        {
            b.remote
            for s in servers
            if s.host.lower() == server.host.lower() and s.ssh == server.ssh
            for b in s.boards
            if b is not exclude
        },
    )


def directory(path):
    # Pure lexical equivalences are also checked with realpath on the server.
    return posixpath.normpath(path.strip())


def merge_boards(boards):
    """Older versions allowed identical paths. Retain the last successful configuration."""
    unique = {}
    for board in boards:
        key = directory(board.logdir) if board.mode == "launch" else id(board)
        prior = unique.get(key)
        if prior:
            winner = max(
                (prior, board),
                key=lambda b: (
                    b.last_success,
                    bool(b.last_remote and b.last_local),
                    b.last_open,
                ),
            )
            other = prior if winner is board else board
            previous = asdict(other)
            winner.previous.extend(previous.pop("previous", []))
            winner.previous.append(previous)
            winner.last_open = max(board.last_open, prior.last_open)
            unique[key] = winner
        else:
            unique[key] = board
    return list(unique.values())


def load_profiles(file, legacy=None):
    if file.is_file():
        raw = json.loads(file.read_text(encoding="utf-8"))
        result = []
        for item in raw["servers"]:
            tasks = [Board(**b) for b in item.pop("boards")]
            item.pop("group", None)
            item.pop("reconnect", None)
            server = Server(**item, boards=tasks)
            if not server.name or (
                raw.get("version", 1) in (1, 2)
                and server.name in (server.host, f"{server.host}@{server.user}")
            ):
                server.name = server.default_name
            result.append(server)
        return result
    if legacy and legacy.is_file():
        raw = json.loads(legacy.read_text(encoding="utf-8"))
        old = Config(**{k: raw[k] for k in raw if k in Config.__dataclass_fields__})
        if old.host:
            server = Server(
                f"{old.host}-{old.user}-{old.ssh}",
                old.host,
                old.user,
                old.ssh,
                old.auth,
                old.key,
                old.interval,
                old.conda,
            )
            if old.mode != "gpu":
                server.boards.append(
                    Board(
                        "默认实验", old.local, old.remote, old.env, old.logdir, old.mode
                    )
                )
            return [server]
    return []


def save_profiles(file, servers):
    file.parent.mkdir(parents=True, exist_ok=True)
    temp = file.with_suffix(".tmp")
    temp.write_text(
        json.dumps(
            {"version": 3, "servers": [asdict(s) for s in servers]},
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf8",
    )
    temp.replace(file)


class Connection:
    """A single transport and one GPU sampler per server."""

    def __init__(self, server, hosts, emit, confirm):
        self.cfg = server.config()
        self.auth_failed = False
        self.rules = tuple(server.watches)
        self.retryable = False
        self.hosts, self.emit, self.confirm = hosts, emit, confirm
        self.stop, self.refresh = threading.Event(), threading.Event()
        self.transport = None
        self.owner = ""
        self.checking = False
        self.check_at = 0
        self.tasks = set()
        self.lock = threading.Lock()

    def discover(self, paths, force=False):
        if (
            not paths
            or not self.transport
            or self.stop.is_set()
            or self.checking
            or not force
            and time.monotonic() < self.check_at
        ):
            return
        self.checking = True
        self.check_at = time.monotonic() + 30

        def query():
            try:
                items = inspect_jobs(self.transport, paths, self.owner)
                self.emit("instances", (paths, items))
            except Exception as exc:
                if force:
                    self.emit("discovery_error", str(exc))
            finally:
                self.checking = False

        background(query)

    def start(self, board, emit, recovery=None, reuse=None):
        with self.lock:
            if self.stop.is_set() or not self.transport:
                raise RuntimeError("服务器已断开。")
            job = Task(self.transport, board, emit, self.owner, recovery)
            job.reused = reuse
            self.tasks.add(job)

        def run():
            try:
                job.run()
            finally:
                with self.lock:
                    self.tasks.discard(job)
                job.done.set()
                emit("done", None)

        background(run)
        return job

    def cancel(self):
        self.stop.set()
        self.refresh.set()

    def sample(self):
        sampler = Sampler(self.transport, sample_code(PROCESS_SCRIPT))
        try:
            self.sample_loop(sampler)
        finally:
            sampler.close()

    def sample_loop(self, sampler):
        while not self.stop.is_set():
            self.refresh.clear()
            try:
                rows = gpu_query(self.transport)
                if not self.stop.is_set():
                    self.emit("gpu", (time.time(), rows))
            except Exception as exc:
                if not self.stop.is_set():
                    self.emit("gpu_error", str(exc) or "无法读取 nvidia-smi")
            if not self.stop.is_set():
                try:
                    processes = sampler.read(self.rules)
                    if not self.stop.is_set():
                        self.emit("processes", (time.time(), processes))
                except Exception as exc:
                    if not self.stop.is_set():
                        self.emit("proc_error", str(exc))
            self.refresh.wait(self.cfg.interval)

    def run(self, secret):
        import paramiko

        client = paramiko.SSHClient()
        try:
            self.cfg.validate()
            self.transport = connect(client, self.cfg, secret, self.hosts, self.confirm)
            del secret
            if self.stop.is_set():
                return
            self.emit("connected", None)
            background(self.sample)
            self.retryable = True
            probe = time.monotonic() + 12
            missed = 0
            while not self.stop.wait(0.25):
                if time.monotonic() >= probe:
                    begin = time.monotonic()
                    try:
                        with self.transport.open_session(timeout=6):
                            pass
                    except paramiko.ChannelException:
                        # A rejection also confirms a live SSH transport.
                        pass
                    except (paramiko.SSHException, OSError, EOFError) as e:
                        missed += 1
                        if missed >= 2:
                            raise ConnectionError("连续两次 SSH 探测无响应。") from e
                        # The first missed heartbeat is a warning, not a disconnect.
                        self.emit("latency", None)
                        probe = time.monotonic() + 3
                        continue
                    self.emit("latency", 1000 * (time.monotonic() - begin))
                    missed = 0
                    probe = time.monotonic() + 12
                if not self.transport.is_active():
                    raise ConnectionError("SSH 连接已断开。")
        except Exception as exc:
            if not self.stop.is_set():
                self.auth_failed = isinstance(exc, LoginRejected)
                self.retryable = not isinstance(
                    exc,
                    (
                        ValueError,
                        paramiko.AuthenticationException,
                        paramiko.BadHostKeyException,
                    ),
                )
                self.emit("error", str(exc) or type(exc).__name__)
        finally:
            self.cancel()
            with self.lock:
                jobs = list(self.tasks)
            for job in jobs:
                # Only an explicit Stop owns remote teardown. Disconnect detaches tmux.
                job.stop.set()
            until = time.monotonic() + 6.0
            for job in jobs:
                job.done.wait(max(0, until - time.monotonic()))
            close_ssh(client)
            self.emit("offline", None)


def inspect_jobs(transport, paths, owner):
    command = (
        MANAGER
        + f"\nprint('RA_RESULT '+json.dumps(inspect_all({list(paths)!r},{owner!r})))"
    )
    return run_json(transport, command)


def stop_instance(transport, path, owner, info):
    command = (
        MANAGER
        + f"\nprint('RA_RESULT '+json.dumps(stop_owned({path!r},{owner!r},{info!r})))"
    )
    return run_json(transport, command) is True


class Task:
    def __init__(self, transport, cfg, emit, owner="", recovery=None):
        self.owner = owner
        self.recovery = recovery
        self.managed = None
        self.terminate = False
        self.direct = False
        self.pid = None
        self.birth = None
        self.reused = None
        self.related_stop = threading.Event()
        self.no_restart = False
        self.external = None
        # Conda often prints a hint after the real error. Keep a small tail
        # for the details dialog without retaining the whole process log.
        self._diagnostics = deque(maxlen=8)
        self.transport, self.cfg, self.emit = transport, cfg, emit
        self.stop, self.done = threading.Event(), threading.Event()
        self.started = False
        self.rebind = None
        self.pending = b""

    @property
    def detail(self):
        return "\n".join(self._diagnostics)

    def output(self, ch, final=False):
        self.pending += read_available(ch)
        lines = self.pending.split(b"\n")
        self.pending = lines.pop()
        if final or len(self.pending) > 4096:
            lines.append(self.pending)
            self.pending = b""
        for line in lines:
            line = line.decode("utf8", "replace").strip()
            if line.startswith("RA_STARTED ") and not self.started:
                port = int(line.split()[1])
                if not 0 < port <= 65535 or (
                    self.cfg.remote and self.cfg.remote != port
                ):
                    raise ValueError("远端返回了无效端口。")
                self.cfg = replace(self.cfg, remote=port)
                self.started = True
            elif line.startswith("RA_MANAGED "):
                self.managed = json.loads(line[11:])
                self.pid = self.managed["pid"]
                self.birth = self.managed["birth"]
            elif line.startswith("RA_EXTERNAL "):
                self.external = int(line.split()[1])
            elif line == "RA_DIRECT":
                self.direct = True
                self.emit("log", "使用 SSH 直连，服务随会话结束。")
            elif line.startswith("RA_CHILD "):
                parts = line.split()
                self.pid = int(parts[1])
                self.birth = parts[2] if len(parts) > 2 else None
            elif line:
                self._diagnostics.append(line[:350])
                self.emit("log", line[:800])

    def launch(self):
        if self.stop.is_set():
            return None
        channel = self.transport.open_session(timeout=10)
        try:
            channel.set_combine_stderr(True)
            channel.settimeout(5)
            if self.stop.is_set():
                close_ssh(channel)
                return None
            channel.exec_command(start_command(self.cfg, self.owner))
            return channel
        except Exception:
            close_ssh(channel)
            raise

    def attach(self, info):
        # Only inspect_jobs results can be attached. Cached PIDs are hints.
        self.recovery = None
        self.managed = info
        self.pid = info["pid"]
        self.birth = info["birth"]
        self.started = True
        self.cfg = replace(self.cfg, remote=info["port"], runtime="tmux")

    def choose_external(self, requested_remote):
        if self.cfg.related_popup:
            event = threading.Event()
            event.choice = None
            self.emit("external", event)
            while not event.wait(0.2):
                if self.stop.is_set():
                    return None
            return event.choice

        # Ordinary startup only inspects service endpoints. Opening the explicit
        # manager is the only action that scans training writers' descriptors.
        from boards.related import request

        info = request(
            self.transport, self.cfg.logdir, "services",
            owner=self.owner, cancel=self.stop,
        )
        rows = [r for r in info["rows"] if r["kind"] == "board"]
        partial = info["partial"]
        if not partial and len(rows) == 1:
            port = rows[0].get("port")
            if port and (not requested_remote or port == requested_remote):
                return rows[0]
        if not self.stop.is_set():
            self.emit("candidates", (rows, partial))
        return None

    def forward_related(self, row):
        from boards.related import verify

        verify(self.transport, self.cfg.logdir, row, self.stop)
        self.cfg = replace(self.cfg, remote=row["port"], mode="forward")
        self.reused = row
        self.pid, self.birth = row["pid"], str(row["start"])
        self.managed = self.recovery = None
        self.started = True

    def run(self):
        cfg = self.cfg
        requested_remote = cfg.remote
        tunnel = process = None
        serving = False
        try:
            cfg.validate()
            if self.reused:
                self.forward_related(self.reused)
                cfg = self.cfg
            if cfg.mode == "forward" and not cfg.remote:
                options = run_json(self.transport, DISCOVER)
                if len(options) > 1:
                    event = threading.Event()
                    self.emit("choose", (options, event))
                    while not event.wait(0.15):
                        if self.stop.is_set():
                            return
                    if not event.choice:
                        return
                    target = event.choice
                else:
                    target = options[0] if options else cfg.last_remote or 6006
                cfg = replace(cfg, remote=target)
            tunnel = bind(Tunnel, self.transport, cfg)
            self.cfg = cfg = replace(cfg, local=tunnel.server_address[1])
            if self.recovery and cfg.mode == "launch" and cfg.runtime == "tmux":
                info = inspect_jobs(self.transport, [cfg.logdir], self.owner).get(
                    cfg.logdir
                )
                self.recovery = None
                if info:
                    self.attach(info)
                else:
                    self.emit("log", "原 tmux 会话已结束，正在重新启动。")
            if cfg.mode == "launch" and not self.started:
                process = self.launch()
            last_restart = None
            check_owner_at = time.monotonic() + 30
            deadline = time.monotonic() + (90 if process else 16)
            heartbeat = probe = 0
            ready = False
            misses = 0
            while not self.stop.is_set():
                if not self.transport.is_active():
                    raise ConnectionError("SSH 已断开。")
                # An explicit single-PID stop must not trigger tmux auto-restart.
                if self.related_stop.is_set():
                    self.stop.wait(0.1)
                    continue
                now = time.monotonic()
                if process:
                    self.output(process)
                    if process.exit_status_ready():
                        if self.related_stop.is_set():
                            continue
                        self.output(process, True)
                        code = process.recv_exit_status()
                        if self.direct and self.no_restart:
                            break
                        if self.external is not None and not code:
                            choice = self.choose_external(requested_remote)
                            if self.stop.is_set() or not choice:
                                return
                            self.external = None
                            if choice == "retry":
                                process.close()
                                process = self.launch()
                                deadline = time.monotonic() + 90
                                continue
                            self.forward_related(choice)
                            cfg = self.cfg
                            deadline = time.monotonic() + 16
                            probe = 0
                        elif code or not self.started or not self.managed:
                            raise RuntimeError(
                                self.detail
                                or f"远端进程退出（{code}），请查看会话日志。"
                            )
                        process.close()
                        process = None
                    elif self.direct and now >= heartbeat:
                        process.sendall(b".")
                        heartbeat = now + 10
                if self.stop.is_set():
                    break
                if self.started or process is None:
                    cfg = self.cfg
                    tunnel.remote = cfg.remote
                    if not serving:
                        background(tunnel.serve_forever, 0.1)
                        serving = True
                if not ready and now > deadline:
                    raise TimeoutError(
                        "TensorBoard 未就绪，请检查端口、转发权限和远端日志。"
                    )
                if tunnel.denied.is_set():
                    raise RuntimeError("服务器拒绝 SSH 端口转发。")
                if ready and self.rebind is not None:
                    candidate, self.rebind = self.rebind, None
                    try:
                        if self.reused:
                            # A local port edit must not restore the configured
                            # launch port or change ownership of the tunnel.
                            candidate = replace(candidate, remote=cfg.remote, mode="forward")
                        tunnel = switch(self, tunnel, candidate, Tunnel)
                        requested_remote = candidate.remote
                        cfg = self.cfg
                        self.emit("ready", cfg.url)
                    except Exception as exc:
                        self.emit("rebind_failed", str(exc))
                if now >= probe and (self.started or not process):
                    if self.reused and ready and now >= check_owner_at:
                        # A new process can reuse a port between HTTP probes.
                        # Renew a borrowed tunnel only for the approved instance.
                        from boards.related import verify

                        verify(self.transport, cfg.logdir, self.reused, self.stop)
                        check_owner_at = time.monotonic() + 30
                    healthy = tunnel.ready()
                    if (
                        ready
                        and self.managed
                        and (not healthy or now >= check_owner_at)
                    ):
                        check_owner_at = now + 30
                        # A different TensorBoard can reuse the same port. Verify both
                        # the canonical directory and the pane, even after HTTP success.
                        try:
                            info = inspect_jobs(
                                self.transport, [cfg.logdir], self.owner
                            ).get(cfg.logdir)
                        except Exception:
                            # A failed SSH probe is not proof that a process died.
                            info = self.managed
                        if self.stop.is_set() or self.related_stop.is_set():
                            continue
                        if info is None or any(
                            info.get(k) != self.managed.get(k)
                            for k in ("pid", "birth", "pane", "port", "name")
                        ):
                            if self.no_restart:
                                break
                            self.managed = self.pid = self.birth = self.recovery = None
                            self._diagnostics.clear()
                            self.started = ready = False
                            self.pending = b""
                            misses = probe = 0
                            tunnel.remote = 0
                            self.cfg = replace(
                                cfg, remote=requested_remote, last_remote=cfg.remote
                            )
                            if info:
                                self.attach(info)
                            else:
                                if last_restart is not None and now - last_restart < 60:
                                    raise RuntimeError(
                                        "tmux 服务反复退出，已暂停自动重启，请检查会话日志。"
                                    )
                                last_restart = now
                                self.emit(
                                    "restarting", "tmux 会话已结束，正在重新启动。"
                                )
                                process = self.launch()
                            deadline = time.monotonic() + (90 if process else 16)
                            continue
                    if healthy:
                        misses = 0
                        if not ready:
                            ready = True
                            self.emit("ready", cfg.url)
                    elif ready:
                        misses += 1
                        if misses >= 3:
                            raise RuntimeError(
                                "连续三次无法访问 TensorBoard，已停止转发。"
                            )
                    probe = now + (10 if ready else 0.85)
                self.stop.wait(0.2)
        except Exception as exc:
            if not self.stop.is_set():
                self.emit("error", str(exc) or type(exc).__name__)
        finally:
            self.stop.set()
            if tunnel:
                if serving:
                    tunnel.shutdown()
                tunnel.server_close()
            try:
                if process and not process.closed:
                    process.shutdown_write()
                    until = time.monotonic() + 4
                    while not process.exit_status_ready() and time.monotonic() < until:
                        self.output(process)
                        if self.managed and self.terminate:
                            break
                        time.sleep(0.1)
                    self.output(process, True)
                    if not self.managed and not process.exit_status_ready():
                        self.emit(
                            "error" if self.terminate else "log",
                            "远端退出尚未确认，请稍后检查服务状态。",
                        )
                    process.close()
            except Exception:
                self.emit(
                    "error" if self.terminate and not self.managed else "log",
                    "连接已断开，无法确认远端退出状态。",
                )
            if self.terminate and self.managed:
                try:
                    if not stop_instance(
                        self.transport, self.cfg.logdir, self.owner, self.managed
                    ):
                        raise RuntimeError("会话身份已变化，未停止其他进程。")
                except Exception as exc:
                    self.emit("error", "未能确认远端停止。" + str(exc)[:150])
