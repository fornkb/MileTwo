"""Field encryption and keyed digests.

- Fields use AES-256-GCM. The context names the table, column and row, so a sealed value
  copied to another row or tenant does not open.
- The first byte of a sealed value is its key version, which makes rotation possible.
- Digests are HMAC-SHA256 with separate keys for tenants, contacts and payloads. A plain
  hash of a ten digit phone number could be reversed by trying them all.
"""

import base64
import hashlib
import hmac
import json
import os
import secrets
from typing import Any, Self
from uuid import UUID

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from pydantic import SecretStr

from app.config import Settings

KEY_VERSION = 1
_NONCE_BYTES = 12


class SealBroken(Exception):
    """Wrong key, wrong context or damaged data. Carries no detail on purpose."""


def canonical_json(value: Any) -> bytes:
    """One byte form per value, so equal payloads always have equal digests."""
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()


def normalize_phone(raw: str | None) -> str | None:
    """Ten digit Indian numbers in any common spelling give the same digits."""
    digits = "".join(str(int(char)) for char in raw or "" if char.isdecimal())
    for prefix in ("0091", "91", "0"):
        if digits.startswith(prefix) and len(digits) == 10 + len(prefix):
            return digits[len(prefix) :]
    return digits or None


class Keyring:
    def __init__(self, *, encryption_key: bytes, contact_secret: bytes, tenant_secret: bytes):
        self._fields = {KEY_VERSION: AESGCM(_derive(encryption_key, "field-encryption"))}
        self._payloads = _derive(encryption_key, "payload-digest")
        self._contacts = contact_secret
        self._tenants = tenant_secret

    @classmethod
    def from_settings(cls, settings: Settings) -> Self | None:
        """None when a secret is missing. Without keys the app stores no customer data."""
        encryption, contacts, tenants = (
            settings.app_encryption_key,
            settings.phone_hash_secret,
            settings.tenant_hash_secret,
        )
        if encryption is None or contacts is None or tenants is None:
            return None
        return cls(
            encryption_key=base64.urlsafe_b64decode(encryption.get_secret_value()),
            contact_secret=contacts.get_secret_value().encode(),
            tenant_secret=tenants.get_secret_value().encode(),
        )

    # --- Encryption

    def seal(self, plain: bytes, context: str) -> bytes:
        nonce = os.urandom(_NONCE_BYTES)
        sealed = self._fields[KEY_VERSION].encrypt(nonce, plain, context.encode())
        return bytes([KEY_VERSION]) + nonce + sealed

    def open(self, sealed: bytes, context: str) -> bytes:
        cipher = self._fields.get(sealed[0]) if sealed else None
        if cipher is None:
            raise SealBroken
        nonce, body = sealed[1 : 1 + _NONCE_BYTES], sealed[1 + _NONCE_BYTES :]
        try:
            return cipher.decrypt(nonce, body, context.encode())
        except (InvalidTag, ValueError):
            raise SealBroken from None

    def seal_json(self, value: Any, context: str) -> bytes:
        return self.seal(canonical_json(value), context)

    def open_json(self, sealed: bytes, context: str) -> Any:
        return json.loads(self.open(sealed, context))

    # --- Digests

    def credential_id(self, api_key: SecretStr) -> UUID:
        """Identifies a TMS key. The rate budget belongs to this, not to a tenant."""
        return _uuid(self._tenants, "credential", api_key.get_secret_value())

    def tenant_id(self, api_key: SecretStr, source: str) -> UUID:
        return _uuid(self._tenants, "tenant", source, api_key.get_secret_value())

    def contact_subject(self, tenant_id: UUID, scope: str, value: str) -> str:
        """Scoped to the tenant, so the same person cannot be linked across tenants."""
        return _hmac(self._contacts, scope, str(tenant_id), value).hex()

    def payload_digest(self, tenant_id: UUID, purpose: str, payload: bytes) -> str:
        return _hmac(self._payloads, purpose, str(tenant_id), payload.decode()).hex()

    def idempotency_key(self, tenant_id: UUID, ndr_id: str, action: str, revision: int) -> str:
        parts = (str(tenant_id), ndr_id, action, str(revision))
        return "w1-" + _hmac(self._payloads, "idempotency", *parts).hex()


class SessionKeys:
    """Digests for what a browser holds. The tokens are random and never stored."""

    def __init__(self, secret: SecretStr) -> None:
        self._secret = secret.get_secret_value().encode()

    @staticmethod
    def new_token() -> str:
        return secrets.token_urlsafe(32)

    def session_digest(self, token: str, code: SecretStr | None = None) -> str:
        """A staff session also depends on the person's code, so a new code ends the old ones."""
        parts = () if code is None else (code.get_secret_value(),)
        return _hmac(self._secret, "desk-session", token, *parts).hex()

    def chat_digest(self, token: str) -> str:
        return _hmac(self._secret, "customer-chat", token).hex()

    def csrf_token(self, session_id: UUID) -> str:
        return _hmac(self._secret, "csrf", str(session_id)).hex()

    def same_code(self, given: str, expected: SecretStr) -> bool:
        """Compares digests, so neither the length nor a common start can be measured."""
        one = _hmac(self._secret, "staff-code", given)
        return hmac.compare_digest(
            one, _hmac(self._secret, "staff-code", expected.get_secret_value())
        )


def _derive(master: bytes, purpose: str) -> bytes:
    kdf = HKDF(algorithm=hashes.SHA256(), length=32, salt=None, info=f"{purpose}:v1".encode())
    return kdf.derive(master)


def _hmac(key: bytes, *parts: str) -> bytes:
    # Length prefixes keep ("ab", "c") and ("a", "bc") different.
    message = b"".join(len(raw).to_bytes(4) + raw for raw in (part.encode() for part in parts))
    return hmac.new(key, message, hashlib.sha256).digest()


def _uuid(key: bytes, *parts: str) -> UUID:
    return UUID(bytes=_hmac(key, *parts)[:16], version=5)
