"""Device-bound keys and mailbox pairing cards. No private material in relay requests."""
import base64
import hashlib
import json
import os
import re
import uuid
from dataclasses import dataclass
from pathlib import Path

from cryptography.exceptions import InvalidSignature, InvalidTag
from cryptography.hazmat.primitives.asymmetric import ed25519, x25519
from cryptography.hazmat.primitives.hpke import AEAD, KDF, KEM, Suite

SUITE = Suite(KEM.X25519, KDF.HKDF_SHA256, AEAD.AES_256_GCM)
DOMAIN = b"AgentMail/v1/HPKE-X25519-SHA256-AES256GCM-Ed25519\x00"

# Keep the local character ranges aligned with native/src/device.rs. The Worker
# checks Script=Han at registration. Never case-fold a tenant in the card bytes.
_HAN = (
    r"\u2e80-\u2fdf\u3005\u3007\u3021-\u3029\u3038-\u303b\u3400-\u4dbf"
    r"\u4e00-\u9fff\uf900-\ufaff\U00020000-\U0002fa1f\U00030000-\U0003347f"
)
_TENANT = re.compile(rf"[A-Za-z0-9{_HAN}][A-Za-z0-9{_HAN}._-]{{2,31}}")


def encode(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()


def b64(data):
    return base64.b64encode(data).decode("ascii")


def raw(text):
    if not isinstance(text, str):
        raise TypeError("Expected base64 text")
    return base64.b64decode(text, validate=True)


def identifier(value):
    if not isinstance(value, str) or str(uuid.UUID(value)) != value:
        raise ValueError("Expected canonical UUID")
    return value


@dataclass(frozen=True)
class Card:
    tenant: str
    box: str
    encryption: str
    signing: str

    def __post_init__(self):
        identifier(self.box)
        if not isinstance(self.tenant, str) or not _TENANT.fullmatch(self.tenant):
            raise ValueError("Invalid tenant")
        x25519.X25519PublicKey.from_public_bytes(raw(self.encryption))
        ed25519.Ed25519PublicKey.from_public_bytes(raw(self.signing))

    @property
    def device(self):
        return hashlib.sha256(DOMAIN + raw(self.encryption) + raw(self.signing)).hexdigest()[:32]

    @property
    def fingerprint(self):
        return hashlib.sha256(DOMAIN + encode(vars(self))).hexdigest()


class Device:
    def __init__(self, encryption, signing):
        self.encryption = encryption
        self.signing = signing

    @classmethod
    def generate(cls):
        return cls(x25519.X25519PrivateKey.generate(), ed25519.Ed25519PrivateKey.generate())

    def card(self, tenant, box):
        return Card(tenant, box, b64(self.encryption.public_key().public_bytes_raw()),
                    b64(self.signing.public_key().public_bytes_raw()))

    def save(self, path: Path):
        if os.name != "nt":
            raise RuntimeError("Persistent key storage currently requires Windows DPAPI")
        import win32crypt

        data = self.encryption.private_bytes_raw() + self.signing.private_bytes_raw()
        blob = win32crypt.CryptProtectData(data, "Agent Mail", DOMAIN, None, None, 1)
        with path.open("xb") as f:
            f.write(blob)

    @classmethod
    def load(cls, path: Path):
        if os.name != "nt":
            raise RuntimeError("Persistent key storage currently requires Windows DPAPI")
        import win32crypt

        _, data = win32crypt.CryptUnprotectData(path.read_bytes(), DOMAIN, None, None, 1)
        if len(data) != 64:
            raise ValueError("Invalid device key")
        return cls(x25519.X25519PrivateKey.from_private_bytes(data[:32]),
                   ed25519.Ed25519PrivateKey.from_private_bytes(data[32:]))

    @staticmethod
    def context(source, dest, delivery):
        if source.tenant != dest.tenant or source.device == dest.device:
            raise ValueError("Invalid tenant or device")
        return DOMAIN + encode([source.tenant, source.device, dest.device, identifier(delivery)])

    def seal(self, source, dest, delivery, body):
        if self.card(source.tenant, source.box) != source:
            raise ValueError("Invalid source identity")
        context = self.context(source, dest, delivery)
        peer = x25519.X25519PublicKey.from_public_bytes(raw(dest.encryption))
        ciphertext = SUITE.encrypt(encode(body), peer, info=context)
        return b64(self.signing.sign(context + ciphertext) + ciphertext)

    def open(self, source, dest, delivery, packet):
        if self.card(dest.tenant, dest.box) != dest:
            raise ValueError("Invalid destination identity")
        context = self.context(source, dest, delivery)
        data = raw(packet)
        try:
            key = ed25519.Ed25519PublicKey.from_public_bytes(raw(source.signing))
            key.verify(data[:64], context + data[64:])
            return json.loads(SUITE.decrypt(data[64:], self.encryption, info=context))
        except (InvalidSignature, InvalidTag) as exc:
            raise ValueError("Unverified packet") from exc
