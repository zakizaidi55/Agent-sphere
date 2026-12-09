"""Integration connection management: encrypted credential storage,
rotation, revocation, health checks and per-use authorization."""

from __future__ import annotations

import asyncio
import re
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.billing.quota import check_static, ensure_provider_allowed
from app.core.audit import record_audit_event
from app.core.config import get_settings
from app.core.crypto import CryptoError, decrypt_json, encrypt_json
from app.models.integration import IntegrationConnection
from app.tools.base import ToolError
from app.tools.net import SafeHttpClient

HOST_RE = re.compile(r"^(?=.{1,253}$)([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?)(\.[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?)*$")

# provider -> auth_type -> required credential fields
PROVIDERS: dict[str, dict[str, Any]] = {
    "http": {
        "label": "Generic HTTP / REST API",
        "auth": {
            "none": [],
            "bearer": ["token"],
            "basic": ["username", "password"],
            "api_key_header": ["header_name", "value"],
            "api_key_query": ["param_name", "value"],
        },
        "config": ["allowedHosts"],
    },
    "github": {"label": "GitHub", "auth": {"api_key": ["token"], "oauth": ["token"]}, "config": []},
    "slack": {"label": "Slack", "auth": {"api_key": ["token"], "oauth": ["token"]}, "config": []},
    "google_drive": {
        "label": "Google Drive",
        "auth": {"oauth": ["access_token"], "api_key": ["access_token"]},
        "config": [],
    },
    "smtp": {"label": "Email (SMTP)", "auth": {"smtp": ["host"]}, "config": ["fromAddress"]},
    "brave_search": {"label": "Web search (Brave)", "auth": {"api_key": ["api_key"]}, "config": []},
}
SECRET_FIELDS = {"token", "password", "value", "api_key", "access_token", "refresh_token", "client_secret"}


class ConnectionError_(Exception):
    def __init__(self, message: str, status_code: int = 400) -> None:
        super().__init__(message)
        self.status_code = status_code


def _context(tenant_id: uuid.UUID, conn_id: uuid.UUID) -> str:
    return f"{tenant_id}:{conn_id}"


def _validate(provider: str, auth_type: str, credentials: dict[str, Any], config: dict[str, Any]) -> tuple[dict, dict]:
    spec = PROVIDERS.get(provider)
    if spec is None:
        raise ConnectionError_(f"Unknown provider '{provider}'", 422)
    if auth_type not in spec["auth"]:
        raise ConnectionError_(f"Auth type '{auth_type}' is not supported for {provider}", 422)
    required = spec["auth"][auth_type]
    clean: dict[str, Any] = {}
    for key, value in (credentials or {}).items():
        if not isinstance(key, str) or not isinstance(value, (str, int)) or len(str(value)) > 8192:
            raise ConnectionError_(f"Credential field '{key}' is invalid", 422)
        clean[key] = value
    missing = [f for f in required if not clean.get(f)]
    if missing:
        raise ConnectionError_(f"Missing credential fields: {', '.join(missing)}", 422)
    if provider == "http":
        clean["type"] = auth_type
        hosts = config.get("allowedHosts")
        if not (isinstance(hosts, list) and hosts and all(isinstance(h, str) and HOST_RE.fullmatch(h.lower()) for h in hosts)):
            raise ConnectionError_("HTTP connections require config.allowedHosts (hostnames)", 422)
        config = {**config, "allowedHosts": sorted({h.lower() for h in hosts})}
        if auth_type == "none":
            clean = {}
    if provider == "smtp":
        from app.tools.providers.email_tool import _ADDR

        if not _ADDR.fullmatch(str(config.get("fromAddress", ""))):
            raise ConnectionError_("SMTP connections require a valid config.fromAddress", 422)
        if clean.get("username") and not clean.get("password"):
            raise ConnectionError_("SMTP password is required when a username is set", 422)
        clean["port"] = int(clean.get("port") or 587)
        if clean.get("security", "starttls") not in {"starttls", "ssl", "none"}:
            raise ConnectionError_("security must be starttls, ssl or none", 422)
        clean.setdefault("security", "starttls")
        host = str(clean["host"]).lower()
        if not HOST_RE.fullmatch(host) and not re.fullmatch(r"[0-9a-f:.]+", host):
            raise ConnectionError_("Invalid SMTP host", 422)
    allowed_cfg = {k: v for k, v in config.items() if k in set(spec["config"]) | {"note"}}
    return clean, allowed_cfg


