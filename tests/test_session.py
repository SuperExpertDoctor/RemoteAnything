import shlex
import tempfile
import unittest
from dataclasses import asdict, replace
from pathlib import Path
from unittest.mock import Mock

from cryptography.hazmat.primitives import serialization as fmt
from cryptography.hazmat.primitives.asymmetric import ec, ed25519, rsa

from remote import start_command
from session import Config, Tunnel, VerifyHost, credentials, parse_gpu

CFG = Config("host.example", "test")


class Checks(unittest.TestCase):
    def test_port_bounds(self):
        for k in ["ssh", "remote", "local"]:
            for p in [0, -1, 65536] if k == "ssh" else [-1, 65536]:
                with self.assertRaises(ValueError):
                    replace(CFG, **{k: p}).validate()

    def test_gpu_only(self):
        replace(CFG, mode="gpu", remote=0, local=0, env="", logdir="").validate()

    def test_quote(self):
        cfg = replace(
            CFG, logdir="~/a b'$(echo x)", env="my env", conda="/opt/conda/bin/conda"
        )
        words = shlex.split(start_command(cfg))
        self.assertEqual(words[4:8], [cfg.conda, cfg.env, cfg.logdir, "6006"])

    def test_gpu(self):
        gpu = parse_gpu(
            'warning\n0, "A, B", 91, 11, 22, 72, 100\n1, GTX, N/A, 0, 8192, N/A, N/A'
        )
        self.assertEqual(len(gpu), 2)
        self.assertEqual(gpu[0][1], "A, B")
        self.assertEqual(gpu[1][2], "N/A")
        with self.assertRaises(ValueError):
            parse_gpu("No devices were found")

    def test_config_has_no_secrets(self):
        cfg = asdict(CFG)
        for name in ("secret", "password", "passphrase", "pkey"):
            self.assertNotIn(name, cfg)
        kwargs = credentials(replace(CFG, auth="agent"), "")
        self.assertEqual(kwargs, dict(allow_agent=True, look_for_keys=False))

    def test_pins(self):
        key = Mock()
        key.get_name.return_value = "ssh-ed25519"
        key.get_base64.return_value = "example"
        with tempfile.TemporaryDirectory() as d:
            hosts = Path(d) / "hosts"
            with self.assertRaises(ValueError):
                VerifyHost(hosts, lambda *_: False).missing_host_key(None, "host", key)
            self.assertFalse(hosts.exists())
            VerifyHost(hosts, lambda *_: True).missing_host_key(None, "host", key)
            self.assertEqual(hosts.read_text(), "host ssh-ed25519 example\n")

    def test_key_loaders(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "id"
            cfg = replace(CFG, auth="key", key=str(path))
            for key, kind in [
                (ed25519.Ed25519PrivateKey.generate(), "ssh-ed25519"),
                (rsa.generate_private_key(65537, 2048), "ssh-rsa"),
                (ec.generate_private_key(ec.SECP256R1()), "ecdsa-sha2-nistp256"),
            ]:
                for pw in ("", "temporary-test"):
                    protection = (
                        fmt.BestAvailableEncryption(pw.encode())
                        if pw
                        else fmt.NoEncryption()
                    )
                    path.write_bytes(
                        key.private_bytes(
                            fmt.Encoding.PEM, fmt.PrivateFormat.OpenSSH, protection
                        )
                    )
                    loaded = credentials(cfg, pw)
                    self.assertEqual(loaded["pkey"].get_name(), kind)
                    self.assertNotIn("password", loaded)
                    self.assertFalse(loaded["allow_agent"])
            with self.assertRaises(ValueError):
                credentials(cfg, "incorrect")

    def test_local_binding(self):
        with Tunnel(None, replace(CFG, local=0)) as t:
            self.assertEqual(t.server_address[0], "127.0.0.1")
            with self.assertRaises(ValueError):
                Tunnel(None, replace(CFG, local=t.server_address[1]))


if __name__ == "__main__":
    unittest.main()
