import json
import secrets
import shutil
import subprocess
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from cryptography.hazmat.primitives import serialization as fmt
from cryptography.hazmat.primitives.asymmetric import rsa

from fleet import Server, save_profiles
from key_input import signer
from session import Config, credentials
from session_log import DEFAULT_KIB, KIB, MAX_RECORDS, History, load_limit, save_limit


class SessionLogTests(unittest.TestCase):
    def check_size(self, snap):
        self.assertLessEqual(
            sum(len(s.encode("utf8")) + 1 for s in snap.lines), snap.used
        )
        self.assertLessEqual(snap.used, snap.limit)
        self.assertLessEqual(snap.count, MAX_RECORDS)

    def test_utf8_shrink_and_clear(self):
        log = History(512)
        for i in range(900):
            log.append(str(i) + " 训练📈" * 40)
        before = log.snapshot()
        self.assertGreater(before.used, 64 * KIB)
        log.resize(64)
        current = log.snapshot(before.cursor)
        self.assertTrue(current.replace)
        self.check_size(current)
        self.assertEqual(current.lines, before.lines[-current.count :])
        self.assertEqual(current.dropped, 900 - current.count)
        log.clear()
        empty = log.snapshot(current.cursor)
        self.assertEqual((empty.used, empty.count, empty.dropped), (0, 0, 0))

    def test_exact_limit_rollover(self):
        log = History(64)
        log.append("x" * (64 * KIB - 1))
        state = log.snapshot()
        self.assertEqual(state.used, 64 * KIB)
        log.append("new")
        self.assertEqual(log.snapshot().lines, ("new",))
        log.append("汉字" * 65536)
        big = log.snapshot()
        self.check_size(big)
        self.assertTrue(big.lines[0].endswith("…"))

    def test_threaded_bursts(self):
        log = History(64)

        def write(worker):
            for i in range(10000):
                log.append(f"{worker}-{i}")

        with ThreadPoolExecutor(max_workers=5) as pool:
            list(pool.map(write, range(5)))
        snap = log.snapshot()
        self.check_size(snap)
        self.assertEqual(snap.count, MAX_RECORDS)
        self.assertGreater(snap.dropped, 0)
        self.assertLess(snap.dropped, 50000 - MAX_RECORDS)
        self.assertIsNone(log.snapshot(snap.cursor))
        log.append("one\ntwo")
        self.assertEqual(log.snapshot(snap.cursor).lines, ("one two",))

    def test_single_file_hard_limit(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "session.log"
            log = History(128, path)
            lines = []
            for i in range(6000):
                msg = f"{i} 训练机 📈"
                log.append(msg)
                lines.append((msg + "\n").encode())
                if i % 250 == 0:
                    log.flush()
                    self.assertLessEqual(path.stat().st_size, 128 * KIB)
            log.flush()
            self.assertEqual(path.read_bytes(), b"".join(lines))
            self.assertEqual(len(log.snapshot().lines), MAX_RECORDS)
            log.resize(64)
            self.assertLessEqual(path.stat().st_size, 64 * KIB)
            for i in range(300):
                msg = f"新日志{i} " + "多卡" * 50
                lines.append((msg + "\n").encode())
                log.append(msg)
                log.flush()
                self.assertLessEqual(path.stat().st_size, 64 * KIB)
            total = sum(map(len, lines))
            while total > 64 * KIB:
                total -= len(lines.pop(0))
            self.assertEqual(path.read_bytes(), b"".join(lines))
            self.assertEqual(list(Path(d).iterdir()), [path])
            resumed = History(64, path)
            self.assertEqual(resumed.snapshot().lines, log.snapshot().lines)
            resumed.clear()
            self.assertEqual(path.stat().st_size, 0)

    def test_large_file_on_start(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "session.log"
            path.write_bytes(("训练数据\n" * 50000 + "最新记录\n").encode())
            log = History(64, path)
            self.assertLessEqual(path.stat().st_size, 64 * KIB)
            self.assertTrue(path.read_text(encoding="utf8").endswith("最新记录\n"))
            self.assertEqual(len(log.snapshot().lines), MAX_RECORDS)

    def test_larger_disk_cap_retains_a_bounded_utf8_tail(self):
        from session_log import WINDOW_BYTES
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "session.log"
            log = History(5 * KIB, path)
            for i in range(420):
                log.append(str(i) + " 训练" * 2600)
                if not i % 15:
                    log.flush()
                    self.assertLessEqual(len(log._data), WINDOW_BYTES)
                    self.assertLessEqual(path.stat().st_size, 5*KIB*KIB)
            log.flush()
            self.assertGreater(path.stat().st_size, WINDOW_BYTES)
            resumed = History(1024 * KIB, path)
            self.assertLessEqual(len(resumed._data), WINDOW_BYTES)
            self.assertEqual(resumed.snapshot().used, path.stat().st_size)
            self.assertTrue(path.read_text(encoding="utf-8").splitlines()[-1].startswith("419 "))
            resumed.resize(128)
            self.assertLessEqual(path.stat().st_size, 128*KIB)
            self.assertTrue(path.read_text(encoding="utf-8").splitlines()[-1].startswith("419 "))

    def test_limit_setting(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "log_limits.json"
            self.assertEqual(load_limit(path), DEFAULT_KIB)
            save_limit(path, 128)
            self.assertEqual(json.loads(path.read_text()), {"session_kib": 128})
            self.assertEqual(load_limit(path), 128)
            path.write_text('{"session_kib": -20}')
            self.assertEqual(load_limit(path), DEFAULT_KIB)
            with self.assertRaises(ValueError):
                save_limit(path, 9999999)


def legacy_example():
    # Only synthetic test material is passed to OpenSSL. No private files or user input.
    pw = secrets.token_hex(20)
    args = ["openssl", "genrsa", "-des3", "-passout", "stdin", "2048"]
    for flags in (["-traditional"], []):
        result = subprocess.run(
            args[:2] + flags + args[2:],
            capture_output=True,
            input=(pw + "\n").encode(),
            timeout=15,
        )
        if result.returncode == 0 and b"DES-EDE3-CBC" in result.stdout:
            return result.stdout.decode("ascii"), pw
    raise RuntimeError("Test OpenSSL cannot produce traditional RSA PEM")


class PrivateKeyTests(unittest.TestCase):
    def test_file_and_inline(self):
        pem = (
            rsa.generate_private_key(65537, 2048)
            .private_bytes(
                fmt.Encoding.PEM,
                fmt.PrivateFormat.TraditionalOpenSSL,
                fmt.NoEncryption(),
            )
            .decode()
        )
        self.check_both(pem, "")

    @unittest.skipUnless(shutil.which("openssl"), "OpenSSL CLI not installed")
    def test_encrypted_traditional_rsa(self):
        pem, password = legacy_example()
        self.check_both(pem, password)
        with self.assertRaises(ValueError) as err:
            signer(pem, "wrong")
        self.assertNotIn(pem.splitlines()[4], str(err.exception))
        self.assertNotIn("wrong", str(err.exception))

    def check_both(self, pem, pw):
        with tempfile.TemporaryDirectory() as d:
            key = Path(d) / "test.pem"
            key.write_bytes(pem.encode())
            loaded = credentials(Config("test", "alice", auth="key", key=str(key)), pw)
            decorated = "test-key：\r\n\r\n" + "\r\n\r\n".join(pem.splitlines())
            pasted = signer(decorated, pw)
            s = Server("example", "host", "alice", auth="inline")
            s.config().validate()
            args = credentials(s.config(), pasted)
            self.assertEqual(args["pkey"].asbytes(), loaded["pkey"].asbytes())
            self.assertFalse(args["allow_agent"])
            self.assertNotIn("password", args)
            profile = Path(d) / "servers.json"
            save_profiles(profile, [s])
            content = profile.read_text(encoding="utf-8")
            self.assertNotIn("PRIVATE KEY", content)
            if pw:
                self.assertNotIn(pw, content)
            self.assertEqual(json.loads(content)["servers"][0]["key"], "")

    def test_bad_input(self):
        for text in (
            "",
            "ssh-rsa test",
            "-----BEGIN PRIVATE KEY-----\nwrong\n-----END PRIVATE KEY-----",
        ):
            with self.assertRaises(ValueError):
                signer(text, "")
        with self.assertRaises(ValueError):
            credentials(Config("test", "alice", auth="inline"), None)


if __name__ == "__main__":
    unittest.main()
