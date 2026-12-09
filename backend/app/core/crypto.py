"""Credential encryption service (Milestone 12).

* Fernet (AES-128-CBC + HMAC-SHA256) via ``MultiFernet``: the first key
  encrypts, every key can decrypt, so keys rotate without downtime
  (``re_encrypt`` migrates a token to the newest key).
* Keys come from ``INTEGRATION_ENCRYPTION_KEYS`` (env / secret manager), never
  from source code or the database. In development a key is derived from
  ``JWT_SECRET`` so a fresh checkout works; outside development a missing key
  is a hard error.
* Each ciphertext is *bound* to a context (tenant id + connection id): the
  context is embedded in the encrypted envelope and verified on decrypt, so a
  ciphertext copied to another row/tenant refuses to decrypt.
"""

from __future__ import annotations

import base64
import hashlib
import json
from typing import Any

from cryptography.fernet import Fernet, InvalidToken, MultiFernet

from app.core.config import get_settings


class CryptoError(Exception):
    """Decryption failed (wrong key, tampering, or wrong binding context)."""


def _keys() -> list[Fernet]:
    settings = get_settings()
    raw = (settings.integration_encryption_keys or "").strip()
    if raw:
        return [Fernet(k.strip().encode()) for k in raw.split(",") if k.strip()]
    if settings.environment not in {"development", "test"}:
        raise RuntimeError("INTEGRATION_ENCRYPTION_KEYS must be set outside development")
    digest = hashlib.sha256(b"agentsphere-dev-integrations:" + settings.jwt_secret.encode()).digest()
    return [Fernet(base64.urlsafe_b64encode(digest))]


def _multi() -> MultiFernet:
    return MultiFernet(_keys())


def encrypt_json(payload: dict[str, Any], *, context: str) -> str:
    envelope = {"ctx": context, "data": payload}
    return _multi().encrypt(json.dumps(envelope, separators=(",", ":")).encode()).decode()


def decrypt_json(token: str, *, context: str) -> dict[str, Any]:
    try:
        envelope = json.loads(_multi().decrypt(token.encode()))
    except (InvalidToken, ValueError) as exc:
        raise CryptoError("Credential could not be decrypted") from exc
    if envelope.get("ctx") != context:
        raise CryptoError("Credential binding mismatch")
    data = envelope.get("data")
    if not isinstance(data, dict):
        raise CryptoError("Malformed credential envelope")
    return data


def re_encrypt(token: str, *, context: str) -> str:
    """Re-encrypt with the newest key (after key rotation)."""
    return encrypt_json(decrypt_json(token, context=context), context=context)


def generate_key() -> str:
    return Fernet.generate_key().decode()
