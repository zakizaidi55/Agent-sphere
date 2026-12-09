"""Public webhook ingress: ``/api/v1/hooks/{public_id}``.

No user auth here — the caller proves possession of the trigger's secret
(HMAC signature or shared secret). The tenant is resolved from the
trigger row itself (never from anything the caller sends), via a narrow
SECURITY DEFINER lookup, after which all queries run under normal RLS.

Order of checks (cheapest/least-revealing first): IP rate limit →
resolve → active → per-trigger rate limit → method → body size →
authentication (+ replay) → JSON parse → schema validation → size vs
execution limit → idempotency → fire.
"""

from __future__ import annotations

import json
import logging
import re
import uuid
from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from jsonschema import Draft202012Validator
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.database import get_db
from app.core.webhook_rate_limit import hit
from app.models.trigger import (
    TriggerRunStatus,
    TriggerState,
    TriggerType,
    WebhookDelivery,
    WebhookOutcome,
    WorkflowTrigger,
)
from app.services.trigger_dispatch import (
    enqueue_trigger_execution,
    fire_trigger,
    set_tenant_context,
)
from app.services.webhook_security import (
    SECRET_HEADER,
    SIGNATURE_HEADER,
    TIMESTAMP_HEADER,
    AuthResult,
    decrypt_secret,
    verify_shared_secret,
    verify_signature,
)

LOGGER = logging.getLogger("agentsphere.webhooks")
router = APIRouter(prefix="/hooks", tags=["webhooks"])

PUBLIC_ID_RE = re.compile(r"^[A-Za-z0-9_-]{8,48}$")
IDEMPOTENCY_RE = re.compile(r"^[\x21-\x7e]{1,255}$")
# Allowlist of headers persisted for debugging. Never auth headers.
STORED_HEADERS = (
    "content-type",
    "content-length",
    "user-agent",
    "idempotency-key",
    "x-request-id",
    TIMESTAMP_HEADER,
)
PREVIEW_CHARS = 2000


def _error(status_code: int, code: str, message: str, *, headers=None, details=None) -> JSONResponse:
    body: dict[str, Any] = {"error": {"code": code, "message": message}}
    if details:
        body["error"]["details"] = details
    return JSONResponse(status_code=status_code, content=body, headers=headers)


class _TooLarge(Exception):
    pass


async def _read_body(request: Request, limit: int) -> bytes:
    declared = request.headers.get("content-length")
    if declared and declared.isdigit() and int(declared) > limit:
        raise _TooLarge
    chunks: list[bytes] = []
    total = 0
    async for chunk in request.stream():
        total += len(chunk)
        if total > limit:
            raise _TooLarge
        chunks.append(chunk)
    return b"".join(chunks)


def _client_ip(request: Request) -> str:
    return request.client.host if request.client else "unknown"


async def _record(
    db: AsyncSession,
    trigger: WorkflowTrigger,
    request: Request,
    *,
    outcome: WebhookOutcome,
    status_code: int,
    body_size: int = 0,
    idempotency_key: str | None = None,
    signature_hash: str | None = None,
    preview: str | None = None,
    error: str | None = None,
    execution_id: uuid.UUID | None = None,
    delivery_id: uuid.UUID | None = None,
) -> WebhookDelivery:
    delivery = WebhookDelivery(
        id=delivery_id or uuid.uuid4(),
        tenant_id=trigger.tenant_id,
        trigger_id=trigger.id,
        method=request.method,
        outcome=outcome.value,
        status_code=status_code,
        idempotency_key=idempotency_key,
        signature_hash=signature_hash,
        source_ip=_client_ip(request),
        headers={h: request.headers[h][:200] for h in STORED_HEADERS if h in request.headers},
        body_size=body_size,
        payload_preview=preview,
        execution_id=execution_id,
        error=error[:1000] if error else None,
    )
    db.add(delivery)
    await db.flush()
    return delivery


async def _reject(
    db: AsyncSession,
    trigger: WorkflowTrigger,
    request: Request,
    outcome: WebhookOutcome,
    status_code: int,
    code: str,
    message: str,
    *,
    headers=None,
    details=None,
    **record_kwargs: Any,
) -> JSONResponse:
    await _record(
        db, trigger, request, outcome=outcome, status_code=status_code, error=message, **record_kwargs
    )
    await db.commit()
    return _error(status_code, code, message, headers=headers, details=details)


def _auth_secrets(trigger: WorkflowTrigger) -> list[str]:
    out: list[str] = []
    if trigger.secret_encrypted:
        current = decrypt_secret(trigger.secret_encrypted)
        if current:
            out.append(current)
    if (
        trigger.previous_secret_encrypted
        and trigger.previous_secret_expires_at
        and trigger.previous_secret_expires_at > datetime.now(UTC)
    ):
        previous = decrypt_secret(trigger.previous_secret_encrypted)
        if previous:
            out.append(previous)
    return out


