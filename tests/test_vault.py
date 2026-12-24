import os
import sys
import unittest
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from cryptography.hazmat.primitives import serialization as fmt
from cryptography.hazmat.primitives.asymmetric import ed25519
from PySide6.QtWidgets import QApplication, QMessageBox

from app import Node, Window, application
from fleet import Server, load_profiles
from key_input import pasted_signer
from records import remove_profile
from session import credentials
from vault import Stored, Vault, VaultError


class CredentialTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.server = Server("demo", "192.0.2.55", "tester")
        self.vault = Vault(self.root)

    @unittest.skipUnless(
        sys.platform == "win32" or os.getenv("RA_TEST_KEYRING") == "1",
        "requires DPAPI or isolated Secret Service",
    )
    def test_system_storage(self):
        s = self.server
        self.addCleanup(self.vault.remove, s)
        value = "  口令-test-🙂 " * 500
        self.vault.save(s, value)
        self.assertEqual(Vault(self.root).read(s).value, value)
        for path in self.root.iterdir():
            self.assertNotIn(b"test-", path.read_bytes())
        self.vault.save(s, "replacement")
        self.assertEqual(
            self.vault.read(replace(s, name="renamed")).value, "replacement"
        )
        for change in (
            {"host": "192.0.2.56"},
            {"user": "other"},
            {"ssh": 2200},
            {"auth": "key", "key": "other_file"},
        ):
            self.assertIsNone(self.vault.read(replace(s, **change)))
        previous = replace(s)
        self.vault.remove(s)
        self.assertIsNone(self.vault.read(previous))

    def test_inline_and_file_auth(self):
        phrase = "synthetic-passphrase"
        text = (
            ed25519.Ed25519PrivateKey.generate()
            .private_bytes(
                fmt.Encoding.PEM,
                fmt.PrivateFormat.PKCS8,
                fmt.BestAvailableEncryption(phrase.encode()),
            )
            .decode()
        )
        path = self.root / "test_key"
        path.write_text(text)
        inline = pasted_signer(text, phrase)
        for mode, secret in [("inline", inline), ("key", phrase)]:
            server = replace(
                self.server, auth=mode, key=str(path) if mode == "key" else ""
            )
            with patch.object(self.vault, "access") as backend:
                self.vault.save(server, secret)
                backend.return_value = backend.call_args.args[-1]
                restored = self.vault.read(server)
            self.assertNotIn(phrase, repr(restored))
            key = credentials(server.config(), restored.value)["pkey"]
            self.assertEqual(key.asbytes(), inline.key.asbytes())

    def test_unavailable_backend_never_falls_back_to_plaintext(self):
        with patch.object(self.vault, "access", side_effect=OSError("private")):
            with self.assertRaises(VaultError) as err:
                self.vault.save(self.server, "private")
            self.assertNotIn("private", str(err.exception))
            self.assertFalse(self.server.credential_id)
            self.assertFalse(list(self.root.iterdir()))


class RememberTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or application()

    def setUp(self):
        self.temp = TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.w = Window(self.root, self.root)
        self.n = Node(Server("demo", "192.0.2.10", "test"))
        self.w.nodes.append(self.n)
        self.w.ask = Mock(return_value=True)
        self.w.save()
        self.backend = {}

        def backend(server, slot, op, data=None):
            if op == "save":
                self.backend[slot] = data
            if op == "remove":
                self.backend.pop(slot, None)
            return self.backend.get(slot)

        self.w.vault.access = backend

    def tearDown(self):
        self.n.conn = None
        self.w.exit_app()
        self.w.deleteLater()
        self.app.processEvents()
        self.temp.cleanup()

    def login(self, secret, success=True):
        with patch("app.background"):
            self.w.connect_node(self.n, secret=secret)
        if success:
            self.w.node_event(self.n, "connected", None)
        else:
            self.n.conn.auth_failed = True
            self.w.node_event(self.n, "error", "authentication rejected")
        self.w.node_event(self.n, "offline", None)

    def test_autofill_private_key_and_passphrase(self):
        phrase = "test-passphrase"
        key = (
            ed25519.Ed25519PrivateKey.generate()
            .private_bytes(
                fmt.Encoding.PEM,
                fmt.PrivateFormat.PKCS8,
                fmt.BestAvailableEncryption(phrase.encode()),
            )
            .decode()
        )
        w, n = self.w, self.n
        for auth in ("key", "inline"):
            n.server = replace(
                n.server,
                auth=auth,
                key="demo.key" if auth == "key" else "",
                credential_id="",
            )
            self.login(phrase if auth == "key" else pasted_signer(key, phrase))
            w.form.load_server(n)
            self.assertEqual(w.form.phrase.text(), phrase)
            self.assertNotIn(phrase, w.form.phrase.displayText())
            self.assertEqual(w.form.key.text(), n.server.key)
            self.assertEqual(w.form.inline_key.text(), key if auth == "inline" else "")
            self.assertIsInstance(w.form.form_secret(), Stored)
            w.form.host.setText("192.0.2.33")
            self.assertFalse(w.form.phrase.text() or w.form.inline_key.text())

    def test_disabled_vault_neither_reads_nor_overwrites(self):
        w, n = self.w, self.n
        self.assertTrue(w.vault_enabled)
        self.login("saved")
        w.form.load_server(n)
        w.set_vault_enabled(False)
        self.assertFalse(w.form.saved_node())
        self.assertFalse(w.form.password.text())
        with (
            patch.object(w.vault, "read") as read,
            patch.object(w.vault, "save") as save,
        ):
            with patch("app.QInputDialog.getText", return_value=("manual", True)):
                self.assertEqual(w.credentials(n), "manual")
            self.login("replacement")
            read.assert_not_called()
            save.assert_not_called()
        w.set_vault_enabled(True)
        self.assertEqual(w.credentials(n).value, "saved")

    def test_only_after_success_then_reload_and_forget(self):
        w, n = self.w, self.n
        self.login("wrong", False)
        self.assertFalse(self.backend)
        self.login("new-value")
        n.server = load_profiles(w.file)[0]
        self.assertTrue(n.server.credential_id)
        self.assertNotIn("new-value", w.file.read_text(encoding="utf8"))
        w.form.load_server(n)
        self.assertEqual(w.form.password.text(), "new-value")
        self.assertNotIn("new-value", w.form.password.displayText())
        self.assertIn("已记住", w.form.password.placeholderText())
        with patch("app.QInputDialog.getText", side_effect=AssertionError):
            self.assertEqual(w.form.form_secret().value, "new-value")
            with patch("app.background"):
                w.open_nodes([n])
                self.assertEqual(n.secret, "new-value")
            w.node_event(n, "offline", None)
        self.login("wrong-replacement", False)
        self.assertEqual(w.credentials(n).value, "new-value")
        self.login("replacement")
        self.assertEqual(w.credentials(n).value, "replacement")
        w.forget_login(n)
        self.assertFalse(self.backend)
        self.assertFalse(load_profiles(w.file)[0].credential_id)

    def test_rejected_stored_login_prompts_for_replacement(self):
        w, n = self.w, self.n
        self.login("old")
        self.login(w.credentials(n), False)
        with patch("app.QInputDialog.getText", return_value=("changed", True)) as ask:
            self.login(w.credentials(n))
            ask.assert_called_once()
        self.assertEqual(w.credentials(n).value, "changed")
        remove_profile(w, n)
        self.assertFalse(self.backend)
        self.assertFalse(load_profiles(w.file))

    def test_temporary_and_deleted_online_profiles_stay_temporary(self):
        w, n = self.w, self.n
        n.archived = False
        self.login("temporary")
        self.assertFalse(self.backend)
        n.conn = Mock()
        n.conn.stop.is_set.return_value = False
        n.state = "在线"
        n.secret = "accepted"
        w.store_profile(n)
        self.assertTrue(self.backend)
        remove_profile(w, n)
        w.node_event(n, "connected", None)
        self.assertFalse(self.backend)

    def test_profile_changes_and_keyring_error(self):
        w, n = self.w, self.n
        self.login("old")
        self.assertTrue(w.replace_server(n, replace(n.server, name="name")))
        self.assertIsInstance(w.credentials(n), Stored)
        with (
            patch.object(w.vault, "remove", side_effect=VaultError),
            patch.object(QMessageBox, "warning"),
        ):
            remove_profile(w, n)
            self.assertTrue(n.archived)
        self.assertTrue(
            w.replace_server(n, Server("other", "192.0.2.10", "test", 2222))
        )
        self.assertFalse(self.backend)
        self.assertFalse(n.server.credential_id)
