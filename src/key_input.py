"""Convert an SSH private key into a Paramiko signer without a temporary file."""

from dataclasses import dataclass
from io import StringIO
from pathlib import Path

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    import paramiko

MAX_INPUT = 128 * 1024
BAD_FORMAT = "请粘贴一份完整的 SSH 私钥，包含 BEGIN 和 END 行。"
BAD_KEY = "无法读取私钥，请检查内容是否完整、口令是否正确。未加密的私钥请留空口令。"


def normalize(text):
    if len(text) > MAX_INPUT:
        raise ValueError("私钥内容过长，请检查是否误选了其他文件。")
    lines = [
        line.strip() for line in text.lstrip("\ufeff").splitlines() if line.strip()
    ]
    starts = [
        i
        for i, s in enumerate(lines)
        if s.startswith("-----BEGIN ") and s.endswith("PRIVATE KEY-----")
    ]
    ends = [
        i
        for i, s in enumerate(lines)
        if s.startswith("-----END ") and s.endswith("PRIVATE KEY-----")
    ]
    if len(starts) != 1 or len(ends) != 1 or starts[0] + 1 >= ends[0]:
        raise ValueError(BAD_FORMAT)
    lines = lines[starts[0] : ends[0] + 1]
    if lines[-1] != lines[0].replace("BEGIN", "END", 1):
        raise ValueError(BAD_FORMAT)
    # Traditional encrypted PEM has one blank line separating metadata and payload.
    if lines[1].startswith("Proc-Type:"):
        if len(lines) < 5 or not lines[2].startswith("DEK-Info:"):
            raise ValueError(BAD_FORMAT)
        lines.insert(3, "")
    return ("\n".join(lines) + "\n").encode("utf-8")


def signer(text, passphrase):
    import paramiko
    from cryptography.hazmat.primitives import serialization as fmt
    from cryptography.hazmat.primitives.asymmetric import ec, ed25519, rsa

    data = normalize(text)
    password = passphrase.encode("utf-8") if passphrase else None
    try:
        load = (
            fmt.load_ssh_private_key
            if data.startswith(b"-----BEGIN OPENSSH ")
            else fmt.load_pem_private_key
        )
        key = load(data, password=password)
        if isinstance(key, rsa.RSAPrivateKey):
            return paramiko.RSAKey(key=key)
        if isinstance(key, ec.EllipticCurvePrivateKey):
            return paramiko.ECDSAKey(vals=(key, key.public_key()))
        if isinstance(key, ed25519.Ed25519PrivateKey):
            # Ed25519Key expects an OpenSSH stream rather than a cryptography key.
            raw = key.private_bytes(
                fmt.Encoding.PEM, fmt.PrivateFormat.OpenSSH, fmt.NoEncryption()
            )
            with StringIO(raw.decode("ascii")) as stream:
                return paramiko.Ed25519Key.from_private_key(stream)
    except Exception:
        raise ValueError(BAD_KEY) from None
    raise ValueError("支持 RSA、Ed25519 和 ECDSA 私钥。")


def from_file(filename, passphrase):
    path = Path(filename).expanduser()
    try:
        with path.open("rb") as stream:
            text = stream.read(MAX_INPUT + 1).decode("utf-8-sig")
    except (OSError, UnicodeError):
        raise ValueError("无法打开私钥，请检查本地文件路径、编码和权限。") from None
    key = signer(text, passphrase)
    cert = Path(str(path) + "-cert.pub")
    if cert.is_file():
        try:
            key.load_certificate(str(cert))
        except Exception:
            raise ValueError("无法读取与该私钥配套的 SSH 证书。") from None
    return key


@dataclass(repr=False)
class PastedKey:
    key: "paramiko.PKey"
    text: str
    phrase: str

    def can_sign(self):
        return self.key.can_sign()


def pasted_signer(text, phrase):
    # Ignore any surrounding clipboard text, e.g. a YAML field name.
    pem = normalize(text).decode("utf8")
    return PastedKey(signer(pem, phrase), pem, phrase)
