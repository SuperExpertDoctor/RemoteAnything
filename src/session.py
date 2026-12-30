"""SSH session, loopback TCP forwarding and independent NVIDIA telemetry."""

import csv
import http.client
import socket
import socketserver
import threading
import time
from dataclasses import dataclass
from pathlib import Path


from key_input import PastedKey, from_file
from remote import GPU_COMMAND

LOOPBACK = "127.0.0.1"


@dataclass(frozen=True)
class Config:
    host: str
    user: str
    ssh: int = 22
    auth: str = "password"
    key: str = ""
    mode: str = "launch"
    env: str = "base"
    logdir: str = "~/runs"
    conda: str = ""
    last_local: int = 0
    last_remote: int = 0
    reserved_local: tuple = ()
    reserved_remote: tuple = ()
    related_popup: bool = False
    remote: int = 6006
    local: int = 16006
    interval: int = 3
    runtime: str = "tmux"

    def validate(self):
        if not self.host or any(c.isspace() or c in "/@[]\0" for c in self.host):
            raise ValueError("请填写主机名或 IP，端口和用户名请分开填。")
        if not self.user or any(c.isspace() for c in self.user):
            raise ValueError("请填写 SSH 用户名。")
        if self.auth not in ("key", "inline", "password", "agent"):
            raise ValueError("请选择登录方式。")
        if "-----BEGIN " in self.key:
            raise ValueError("请在登录方式中选择「粘贴私钥」，连接时再输入私钥内容。")
        if self.auth == "key" and (
            self.key.endswith(".pub") or not Path(self.key).expanduser().is_file()
        ):
            raise ValueError("请选择本地 SSH 私钥文件，不能使用 .pub 公钥。")
        if self.mode not in ("launch", "forward", "gpu"):
            raise ValueError("请选择连接模式。")
        if not 1 <= self.ssh <= 65535:
            raise ValueError("SSH 端口范围是 1 到 65535。")
        if self.mode != "gpu" and any(
            not 0 <= port <= 65535 for port in (self.remote, self.local)
        ):
            raise ValueError("端口范围是 1 到 65535，留空自动选择。")
        if self.mode == "launch":
            if self.runtime not in ("tmux", "direct"):
                raise ValueError("请选择 tmux 后台或 SSH 直连。")
            if not self.env or self.env.startswith("-") or not self.logdir:
                raise ValueError("请填写 Conda 环境名或路径，以及远端日志目录。")
            if any(
                c in v for v in (self.env, self.logdir, self.conda) for c in "\0\n\r"
            ):
                raise ValueError("远端路径中不能有换行或空字符。")
            if self.conda and not self.conda.startswith(("/", "~/")):
                raise ValueError("Conda 路径请以 / 或 ~/ 开头，也可以留空自动查找。")
        if not 1 <= self.interval <= 300:
            raise ValueError("刷新间隔应为 1 到 300 秒。")

    @property
    def url(self):
        return f"http://{LOOPBACK}:{self.local}/"


class LoginRejected(ValueError):
    pass


def credentials(cfg, secret):
    args = dict(allow_agent=cfg.auth == "agent", look_for_keys=False)
    if cfg.auth == "password":
        if not secret:
            raise ValueError("请填写 SSH 密码。")
        args["password"] = secret
    elif cfg.auth == "key":
        try:
            args["pkey"] = from_file(cfg.key, secret)
        except ValueError as exc:
            raise LoginRejected(str(exc)) from None
    elif cfg.auth == "inline":
        import paramiko

        if isinstance(secret, PastedKey):
            secret = secret.key
        if not isinstance(secret, paramiko.PKey) or not secret.can_sign():
            raise ValueError("请在连接窗口输入私钥。")
        args["pkey"] = secret
    return args


class VerifyHost:
    """Paramiko policy object, loaded without importing the full SSH stack."""

    def __init__(self, path, confirm):
        self.path = path
        self.confirm = confirm

    def missing_host_key(self, client, hostname, key):
        if not self.confirm(hostname, key.get_name(), key.fingerprint):
            raise ValueError("未确认服务器指纹，连接已取消。")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a", encoding="utf-8") as out:
            out.write(f"{hostname} {key.get_name()} {key.get_base64()}\n")


def connect(client, cfg, secret, hosts, confirm):
    import paramiko

    system_hosts = Path.home() / ".ssh" / "known_hosts"
    if system_hosts.is_file():
        client.load_system_host_keys(str(system_hosts))
    if hosts.is_file():
        client.load_host_keys(str(hosts))
    client.set_missing_host_key_policy(VerifyHost(hosts, confirm))
    try:
        client.connect(
            cfg.host,
            port=cfg.ssh,
            username=cfg.user,
            timeout=10,
            auth_timeout=20,
            banner_timeout=12,
            channel_timeout=10,
            **credentials(cfg, secret),
        )
    except paramiko.BadHostKeyException:
        raise ValueError(
            "主机密钥已变化，已拒绝连接。请联系管理员核实服务器指纹。"
        ) from None
    except paramiko.AuthenticationException:
        raise LoginRejected("SSH 登录失败，请核对用户名、认证方式及凭据。") from None
    transport = client.get_transport()
    if not transport or not transport.is_authenticated():
        raise ValueError("SSH 身份验证未完成，请检查服务器是否要求额外认证。")
    transport.set_keepalive(15)
    return transport


