"""Run on Linux after prepare.py with g++, Node headers, libssh2 and Paramiko."""
import os
from pathlib import Path
import secrets
import socket
import subprocess
import tempfile
import threading

import paramiko


ROOT = Path(__file__).resolve().parents[1]
CPP = ROOT / "entry/src/main/cpp"


class Handler(paramiko.ServerInterface):
    auth_count = 0
    secret = secrets.token_hex()

    def __init__(self):
        self.forward = set()

    def check_auth_password(self, user, password):
        type(self).auth_count += 1
        if (user, password) == ("loopback", self.secret):
            return paramiko.AUTH_SUCCESSFUL
        return paramiko.AUTH_FAILED

    def check_channel_request(self, kind, chanid):
        return paramiko.OPEN_SUCCEEDED

    def check_channel_pty_request(self, *args):
        return True

    def check_channel_shell_request(self, channel):
        def echo():
            channel.sendall(channel.recv(5))
        threading.Thread(target=echo, daemon=True).start()
        return True

    def check_channel_exec_request(self, channel, command):
        def respond():
            if command == b"board-v2":
                channel.sendall(b"RA_TB REA")
                channel.sendall(b"DY 6006\n")
                assert channel.recv(5) == b"STOP\n"
                channel.sendall(b"RA_TB STOPPED\n")
            elif command == b"service-test":
                channel.recv(1)
            else:
                assert command == b"echo-test" and channel.recv(4) == b"ping"
                channel.sendall(b"pong")
            channel.send_exit_status(0)
            channel.close()

        threading.Thread(target=respond, daemon=True).start()
        return True

    def check_channel_direct_tcpip_request(self, chanid, origin, destination):
        if destination != ("127.0.0.1", 6006):
            return paramiko.OPEN_FAILED_ADMINISTRATIVELY_PROHIBITED
        self.forward.add(chanid)
        return paramiko.OPEN_SUCCEEDED


def main(root):
    class Files(paramiko.SFTPServerInterface):
        def open(self, path, flags, attr):
            if path != "remote":
                return paramiko.SFTP_PERMISSION_DENIED
            try:
                fd = os.open(root / "remote", flags, 0o600)
            except OSError as error:
                return paramiko.SFTPServer.convert_errno(error.errno)
            handle = paramiko.SFTPHandle(flags)
            if flags & os.O_WRONLY:
                handle.writefile = os.fdopen(fd, "wb")
            else:
                handle.readfile = os.fdopen(fd, "rb")
            return handle

    module = root / "metrics.node"
    subprocess.run([
        "g++", "-std=c++17", "-fPIC", "-shared", "-DLOCAL_NODE_TEST", "-I/usr/include/node",
        "-I" + str(ROOT.parent / "shared"), "-I" + str(CPP / "vendor/include"),
        str(CPP / "bridge.cpp"), "-l:libssh2.so.1", "-o", str(module)
    ], check=True)
    key = paramiko.ECDSAKey.generate()
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen(3)

        def serve(connection):
            server = Handler()
            ssh = paramiko.Transport(connection)
            ssh.add_server_key(key)
            ssh.set_subsystem_handler("sftp", paramiko.SFTPServer, Files)
            try:
                ssh.start_server(server=server)
            except (EOFError, paramiko.SSHException):
                return
            channels = []
            while ssh.active:
                channel = ssh.accept(timeout=0.15)
                if channel:
                    channels.append(channel)
                    if channel.chanid in server.forward:
                        assert channel.recv(4096).startswith(b"GET / ")
                        channel.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\n\r\nok")
                        channel.close()

        def accept():
            for _ in range(4):
                connection, _ = listener.accept()
                threading.Thread(target=serve, args=(connection,), daemon=True).start()

        threading.Thread(target=accept, daemon=True).start()
        subprocess.run([
            "node", str(ROOT / "tests/check.cjs"), str(module),
            str(listener.getsockname()[1]), key.fingerprint, str(root)
        ], check=True, env=dict(os.environ, TEST_SECRET=Handler.secret), timeout=35)
        assert Handler.auth_count == 2
        print("SSH trust, exec, PTY, SFTP and direct-tcpip passed")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as directory:
        main(Path(directory))
