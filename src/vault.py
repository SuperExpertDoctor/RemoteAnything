"""Per-profile SSH credentials protected by the desktop login account."""

import hashlib
import json
import re
import sys
import uuid
from contextlib import closing
from dataclasses import dataclass

from key_input import PastedKey, pasted_signer


class VaultError(Exception):
    """Do not expose exceptions from a credential backend in logs or dialogs."""


@dataclass(repr=False)
class Stored:
    value: object


def binding(server):
    return (server.host, server.ssh, server.user, server.auth, server.key)


class Vault:
    def __init__(self, folder):
        self.folder = folder

    def read(self, server):
        if not server.credential_id:
            return None
        try:
            raw = self.access(server, server.credential_id, "read")
            if raw is None:
                return None
            value = json.loads(raw)
            if server.auth == "inline":
                return Stored(pasted_signer(value["text"], value["phrase"]))
            if not isinstance(value, str):
                raise VaultError()
            return Stored(value)
        except Exception:
            raise VaultError() from None

    def save(self, server, secret):
        slot = server.credential_id or uuid.uuid4().hex
        try:
            if server.auth == "inline" and isinstance(secret, PastedKey):
                value = {"text": secret.text, "phrase": secret.phrase}
            elif server.auth in ("password", "key") and isinstance(secret, str):
                value = secret
            else:
                raise VaultError()
            self.access(server, slot, "save", json.dumps(value).encode())
            server.credential_id = slot
        except Exception:
            raise VaultError() from None

    def remove(self, server):
        if server.credential_id:
            try:
                self.access(server, server.credential_id, "remove")
                server.credential_id = ""
            except Exception:
                raise VaultError() from None

    def access(self, server, slot, operation, data=None):
        if not re.fullmatch("[0-9a-f]{32}", slot):
            raise VaultError()
        # A renamed server keeps its login, but changing the destination or
        # authentication method must never forward the previous secret.
        info = json.dumps([slot, *binding(server)]).encode()
        tag = hashlib.sha256(info).hexdigest()
        if sys.platform == "win32":
            return self.windows(tag, operation, data)
        if sys.platform.startswith("linux"):
            return self.linux(tag, operation, data)
        raise VaultError()

    def api_key(self, slot, url, operation, value=None):
        """Keep API credentials separate from SSH and bound to the exact endpoint."""
        try:
            if not re.fullmatch("[0-9a-f]{32}", slot):
                raise VaultError()
            tag = hashlib.sha256(json.dumps(["api",slot,url]).encode()).hexdigest()
            if sys.platform == "win32":
                call = self.windows
            elif sys.platform.startswith("linux"):
                call = self.linux
            else:
                raise VaultError()
            raw = call(tag, operation, value.encode() if value else None)
            return raw.decode() if raw else ""
        except Exception:
            raise VaultError() from None

    def windows(self, tag, operation, data):
        import win32crypt

        path = self.folder / (tag + ".dpapi")
        if operation == "remove":
            path.unlink(missing_ok=True)
            return
        entropy = tag.encode()
        no_ui = 1  # CRYPTPROTECT_UI_FORBIDDEN, current user scope
        if operation == "read":
            if not path.exists():
                return None
            return win32crypt.CryptUnprotectData(
                path.read_bytes(), entropy, None, None, no_ui
            )[1]
        ciphertext = win32crypt.CryptProtectData(
            data, "RemoteAnything SSH", entropy, None, None, no_ui
        )
        self.folder.mkdir(parents=True, exist_ok=True)
        temp = path.with_suffix("." + uuid.uuid4().hex + ".tmp")
        try:
            temp.write_bytes(ciphertext)
            temp.replace(path)
        finally:
            temp.unlink(missing_ok=True)

    @staticmethod
    def linux(tag, operation, data):
        import secretstorage

        attributes = {"application": "RemoteAnything", "profile": tag}
        with closing(secretstorage.dbus_init()) as bus:
            collection = secretstorage.get_default_collection(bus)
            if collection.is_locked():
                raise VaultError()
            if operation == "save":
                collection.create_item(
                    "RemoteAnything SSH", attributes, data, replace=True
                )
                return
            for item in collection.search_items(attributes):
                if operation == "read":
                    return item.get_secret()
                item.delete()