def _hint(creds: dict[str, Any]) -> str | None:
    for key in ("token", "api_key", "access_token", "value", "password"):
        v = creds.get(key)
        if v:
            return "…" + str(v)[-4:]
    return None


async def create_connection(
    db: AsyncSession, *, tenant_id: uuid.UUID, user_id: uuid.UUID, provider: str, name: str,
    auth_type: str, credentials: dict[str, Any], config: dict[str, Any] | None = None,
    user_scoped: bool = False, scopes: list[str] | None = None, expires_at: datetime | None = None,
) -> IntegrationConnection:
    creds, cfg = _validate(provider, auth_type, credentials, config or {})
    await ensure_provider_allowed(db, tenant_id, provider)
    await check_static(db, tenant_id, "integrations")
    if provider == "smtp":
        from app.tools.providers.email_tool import _resolve_smtp

        try:
            await _resolve_smtp(str(creds["host"]), int(creds["port"]))
        except ToolError as exc:
            raise ConnectionError_(exc.message, 422) from exc
    name = name.strip()
    existing = (await db.execute(select(IntegrationConnection.id).where(
        IntegrationConnection.tenant_id == tenant_id, IntegrationConnection.name == name,
        IntegrationConnection.status != "revoked"))).first()
    if existing:
        raise ConnectionError_("A connection with this name already exists", 409)
    conn_id = uuid.uuid4()
    conn = IntegrationConnection(
        id=conn_id, tenant_id=tenant_id, owner_user_id=user_id if user_scoped else None,
        provider=provider, name=name, auth_type=auth_type,
        encrypted_credentials=encrypt_json(creds, context=_context(tenant_id, conn_id)),
        secret_hint=_hint(creds), config=cfg, scopes=scopes or [], status="active",
        expires_at=expires_at, created_by=user_id,
    )
    db.add(conn)
    await db.flush()
    await record_audit_event(
        db, action="integration.connected", resource_type="integration_connection",
        resource_id=str(conn.id), tenant_id=tenant_id, user_id=user_id,
        metadata={"provider": provider, "auth_type": auth_type, "user_scoped": user_scoped},
    )
    return conn


async def get_connection(db: AsyncSession, tenant_id: uuid.UUID, conn_id: uuid.UUID) -> IntegrationConnection | None:
    return (await db.execute(select(IntegrationConnection).where(
        IntegrationConnection.id == conn_id, IntegrationConnection.tenant_id == tenant_id))).scalar_one_or_none()


async def list_connections(db: AsyncSession, tenant_id: uuid.UUID, user_id: uuid.UUID) -> list[IntegrationConnection]:
    rows = await db.execute(select(IntegrationConnection).where(
        IntegrationConnection.tenant_id == tenant_id,
        or_(IntegrationConnection.owner_user_id.is_(None), IntegrationConnection.owner_user_id == user_id),
    ).order_by(IntegrationConnection.created_at.desc()))
    return list(rows.scalars())


def can_use(conn: IntegrationConnection, user_id: uuid.UUID | None) -> bool:
    return conn.owner_user_id is None or (user_id is not None and conn.owner_user_id == user_id)


