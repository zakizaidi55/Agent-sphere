import hashlib
import secrets
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from fastapi import Depends, HTTPException, Query, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from jose import JWTError, jwt
from passlib.context import CryptContext

from app.core.config import get_settings

settings = get_settings()

_bearer_scheme = HTTPBearer(auto_error=False)

# Argon2 is the OWASP-recommended default for password hashing (memory-hard,
# resistant to GPU/ASIC cracking). `deprecated="auto"` lets us swap/add
# schemes later without breaking verification of already-hashed passwords.
_password_context = CryptContext(schemes=["argon2"], deprecated="auto")


def hash_password(password: str) -> str:
    return _password_context.hash(password)


def verify_password(password: str, password_hash: str) -> bool:
    try:
        return _password_context.verify(password, password_hash)
    except ValueError:
        # Malformed/unrecognized hash -- never let this crash the request,
        # just treat as a failed verification.
        return False


def hash_opaque_token(raw_token: str) -> str:
    """High-entropy random secrets (refresh tokens, invitation tokens --
    not low-entropy passwords) only need a fast cryptographic hash, not a
    deliberately slow KDF; using Argon2 here would just add latency/DoS
    cost for no security benefit given the input's existing entropy."""
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


# Backward-compatible alias: existing call sites (and tests) import
# `hash_refresh_token` specifically; keep it working without duplicating
# the implementation.
hash_refresh_token = hash_opaque_token


def generate_refresh_token() -> tuple[str, str]:
    """Returns (raw_token, token_hash). Only the hash is ever persisted;
    the raw token is returned to the client exactly once."""
    raw_token = secrets.token_urlsafe(48)
    return raw_token, hash_refresh_token(raw_token)


def generate_invitation_token() -> tuple[str, str]:
    """Returns (raw_token, token_hash) for a membership invitation. Reuses
    the same high-entropy-secret hashing approach as refresh tokens (fast
    SHA-256, not a slow KDF) since an invitation token is also a random,
    unguessable secret rather than a user-chosen password. Only the hash
    is ever persisted (`invitations.token_hash`); the raw token is
    returned to the inviter exactly once, to be delivered out-of-band
    (e.g. email) -- never stored or logged in plaintext."""
    raw_token = secrets.token_urlsafe(32)
    return raw_token, hash_opaque_token(raw_token)


@dataclass(frozen=True)
class CurrentUser:
    """Identity extracted from a verified JWT.

    Only the user's own identity is trusted from the token. Which tenant
    the user is currently acting as is *not* taken from the token (or from
    any client-supplied header/path/query value) at face value — it is
    always re-validated against the `Membership` table by
    `app.core.tenant_context.get_tenant_context` before any tenant-scoped
    query runs.
    """

    user_id: str
    email: str


def create_access_token(user_id: str, email: str) -> str:
    """Issue a signed, short-lived access token (`exp` set from
    `settings.access_token_expire_minutes`). Used by `/auth/login`,
    `/auth/refresh`, and the dev-login endpoint."""
    now = datetime.now(UTC)
    payload = {
        "sub": user_id,
        "email": email,
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(minutes=settings.access_token_expire_minutes)).timestamp()),
    }
    if settings.jwt_issuer:
        payload["iss"] = settings.jwt_issuer
    if settings.jwt_audience:
        payload["aud"] = settings.jwt_audience
    return jwt.encode(payload, settings.jwt_secret, algorithm=settings.jwt_algorithm)


async def get_current_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer_scheme),
) -> CurrentUser:
    if credentials is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing bearer token",
        )
    try:
        payload = jwt.decode(
            credentials.credentials,
            settings.jwt_secret,
            algorithms=[settings.jwt_algorithm],
            issuer=settings.jwt_issuer,
            audience=settings.jwt_audience,
            options={
                "verify_iss": bool(settings.jwt_issuer),
                "verify_aud": bool(settings.jwt_audience),
            },
        )
    except JWTError as exc:
        # Deliberately generic — never reveal whether the token was
        # expired, malformed, or had a bad signature (avoids giving an
        # attacker a signal about why a request was rejected).
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired token",
        ) from exc

    user_id = payload.get("sub")
    email = payload.get("email")
    if not user_id or not email:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Token missing required claims",
        )

    return CurrentUser(user_id=user_id, email=email)


async def get_current_user_for_stream(
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer_scheme),
    access_token: str | None = Query(default=None, alias="access_token"),
) -> CurrentUser:
    """SSE/EventSource-compatible auth helper.

    Browser EventSource cannot attach arbitrary Authorization headers in a
    portable way, so this accepts `?access_token=` as a fallback while still
    preferring standard Bearer auth when available.
    """

    if credentials is not None:
        return await get_current_user(credentials)
    if not access_token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing bearer token",
        )

    manual = HTTPAuthorizationCredentials(scheme="Bearer", credentials=access_token)
    return await get_current_user(credentials=manual)