def _schema_errors(schema: dict[str, Any], payload: Any) -> list[dict[str, str]]:
    validator = Draft202012Validator(schema)
    errors = sorted(validator.iter_errors(payload), key=lambda e: list(e.absolute_path))
    return [
        {"path": "/" + "/".join(str(p) for p in e.absolute_path), "message": e.message[:300]}
        for e in errors[:10]
    ]


async def _existing_delivery(
    db: AsyncSession, trigger: WorkflowTrigger, *, key: str | None, sig_hash: str | None
) -> tuple[str, WebhookDelivery] | None:
    if key:
        found = (
            await db.execute(
                select(WebhookDelivery).where(
                    WebhookDelivery.trigger_id == trigger.id,
                    WebhookDelivery.idempotency_key == key,
                    WebhookDelivery.outcome == WebhookOutcome.accepted.value,
                )
            )
        ).scalar_one_or_none()
        if found:
            return "duplicate", found
    if sig_hash:
        found = (
            await db.execute(
                select(WebhookDelivery).where(
                    WebhookDelivery.trigger_id == trigger.id,
                    WebhookDelivery.signature_hash == sig_hash,
                    WebhookDelivery.outcome == WebhookOutcome.accepted.value,
                )
            )
        ).scalar_one_or_none()
        if found:
            return "replay", found
    return None


def _duplicate_response(existing: WebhookDelivery) -> JSONResponse:
    return JSONResponse(
        status_code=200,
        content={
            "deliveryId": str(existing.id),
            "executionId": str(existing.execution_id) if existing.execution_id else None,
            "status": "duplicate",
            "duplicate": True,
        },
    )