def assert_usable(conn: IntegrationConnection | None, *, tenant_id: uuid.UUID, user_id: uuid.UUID | None,
                  provider: str | None = None) -> IntegrationConnection:
    """Raises ToolError (code=connection_*) unless this connection may be used now."""
    if conn is None or conn.tenant_id != tenant_id:
        raise ToolError("connection_not_found", "The selected connection does not exist")
    if provider and conn.provider != provider:
        raise ToolError("connection_invalid", "The selected connection is for a different provider")
    if conn.status != "active":
        raise ToolError("connection_unavailable", f"The selected connection is {conn.status}")
    if not can_use(conn, user_id):
        raise ToolError("connection_forbidden", "You are not allowed to use this connection")
    if conn.expires_at and conn.expires_at < datetime.now(UTC) and not _refreshable(conn):
        raise ToolError("connection_expired", "The selected connection has expired; reconnect it")
    return conn


def _refreshable(conn: IntegrationConnection) -> bool:
    return conn.provider == "google_drive" and conn.auth_type == "oauth"


def decrypt_credentials(conn: IntegrationConnection) -> dict[str, Any]:
    try:
        return decrypt_json(conn.encrypted_credentials, context=_context(conn.tenant_id, conn.id))
    except CryptoError as exc:
        raise ToolError("credential_error", "Stored credentials could not be read; rotate the connection") from exc


async def credentials_for_use(db: AsyncSession, conn: IntegrationConnection) -> dict[str, Any]:
    creds = decrypt_credentials(conn)
    if _refreshable(conn) and creds.get("refresh_token") and (
        conn.expires_at is None or conn.expires_at < datetime.now(UTC) + timedelta(seconds=60)
    ):
        from app.services.oauth import refresh_google_token

        refreshed = await refresh_google_token(creds["refresh_token"])
        creds = {**creds, "access_token": refreshed["access_token"]}
        conn.encrypted_credentials = encrypt_json(creds, context=_context(conn.tenant_id, conn.id))
        conn.expires_at = datetime.now(UTC) + timedelta(seconds=int(refreshed.get("expires_in", 3600)))
        await db.flush()
    return creds


async def rotate_credentials(
    db: AsyncSession, conn: IntegrationConnection, *, user_id: uuid.UUID,
    credentials: dict[str, Any], config: dict[str, Any] | None = None,
) -> IntegrationConnection:
    if conn.status == "revoked":
        raise ConnectionError_("Revoked connections cannot be rotated; create a new one", 409)
    creds, cfg = _validate(conn.provider, conn.auth_type, credentials, config if config is not None else conn.config)
    conn.encrypted_credentials = encrypt_json(creds, context=_context(conn.tenant_id, conn.id))
    conn.secret_hint = _hint(creds)
    conn.config = cfg
    conn.status = "active"
    conn.rotated_at = datetime.now(UTC)
    conn.last_check_ok = None
    conn.last_check_message = None
    await db.flush()
    await record_audit_event(db, action="integration.rotated", resource_type="integration_connection",
                             resource_id=str(conn.id), tenant_id=conn.tenant_id, user_id=user_id,
                             metadata={"provider": conn.provider})
    return conn


async def revoke_connection(db: AsyncSession, conn: IntegrationConnection, *, user_id: uuid.UUID) -> None:
    """Disconnects: the stored secret is destroyed (overwritten) and the
    connection can never be used again. The provider-side token is NOT
    revoked automatically; do that at the provider if the secret leaked."""
    conn.encrypted_credentials = encrypt_json({}, context=_context(conn.tenant_id, conn.id))
    conn.secret_hint = None
    conn.status = "revoked"
    conn.revoked_at = datetime.now(UTC)
    await db.flush()
    await record_audit_event(db, action="integration.revoked", resource_type="integration_connection",
                             resource_id=str(conn.id), tenant_id=conn.tenant_id, user_id=user_id,
                             metadata={"provider": conn.provider})