def background(target, *args):
    thread = threading.Thread(target=target, args=args, daemon=True)
    thread.start()
    return thread


def close_ssh(endpoint):
    """Teardown may race transport shutdown. Preserve the actual request result."""
    from paramiko import SSHException

    try:
        endpoint.close()
    except (EOFError, OSError, SSHException):
        pass


def relay(source, destination):
    import paramiko

    try:
        while data := source.recv(65536):
            destination.sendall(data)
        destination.shutdown(socket.SHUT_WR)
    except (OSError, EOFError, paramiko.SSHException):
        for stream in (source, destination):
            try:
                stream.shutdown(socket.SHUT_RDWR)
            except Exception:
                pass


class Request(socketserver.BaseRequestHandler):
    def handle(self):
        import paramiko

        server = self.server
        with server.lock:
            if server.closing:
                return
            server.active.add(self.request)
        channel = None
        try:
            channel = server.transport.open_channel(
                "direct-tcpip",
                (LOOPBACK, server.remote),
                self.client_address,
                timeout=8,
            )
            with channel:
                with server.lock:
                    if server.closing:
                        return
                    server.active.add(channel)
                uploader = background(relay, self.request, channel)
                relay(channel, self.request)
                self.request.shutdown(socket.SHUT_RDWR)
                uploader.join(0.3)
        except paramiko.ChannelException as exc:
            if exc.code == 1:
                server.denied.set()
        except (paramiko.SSHException, EOFError, OSError):
            pass
        finally:
            with server.lock:
                server.active.discard(self.request)
                server.active.discard(channel)


class Tunnel(socketserver.ThreadingTCPServer):
    daemon_threads = True
    allow_reuse_address = False

    def __init__(self, transport, cfg):
        self.transport = transport
        self.remote = cfg.remote
        self.denied = threading.Event()
        self.lock = threading.Lock()
        self.active = set()
        self.slots = threading.BoundedSemaphore(24)
        self.closing = False
        try:
            super().__init__((LOOPBACK, cfg.local), Request)
        except OSError as e:
            raise ValueError(f"无法监听本地端口 {cfg.local}，请更换端口。{e}") from None

    def process_request(self, request, address):
        if not self.slots.acquire(False):
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, address)
        except Exception:
            self.slots.release()
            raise

    def process_request_thread(self, request, address):
        try:
            super().process_request_thread(request, address)
        finally:
            self.slots.release()

    def server_bind(self):
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        else:
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        super().server_bind()

    def server_close(self):
        import paramiko

        # Keep other TensorBoard tasks on the same SSH connection alive.
        with self.lock:
            self.closing = True
            streams = list(self.active)
        for stream in streams:
            try:
                if isinstance(stream, socket.socket):
                    stream.shutdown(socket.SHUT_RDWR)
                stream.close()
            except (OSError, EOFError, paramiko.SSHException):
                pass
        super().server_close()

    def ready(self):
        client = http.client.HTTPConnection(LOOPBACK, self.server_address[1], timeout=2)
        try:
            client.request("GET", "/", headers={"Connection": "close"})
            response = client.getresponse()
            return (
                response.status == 200
                and b"tensorboard" in response.read(65536).lower()
            )
        except (OSError, http.client.HTTPException):
            return False
        finally:
            client.close()


def read_available(channel):
    data = bytearray()
    while channel.recv_ready() and len(data) < 262144:
        data.extend(channel.recv(16384))
    return bytes(data)


def parse_gpu(output):
    rows = []
    for row in csv.reader(output.splitlines(), skipinitialspace=True):
        if len(row) == 7 and row[0].strip().isdigit():
            rows.append(tuple(item.strip() for item in row))
    if not rows:
        raise ValueError("未检测到 GPU，请检查 nvidia-smi 和驱动。")
    return rows


def gpu_query(transport):
    with transport.open_session(timeout=8) as ch:
        ch.set_combine_stderr(True)
        ch.exec_command(GPU_COMMAND)
        end = time.monotonic() + 10
        buf = bytearray()
        while not ch.exit_status_ready():
            buf.extend(read_available(ch))
            if time.monotonic() >= end or len(buf) > 524288:
                raise TimeoutError("nvidia-smi 响应超时或输出过长。")
            time.sleep(0.05)
        buf.extend(read_available(ch))
        result = buf.decode("utf8", errors="replace").strip()
        if ch.recv_exit_status() != 0:
            raise ValueError("nvidia-smi 运行失败，请检查驱动和 PATH。" + result[-240:])
        return parse_gpu(result)