@router.api_route("/{public_id}", methods=["GET", "POST", "PUT", "PATCH", "DELETE"])
async def receive_webhook(
    public_id: str, request: Request, db: AsyncSession = Depends(get_db)
) -> JSONResponse:
    settings = get_settings()

    allowed, retry_after = await hit(f"ip:{_client_ip(request)}", settings.webhook_rate_limit_per_minute * 5)
    if not allowed:
        return _error(429, "rate_limited", "Too many requests", headers={"Retry-After": str(retry_after)})

    if not PUBLIC_ID_RE.match(public_id):
        return _error(404, "webhook_not_found", "Webhook not found")

    resolved = (
        await db.execute(
            text("SELECT trigger_id, tenant_id FROM resolve_webhook_trigger(:pid)"),
            {"pid": public_id},
        )
    ).first()
    if resolved is None:
        return _error(404, "webhook_not_found", "Webhook not found")

    await set_tenant_context(db, resolved.tenant_id)
    trigger = (
        await db.execute(
            select(WorkflowTrigger).where(
                WorkflowTrigger.id == resolved.trigger_id,
                WorkflowTrigger.tenant_id == resolved.tenant_id,
                WorkflowTrigger.trigger_type == TriggerType.webhook.value,
            )
        )
    ).scalar_one_or_none()
    if trigger is None:
        return _error(404, "webhook_not_found", "Webhook not found")
    if trigger.state != TriggerState.active.value:
        return _error(404, "webhook_inactive", "Webhook is not active")

    config = trigger.config or {}
    limit = int(config.get("rateLimitPerMinute") or settings.webhook_rate_limit_per_minute)
    allowed, retry_after = await hit(f"trigger:{trigger.id}", limit)
    if not allowed:
        return _error(429, "rate_limited", "Webhook rate limit exceeded", headers={"Retry-After": str(retry_after)})

    methods = config.get("allowedMethods") or ["POST"]
    if request.method not in methods:
        return await _reject(
            db, trigger, request, WebhookOutcome.method_not_allowed, 405, "method_not_allowed",
            f"Method {request.method} is not allowed; use one of {methods}",
            headers={"Allow": ", ".join(methods)},
        )

    try:
        body = await _read_body(request, settings.webhook_max_body_bytes)
    except _TooLarge:
        return await _reject(
            db, trigger, request, WebhookOutcome.payload_too_large, 413, "payload_too_large",
            f"Request body exceeds {settings.webhook_max_body_bytes} bytes",
        )

    # --- authentication ---
    secrets_list = _auth_secrets(trigger)
    auth: AuthResult
    if not secrets_list:
        auth = AuthResult(False, "no_active_secret")
    elif config.get("authMode", "signature") == "signature":
        auth = verify_signature(
            secrets_list=secrets_list,
            timestamp_header=request.headers.get(TIMESTAMP_HEADER),
            signature_header=request.headers.get(SIGNATURE_HEADER),
            body=body,
            tolerance_seconds=settings.webhook_signature_tolerance_seconds,
        )
    else:
        auth = verify_shared_secret(
            secrets_list=secrets_list, header_value=request.headers.get(SECRET_HEADER)
        )
    if not auth.ok:
        # Uniform 401 body: don't tell the caller *which* check failed.
        await _record(
            db, trigger, request, outcome=WebhookOutcome.auth_failed, status_code=401,
            body_size=len(body), error=f"auth_failed:{auth.reason}",
        )
        await db.commit()
        return _error(401, "unauthorized", "Invalid or missing webhook credentials")

    preview = body[:PREVIEW_CHARS].decode("utf-8", errors="replace") if body else None

    idem_key = request.headers.get("idempotency-key")
    if idem_key is not None and not IDEMPOTENCY_RE.match(idem_key):
        return await _reject(
            db, trigger, request, WebhookOutcome.invalid_payload, 400, "invalid_idempotency_key",
            "Idempotency-Key must be 1-255 printable ASCII characters",
            body_size=len(body), preview=preview,
        )

    # --- idempotency / replay (cheap pre-check; unique indexes are the arbiter) ---
    conflict = await _existing_delivery(db, trigger, key=idem_key, sig_hash=auth.signature_hash)
    if conflict:
        kind, existing = conflict
        if kind == "duplicate":
            return _duplicate_response(existing)
        return await _reject(
            db, trigger, request, WebhookOutcome.replay, 409, "replay_detected",
            "This signed request was already processed",
            body_size=len(body), preview=preview,
        )

    # --- payload ---
    payload: Any
    if request.method in ("GET", "DELETE") and not body:
        payload = dict(request.query_params)
    elif not body:
        payload = {}
    else:
        try:
            payload = json.loads(body)
        except (ValueError, UnicodeDecodeError):
            return await _reject(
                db, trigger, request, WebhookOutcome.invalid_payload, 400, "invalid_json",
                "Request body is not valid JSON", body_size=len(body), preview=preview,
            )
    schema = config.get("payloadSchema")
    if schema:
        errors = _schema_errors(schema, payload)
        if errors:
            return await _reject(
                db, trigger, request, WebhookOutcome.invalid_payload, 422, "payload_validation_failed",
                "Payload does not match the configured schema",
                details=errors, body_size=len(body), preview=preview,
            )

    delivery_id = uuid.uuid4()
    input_data = {
        "payload": payload,
        "webhook": {
            "deliveryId": str(delivery_id),
            "triggerId": str(trigger.id),
            "method": request.method,
            "receivedAt": datetime.now(UTC).isoformat(),
            "query": dict(request.query_params),
        },
    }
    if len(json.dumps(input_data).encode()) > settings.workflow_execution_max_input_bytes:
        return await _reject(
            db, trigger, request, WebhookOutcome.payload_too_large, 413, "payload_too_large",
            f"Payload exceeds the execution input limit of {settings.workflow_execution_max_input_bytes} bytes",
            body_size=len(body), preview=preview,
        )

    tenant_id, trigger_id = trigger.tenant_id, trigger.id
    try:
        delivery = await _record(
            db, trigger, request, outcome=WebhookOutcome.accepted, status_code=202,
            body_size=len(body), idempotency_key=idem_key,
            signature_hash=auth.signature_hash, preview=preview, delivery_id=delivery_id,
        )
    except IntegrityError:
        # Lost a race with an identical concurrent request.
        await db.rollback()
        await set_tenant_context(db, tenant_id)
        trigger = (
            await db.execute(select(WorkflowTrigger).where(WorkflowTrigger.id == trigger_id))
        ).scalar_one()
        conflict = await _existing_delivery(db, trigger, key=idem_key, sig_hash=auth.signature_hash)
        if conflict and conflict[0] == "duplicate":
            return _duplicate_response(conflict[1])
        return await _reject(
            db, trigger, request, WebhookOutcome.replay, 409, "replay_detected",
            "This signed request was already processed", body_size=len(body),
        )

    fired = await fire_trigger(
        db,
        trigger,
        # The delivery row (unique per Idempotency-Key / signature) is the
        # dedupe arbiter; keying the run on it keeps a failed attempt from
        # burning the caller's Idempotency-Key.
        idempotency_key=f"delivery:{delivery.id}",
        input_data=input_data,
        context={"delivery_id": str(delivery.id)},
    )
    status_map = {
        TriggerRunStatus.failed.value: (WebhookOutcome.workflow_unavailable, 409, "workflow_unavailable"),
        TriggerRunStatus.skipped_limit.value: (WebhookOutcome.execution_limit, 429, "execution_limit"),
    }
    if fired.status in status_map:
        outcome, code, error_code = status_map[fired.status]
        delivery.outcome = outcome.value  # frees the idempotency key for a retry
        delivery.status_code = code
        delivery.error = fired.run.error
        message = fired.run.error or "Workflow cannot be executed right now"
        await db.commit()
        return _error(code, error_code, message)

    delivery.execution_id = fired.execution.id if fired.execution else None
    execution = fired.execution
    await db.commit()
    if execution is not None:
        await enqueue_trigger_execution(execution)
    return JSONResponse(
        status_code=202,
        content={
            "deliveryId": str(delivery.id),
            "executionId": str(delivery.execution_id) if delivery.execution_id else None,
            "status": "queued",
            "duplicate": False,
        },
    )