def serialize(conn: IntegrationConnection, viewer_id: uuid.UUID | None = None) -> dict[str, Any]:
    return {
        "id": str(conn.id), "provider": conn.provider,
        "providerLabel": PROVIDERS.get(conn.provider, {}).get("label", conn.provider),
        "name": conn.name, "authType": conn.auth_type,
        "scope": "tenant" if conn.owner_user_id is None else "user",
        "ownerUserId": str(conn.owner_user_id) if conn.owner_user_id else None,
        "status": conn.status, "secretHint": conn.secret_hint, "config": conn.config,
        "scopes": conn.scopes, "expiresAt": conn.expires_at, "lastCheckedAt": conn.last_checked_at,
        "lastCheckOk": conn.last_check_ok, "lastCheckMessage": conn.last_check_message,
        "rotatedAt": conn.rotated_at, "revokedAt": conn.revoked_at, "createdAt": conn.created_at,
    }


# --------------------------------------------------------------- health check


async def check_connection(db: AsyncSession, conn: IntegrationConnection, *, client: SafeHttpClient | None = None) -> tuple[bool, str]:
    """Calls a cheap, read-only provider endpoint. Result is stored on the row
    (message is sanitised and never contains credentials)."""
    client = client or SafeHttpClient()
    ok, message = False, "Unknown error"
    try:
        creds = await credentials_for_use(db, conn)
        ok, message = await _probe(conn, creds, client)
    except ToolError as exc:
        ok, message = False, exc.message
    except Exception as exc:  # noqa: BLE001
        ok, message = False, f"Health check failed ({type(exc).__name__})"
    conn.last_checked_at = datetime.now(UTC)
    conn.last_check_ok = ok
    conn.last_check_message = message[:500]
    if not ok and "authentication failed" in message.lower():
        conn.status = "error"
    elif ok and conn.status == "error":
        conn.status = "active"
    await db.flush()
    return ok, message


async def _probe(conn: IntegrationConnection, creds: dict[str, Any], client: SafeHttpClient) -> tuple[bool, str]:
    from app.tools.providers._common import raise_for_status

    p = conn.provider
    if p == "github":
        r = await client.request("GET", "https://api.github.com/user", allowed_hosts=["api.github.com"],
                                 headers={"Accept": "application/vnd.github+json", "User-Agent": "AgentSphere"},
                                 auth_headers={"Authorization": f"Bearer {creds['token']}"}, credential_hosts=["api.github.com"])
        raise_for_status(r, provider="GitHub")
        return True, f"Authenticated as {r.json().get('login', 'unknown')}"
    if p == "slack":
        r = await client.request("POST", "https://slack.com/api/auth.test", allowed_hosts=["slack.com"],
                                 auth_headers={"Authorization": f"Bearer {creds['token']}"}, credential_hosts=["slack.com"])
        raise_for_status(r, provider="Slack")
        data = r.json()
        if not data.get("ok"):
            return False, f"Slack authentication failed: {str(data.get('error'))[:60]}"
        return True, f"Authenticated to workspace {data.get('team', 'unknown')}"
    if p == "google_drive":
        r = await client.request("GET", "https://www.googleapis.com/drive/v3/about", params={"fields": "user(displayName)"},
                                 allowed_hosts=["www.googleapis.com"],
                                 auth_headers={"Authorization": f"Bearer {creds['access_token']}"}, credential_hosts=["www.googleapis.com"])
        raise_for_status(r, provider="Google Drive")
        return True, "Authenticated to Google Drive"
    if p == "brave_search":
        r = await client.request("GET", "https://api.search.brave.com/res/v1/web/search", params={"q": "test", "count": 1},
                                 allowed_hosts=["api.search.brave.com"],
                                 auth_headers={"X-Subscription-Token": creds["api_key"]}, credential_hosts=["api.search.brave.com"])
        raise_for_status(r, provider="Brave Search")
        return True, "API key accepted"
    if p == "smtp":
        from app.tools.providers.email_tool import smtp_probe

        await smtp_probe(creds)
        return True, "SMTP login succeeded"
    if p == "http":
        return True, "Stored; HTTP connections cannot be verified without a target URL"
    return False, "No health check for this provider"
