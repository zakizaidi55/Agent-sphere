"""Integration connections: connect, rotate, revoke, health, OAuth."""

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import record_audit_event
from app.core.authorization import require_permission
from app.core.database import get_db
from app.core.tenant_context import TenantContext
from app.services import connections as svc
from app.services import oauth

router = APIRouter(prefix="/integrations", tags=["integrations"])


def _http(exc: Exception) -> HTTPException:
    return HTTPException(status_code=getattr(exc, "status_code", 400), detail=str(exc))


class ConnectionCreate(BaseModel):
    provider: str = Field(min_length=1, max_length=32)
    name: str = Field(min_length=1, max_length=128)
    authType: str = Field(min_length=1, max_length=32)
    credentials: dict[str, Any] = Field(default_factory=dict)
    config: dict[str, Any] = Field(default_factory=dict)
    scope: Literal["tenant", "user"] = "tenant"


class ConnectionRotate(BaseModel):
    credentials: dict[str, Any]
    config: dict[str, Any] | None = None


class OAuthStart(BaseModel):
    provider: str
    name: str = Field(min_length=1, max_length=128)
    access: Literal["read", "write"] = "read"
    scope: Literal["tenant", "user"] = "tenant"


class OAuthCallback(BaseModel):
    code: str = Field(min_length=1, max_length=2048)
    state: str = Field(min_length=1, max_length=4096)


@router.get("/providers")
async def providers(tenant_ctx: TenantContext = Depends(require_permission("integration:read"))):
    return {"providers": [
        {"provider": key, "label": spec["label"],
         "authTypes": [{"authType": a, "fields": f, "secretFields": [x for x in f if x in svc.SECRET_FIELDS]}
                       for a, f in spec["auth"].items()],
         "configFields": spec["config"],
         "oauth": {"supported": key in oauth.OAUTH, "configured": oauth.configured(key) if key in oauth.OAUTH else False}}
        for key, spec in svc.PROVIDERS.items()]}


@router.get("")
async def list_connections(
    db: AsyncSession = Depends(get_db),
    tenant_ctx: TenantContext = Depends(require_permission("integration:read")),
):
    rows = await svc.list_connections(db, tenant_ctx.tenant_id, tenant_ctx.user_id)
    return {"items": [svc.serialize(c) for c in rows]}


async def _visible(db, tenant_ctx, conn_id: uuid.UUID, *, manage: bool = False):
    conn = await svc.get_connection(db, tenant_ctx.tenant_id, conn_id)
    # Other users' personal connections look non-existent, never forbidden.
    if conn is None or not svc.can_use(conn, tenant_ctx.user_id):
        raise HTTPException(status_code=404, detail="Connection not found")
    return conn


@router.post("", status_code=status.HTTP_201_CREATED)
async def create_connection(
    payload: ConnectionCreate,
    db: AsyncSession = Depends(get_db),
    tenant_ctx: TenantContext = Depends(require_permission("integration:manage")),
):
    try:
        conn = await svc.create_connection(
            db, tenant_id=tenant_ctx.tenant_id, user_id=tenant_ctx.user_id, provider=payload.provider,
            name=payload.name, auth_type=payload.authType, credentials=payload.credentials,
            config=payload.config, user_scoped=payload.scope == "user")
    except svc.ConnectionError_ as exc:
        raise _http(exc) from exc
    await db.commit()
    return svc.serialize(conn)


@router.get("/{connection_id}")
async def get_connection(
    connection_id: uuid.UUID, db: AsyncSession = Depends(get_db),
    tenant_ctx: TenantContext = Depends(require_permission("integration:read")),
):
    return svc.serialize(await _visible(db, tenant_ctx, connection_id))


@router.post("/{connection_id}/rotate")
async def rotate(
    connection_id: uuid.UUID, payload: ConnectionRotate, db: AsyncSession = Depends(get_db),
    tenant_ctx: TenantContext = Depends(require_permission("integration:manage")),
):
    conn = await _visible(db, tenant_ctx, connection_id)
    try:
        await svc.rotate_credentials(db, conn, user_id=tenant_ctx.user_id,
                                     credentials=payload.credentials, config=payload.config)
    except svc.ConnectionError_ as exc:
        raise _http(exc) from exc
    await db.commit()
    return svc.serialize(conn)


@router.delete("/{connection_id}", status_code=status.HTTP_204_NO_CONTENT)
async def revoke(
    connection_id: uuid.UUID, db: AsyncSession = Depends(get_db),
    tenant_ctx: TenantContext = Depends(require_permission("integration:manage")),
):
    conn = await _visible(db, tenant_ctx, connection_id)
    await svc.revoke_connection(db, conn, user_id=tenant_ctx.user_id)
    await db.commit()


@router.post("/{connection_id}/test")
async def test_connection(
    connection_id: uuid.UUID, db: AsyncSession = Depends(get_db),
    tenant_ctx: TenantContext = Depends(require_permission("integration:manage")),
):
    conn = await _visible(db, tenant_ctx, connection_id)
    if conn.status == "revoked":
        raise HTTPException(status_code=409, detail="Connection is revoked")
    ok, message = await svc.check_connection(db, conn)
    await record_audit_event(db, action="integration.tested", resource_type="integration_connection",
                             resource_id=str(conn.id), tenant_id=tenant_ctx.tenant_id,
                             user_id=tenant_ctx.user_id, metadata={"ok": ok})
    await db.commit()
    return {"ok": ok, "message": message, "connection": svc.serialize(conn)}


@router.post("/oauth/start")
async def oauth_start(
    payload: OAuthStart,
    tenant_ctx: TenantContext = Depends(require_permission("integration:manage")),
):
    try:
        return oauth.build_authorize_url(
            payload.provider, tenant_id=tenant_ctx.tenant_id, user_id=tenant_ctx.user_id,
            name=payload.name, access=payload.access, user_scoped=payload.scope == "user")
    except oauth.OAuthError as exc:
        raise _http(exc) from exc


@router.post("/oauth/callback", status_code=status.HTTP_201_CREATED)
async def oauth_callback(
    payload: OAuthCallback, db: AsyncSession = Depends(get_db),
    tenant_ctx: TenantContext = Depends(require_permission("integration:manage")),
):
    try:
        state = oauth.verify_state(payload.state, tenant_id=tenant_ctx.tenant_id, user_id=tenant_ctx.user_id)
        token = await oauth.exchange_code(state["provider"], payload.code)
        expires = (datetime.now(UTC) + timedelta(seconds=int(token["expires_in"]))) if token.get("expires_in") else None
        conn = await svc.create_connection(
            db, tenant_id=tenant_ctx.tenant_id, user_id=tenant_ctx.user_id, provider=state["provider"],
            name=state["name"], auth_type="oauth", credentials=token["credentials"],
            user_scoped=bool(state.get("user_scoped")), scopes=token["scopes"], expires_at=expires)
    except (oauth.OAuthError, svc.ConnectionError_) as exc:
        raise _http(exc) from exc
    await db.commit()
    return svc.serialize(conn)
