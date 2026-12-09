"""Webhook secret handling and request authentication.

* Secrets are generated server-side, encrypted at rest with Fernet, and
  only ever returned by the API once (create / rotate responses).
* Signature scheme (Stripe-style): ``X-AgentSphere-Timestamp`` (unix
  seconds) and ``X-AgentSphere-Signature: v1=<hex hmac-sha256>`` over
  ``"{timestamp}.{raw_body}"``. Requests outside the tolerance window are
  rejected, and an accepted signature can never be accepted twice (replay
  protection is enforced by a unique index on the signature hash).
* ``secret`` mode compares the ``X-Webhook-Secret`` header in constant time.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
import time
from dataclasses import dataclass

from cryptography.fernet import Fernet, InvalidToken

from app.core.config import get_settings

SIGNATURE_HEADER = "x-agentsphere-signature"
TIMESTAMP_HEADER = "x-agentsphere-timestamp"
SECRET_HEADER = "x-webhook-secret"  # noqa: S105 - header name, not a secret
SIGNATURE_VERSION = "v1"


def generate_public_id() -> str:
    return "wh_" + secrets.token_urlsafe(24)


def generate_secret() -> str:
    return "whsec_" + secrets.token_urlsafe(32)


def _fernet() -> Fernet:
    settings = get_settings()
    key = settings.trigger_secret_encryption_key
    if not key:
        if settings.environment != "development":
            raise RuntimeError(
                "TRIGGER_SECRET_ENCRYPTION_KEY must be set outside development"
            )
        digest = hashlib.sha256(
            b"agentsphere-dev-trigger-secret:" + settings.jwt_secret.encode()
        ).digest()
        key = base64.urlsafe_b64encode(digest).decode()
    return Fernet(key.encode())


def encrypt_secret(secret: str) -> str:
    return _fernet().encrypt(secret.encode()).decode()


def decrypt_secret(token: str) -> str | None:
    try:
        return _fernet().decrypt(token.encode()).decode()
    except InvalidToken:
        return None


def compute_signature(secret: str, timestamp: str, body: bytes) -> str:
    mac = hmac.new(secret.encode(), timestamp.encode() + b"." + body, hashlib.sha256)
    return f"{SIGNATURE_VERSION}={mac.hexdigest()}"


@dataclass(frozen=True)
class AuthResult:
    ok: bool
    reason: str | None = None
    signature_hash: str | None = None


def verify_signature(
    *,
    secrets_list: list[str],
    timestamp_header: str | None,
    signature_header: str | None,
    body: bytes,
    tolerance_seconds: int,
    now: float | None = None,
) -> AuthResult:
    if not timestamp_header or not signature_header:
        return AuthResult(False, "missing_signature_headers")
    try:
        ts = int(timestamp_header)
    except ValueError:
        return AuthResult(False, "invalid_timestamp")
    current = now if now is not None else time.time()
    if abs(current - ts) > tolerance_seconds:
        return AuthResult(False, "timestamp_outside_tolerance")
    provided = signature_header.strip()
    for secret in secrets_list:
        expected = compute_signature(secret, timestamp_header, body)
        if hmac.compare_digest(expected, provided):
            return AuthResult(True, None, hashlib.sha256(provided.encode()).hexdigest())
    return AuthResult(False, "signature_mismatch")


def verify_shared_secret(*, secrets_list: list[str], header_value: str | None) -> AuthResult:
    if not header_value:
        return AuthResult(False, "missing_secret_header")
    for secret in secrets_list:
        if hmac.compare_digest(secret.encode(), header_value.encode()):
            return AuthResult(True)
    return AuthResult(False, "secret_mismatch")
