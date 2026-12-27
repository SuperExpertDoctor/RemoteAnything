"""Exercise the same C entry points as Swift against a disposable SSH server.

Linux: install libssh2-1-dev, g++ and paramiko. Set RA_BRIDGE to an existing
shared object to test a different compiler or the pinned source libraries.
"""
import ctypes as c
import io
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import threading
import time

import paramiko

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / "harmony/tests"))
from loopback import Handler  # noqa: E402


def main(root):
    library = os.environ.get("RA_BRIDGE")
    if not library:
        library = str(root / "bridge.so")
        subprocess.run([
            "g++", "-std=c++17", "-fPIC", "-Wall", "-Wextra", "-Werror",
            "-shared", "-pthread", str(HERE / "RemoteBridge.cpp"), "-lssh2", "-o", library
        ], check=True)
    bridge = c.CDLL(library)
    bridge.ra_call.argtypes = [c.c_char_p, c.POINTER(c.c_char_p), c.c_int]
    bridge.ra_call.restype = c.c_void_p
    bridge.ra_free.argtypes = [c.c_void_p]
    bridge.ra_free.restype = None

    def call(op, *args, fail=False):
        data = (c.c_char_p * len(args))(*(str(arg).encode() for arg in args))
        pointer = bridge.ra_call(op.encode(), data, len(args))
        assert pointer
        try:
            value = c.string_at(pointer).decode()
            assert value.startswith("-" if fail else "+"), (op, value[:140])
            return value[1:]
        finally:
            bridge.ra_free(pointer)

    p = c.POINTER(c.c_double)
    bridge.ra_rates.argtypes = [p, p, p]
    bridge.ra_rates.restype = None
    bridge.ra_idle.argtypes = [c.c_double] * 4
    bridge.ra_curve.argtypes = [p, c.c_int, c.c_int, c.c_double, p]
    readings = (c.c_double * 5)(1, 10, 1, 350, 100)
    after = (c.c_double * 5)(3, 110, 61, 550, 400)
    rates = (c.c_double * 3)()
    bridge.ra_rates(None, readings, rates)
    assert list(rates) == [-1] * 3
    bridge.ra_rates(readings, after, rates)
    assert list(rates) == [40, 100, 150]
    assert bridge.ra_idle(5, 1024, 5, 1024) and not bridge.ra_idle(5, 1025, 5, 1024)
    points = (c.c_double * 1000)(*range(1000))
    output = (c.c_double * 128)()
    for _ in range(250):
        count = bridge.ra_curve(points, 1000, 64, 0.0, output)
        assert 4 <= count <= 128 and output[count - 1] == 999
    assert not bridge.ra_curve(points, 999, 64, 0.0, output)
    assert not bridge.ra_curve(points, 1000, 8193, 0.0, output)

    class Files(paramiko.SFTPServerInterface):
        def list_folder(self, path):
            assert path == "/"
            return [paramiko.SFTPAttributes.from_stat(root.stat(), 'test "文件"'),
                    paramiko.SFTPAttributes.from_stat((root / "source").stat(), "source")]

        def open(self, path, flags, attr):
            if path != "remote":
                return paramiko.SFTP_PERMISSION_DENIED
            try:
                fd = os.open(root / "remote", flags, 0o600)
            except OSError as e:
                return paramiko.SFTPServer.convert_errno(e.errno)
            handle = paramiko.SFTPHandle(flags)
            if flags & os.O_WRONLY:
                handle.writefile = os.fdopen(fd, "wb")
            else:
                handle.readfile = os.fdopen(fd, "rb")
            return handle

    identity = paramiko.RSAKey.generate(2048)
    pem = io.StringIO()
    identity.write_private_key(pem, password=Handler.secret)

    class TestServer(Handler):
        def get_allowed_auths(self, username):
            return "password,publickey"

        def check_auth_publickey(self, user, supplied):
            if user == "loopback" and supplied.asbytes() == identity.asbytes():
                return paramiko.AUTH_SUCCESSFUL
            return paramiko.AUTH_FAILED

        def check_channel_shell_request(self, channel):
            def echo():
                data = "你好".encode()
                channel.sendall(channel.recv(5) + data[:2])
                time.sleep(.08)
                channel.sendall(data[2:])
            threading.Thread(target=echo, daemon=True).start()
            return True

    key = paramiko.ECDSAKey.generate()

    def serve(connection):
        server = TestServer()
        with paramiko.Transport(connection) as ssh:
            ssh.add_server_key(key)
            ssh.set_subsystem_handler("sftp", paramiko.SFTPServer, Files)
            try:
                ssh.start_server(server=server)
            except (EOFError, paramiko.SSHException):
                return
            channels = []
            while ssh.active:
                ch = ssh.accept(timeout=0.1)
                if ch:
                    channels.append(ch)
                    if ch.chanid in server.forward:
                        assert ch.recv(4096).startswith(b"GET / ")
                        ch.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\n\r\nok")
                        ch.close()

    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen(5)
        host, port = listener.getsockname()

        def accept():
            for _ in range(5):
                conn, _ = listener.accept()
                threading.Thread(target=serve, args=(conn,), daemon=True).start()

        threading.Thread(target=accept, daemon=True).start()
        fingerprint = call("fingerprint", host, port)
        assert fingerprint == key.fingerprint
        login = ("loopback", Handler.secret, "")
        call("connect", "bad", host, port, "bad-key", *login, fail=True)
        assert not TestServer.auth_count
        call("connect", "one", host, port, fingerprint, *login)
        call("connect", "two", host, port, fingerprint, *login)
        call("connect", "key", host, port, fingerprint, *login[:2], pem.getvalue())
        assert call("exec", "key", "echo-test", "ping") == "pong"
        call("disconnect", "key")
        call("disconnect", "one")
        call("exec", "one", "echo-test", "ping", fail=True)
        assert call("exec", "two", "echo-test", "ping") == "pong"
        data = call("terminal", "two", "hello")
        for _ in range(50):
            if data == "hello你好":
                break
            time.sleep(.02)
            data += call("terminal", "two", "")
        assert data == "hello你好"
        (root / "source").write_bytes(os.urandom(100000))
        listing = json.loads(call("list", "two", "."))
        assert listing["path"] == "/" and not listing["truncated"]
        assert listing["items"][0]["name"] == 'test "文件"' and listing["items"][0]["directory"]
        assert listing["items"][1]["size"] == 100000
        call("upload", "two", "remote", root / "source")
        call("upload", "two", "remote", root / "source", fail=True)
        call("download", "two", "remote", root / "source", fail=True)
        call("download", "two", "missing", root / "copy", fail=True)
        assert not (root / "copy").exists()
        call("download", "two", "remote", root / "copy")
        assert (root / "copy").read_bytes() == (root / "source").read_bytes()
        call("startBoard", "two", "service-test", 6006, port, fail=True)
        bound = int(call("startBoard", "two", "service-test", 6006, 0))
        assert call("boardStatus", "two") == "yes"
        with socket.create_connection((host, bound), 5) as request:
            request.sendall(b"GET / HTTP/1.0\r\n\r\n")
            response = b""
            while not response.endswith(b"ok"):
                part = request.recv(512)
                assert part
                response += part
        call("stopBoard", "two")
        assert call("boardStatus", "two") == "no"
        call("startBoard", "two", "board-v2", 0, 0, "v2")
        for _ in range(80):
            if call("boardState", "two") != "starting":
                break
            time.sleep(.04)
        assert call("boardState", "two") == "ready 6006"
        call("stopBoard", "two", "finish")
        assert call("boardState", "two") == "no"
        call("disconnect", "two")
        call("disconnect", "two")
        assert TestServer.auth_count == 2
    print("Shared curves, SSH trust, independent sessions, PTY, SFTP and forwarding passed")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        main(Path(tmp))
