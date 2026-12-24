"""Saved server profiles and long-lived, independent SSH workers."""

import http.client
import json
import threading
import time
from dataclasses import asdict, dataclass, field, replace
from itertools import islice
from pathlib import PurePosixPath
from urllib.parse import urlencode

import paramiko

from curves import number
from monitor import PROCESS_SCRIPT, Sampler, existing_port
from remote import start_command
from session import (
    LOOPBACK,
    Config,
    Tunnel,
    background,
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
        self.rules = tuple(server.watches)
        self.retryable = False
        self.hosts, self.emit, self.confirm = hosts, emit, confirm
        self.stop, self.refresh = threading.Event(), threading.Event()
        self.transport = None
        self.tasks = set()
        self.lock = threading.Lock()

    def start(self, board, emit):
        with self.lock:
            if self.stop.is_set() or not self.transport:
                raise RuntimeError("服务器已断开。")
            job = Task(self.transport, board, emit)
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
                self.emit("gpu", (time.time(), rows))
            except Exception as exc:
                if not self.stop.is_set():
                    self.emit("gpu_error", str(exc) or "无法读取 nvidia-smi")
            if not self.stop.is_set():
                try:
                    processes = sampler.read(self.rules)
                    self.emit("processes", (time.time(), processes))
                except Exception as exc:
                    self.emit("proc_error", str(exc))
            self.refresh.wait(self.cfg.interval)

    def run(self, secret):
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
                        probe = time.monotonic() + 3
                        continue
                    self.emit("latency", 1000 * (time.monotonic() - begin))
                    missed = 0
                    probe = time.monotonic() + 12
                if not self.transport.is_active():
                    raise ConnectionError("SSH 连接已断开。")
        except Exception as exc:
            if not self.stop.is_set():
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
                job.stop.set()
            until = time.monotonic() + 6.0
            for job in jobs:
                job.done.wait(max(0, until - time.monotonic()))
            client.close()
            self.emit("offline", None)


def fetch(port, path):
    client = http.client.HTTPConnection(LOOPBACK, port, timeout=4)
    try:
        client.request("GET", path, headers={"Connection": "close"})
        response = client.getresponse()
        if response.status != 200:
            raise ValueError("HTTP " + str(response.status))
        data = response.read(8 * 1024 * 1024 + 1)
        if len(data) > 8 * 1024 * 1024:
            raise ValueError("返回的数据超过 8 MiB，请在浏览器查看")
        return json.loads(data)
    finally:
        client.close()


class Task:
    def __init__(self, transport, cfg, emit):
        self.transport, self.cfg, self.emit = transport, cfg, emit
        self.stop, self.done, self.update = (
            threading.Event(),
            threading.Event(),
            threading.Event(),
        )
        self.choice = None
        self.started = False
        self.pending = b""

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
            elif line:
                self.emit("log", line[:800])

    def choose(self, pair):
        self.choice = pair
        self.update.set()

    def metrics(self):
        port = self.cfg.local
        while not self.stop.is_set():
            self.update.clear()
            try:
                tags = fetch(port, "/data/plugin/scalars/tags")
                pairs = sorted(
                    islice(((run, tag) for run in tags for tag in tags[run]), 4096)
                )
                if not pairs:
                    self.emit("metrics", ([], None, []))
                else:
                    pair = self.choice
                    if pair not in pairs:
                        pair = next(
                            (p for p in pairs if "loss" in p[1].lower()), pairs[0]
                        )
                    if self.stop.is_set():
                        return
                    raw = fetch(
                        port,
                        "/data/plugin/scalars/scalars?"
                        + urlencode(dict(run=pair[0], tag=pair[1])),
                    )
                    points = [
                        (int(r[1]), number(r[2]))
                        for r in raw
                        if len(r) >= 3 and number(r[2]) is not None
                    ]
                    if len(points) > 4096:
                        points = [
                            points[round(i * (len(points) - 1) / 4095)]
                            for i in range(4096)
                        ]
                    if not self.update.is_set():
                        self.emit("metrics", (pairs, pair, points))
            except Exception as exc:
                self.emit("metrics_error", str(exc)[:180])
            self.update.wait(10)

    def run(self):
        cfg = self.cfg
        tunnel = process = None
        serving = False
        try:
            cfg.validate()
            if cfg.mode == "forward" and not cfg.remote:
                cfg = replace(cfg, remote=existing_port(self.transport))
            tunnel = Tunnel(self.transport, cfg)
            self.cfg = cfg = replace(cfg, local=tunnel.server_address[1])
            if cfg.mode == "launch":
                process = self.transport.open_session(timeout=10)
                process.set_combine_stderr(True)
                process.settimeout(5)
                process.exec_command(start_command(cfg))
            deadline = time.monotonic() + (90 if process else 16)
            heartbeat = probe = 0
            ready = False
            misses = 0
            while not self.stop.is_set():
                if not self.transport.is_active():
                    raise ConnectionError("SSH 已断开。")
                now = time.monotonic()
                if process:
                    self.output(process)
                    if process.exit_status_ready():
                        self.output(process, True)
                        raise RuntimeError(
                            f"远端进程退出（{process.recv_exit_status()}），请查看会话日志。"
                        )
                    if now >= heartbeat:
                        process.sendall(b".")
                        heartbeat = now + 10
                if not serving and (self.started or process is None):
                    cfg = self.cfg
                    tunnel.remote = cfg.remote
                    background(tunnel.serve_forever, 0.1)
                    serving = True
                if not ready and now > deadline:
                    raise TimeoutError(
                        "TensorBoard 未就绪，请检查端口、转发权限和远端日志。"
                    )
                if tunnel.denied.is_set():
                    raise RuntimeError("服务器拒绝 SSH 端口转发。")
                if now >= probe and (self.started or not process):
                    if tunnel.ready():
                        misses = 0
                        if not ready:
                            ready = True
                            self.emit("ready", cfg.url)
                            background(self.metrics)
                    elif ready:
                        misses += 1
                        if misses >= 3:
                            raise RuntimeError(
                                "连续三次无法访问 TensorBoard，已停止转发。"
                            )
                    probe = now + (15 if ready else 0.85)
                self.stop.wait(0.2)
        except Exception as exc:
            if not self.stop.is_set():
                self.emit("error", str(exc) or type(exc).__name__)
        finally:
            self.stop.set()
            self.update.set()
            if tunnel:
                if serving:
                    tunnel.shutdown()
                tunnel.server_close()
            try:
                if process and not process.closed:
                    process.shutdown_write()
                    until = time.monotonic() + 4
                    while not process.exit_status_ready() and time.monotonic() < until:
                        read_available(process)
                        time.sleep(0.1)
                    if not process.exit_status_ready():
                        self.emit("log", "远端退出尚未确认，请稍后检查服务状态。")
                    process.close()
            except Exception:
                self.emit("log", "连接已断开，无法确认远端退出状态。")
