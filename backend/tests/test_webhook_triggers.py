"""Public webhook ingress: auth, signatures, replay, idempotency, limits."""

import asyncio
import json
import time
import uuid

from sqlalchemy import select

from app.models.identity import AuditLog
from app.models.trigger import WebhookDelivery
from app.models.workflow import WorkflowExecution

from .trigger_helpers import (
    BASE,
    basic_definition,
    create_trigger,
    create_workflow,
    patch_enqueue,
    signed_headers,
)

SCHEMA = {
    "type": "object",
    "required": ["order_id"],
    "properties": {"order_id": {"type": "integer"}},
    "additionalProperties": True,
}


async def _hook(client, **config):
    wf = await create_workflow(client, basic_definition())
    cfg = {"allowedMethods": ["POST"], "authMode": "signature", **config}
    trig = await create_trigger(client, wf["id"], "webhook", "Orders", cfg)
    return wf, trig, trig["secret"]


def _path(trig):
    return trig["webhook"]["path"]


async def _deliveries(db_session, trigger_id):
    async with db_session() as s:
        return (
            await s.execute(
                select(WebhookDelivery)
                .where(WebhookDelivery.trigger_id == uuid.UUID(trigger_id))
                .order_by(WebhookDelivery.received_at)
            )
        ).scalars().all()


async def _executions(db_session):
    async with db_session() as s:
        return (await s.execute(select(WorkflowExecution))).scalars().all()


async def test_secret_only_revealed_once_and_never_leaked(client, db_session, caplog):
    wf, trig, secret = await _hook(client)
    assert secret.startswith("whsec_")
    fetched = (await client.get(f"{BASE}/triggers/{trig['id']}")).json()
    listed = (await client.get(f"{BASE}/triggers")).json()
    for body in (json.dumps(fetched), json.dumps(listed)):
        assert secret not in body
        assert "secret_encrypted" not in body and "secret\"" not in body
    assert "secret" not in fetched

    # Stored encrypted, not plaintext.
    from app.models.trigger import WorkflowTrigger

    async with db_session() as s:
        row = (await s.execute(select(WorkflowTrigger))).scalar_one()
        assert secret not in (row.secret_encrypted or "")

    with patch_enqueue():
        body = b'{"order_id": 1}'
        r = await client.post(_path(trig), content=body, headers=signed_headers(secret, body))
    assert r.status_code == 202
    assert secret not in caplog.text and secret not in r.text
    async with db_session() as s:
        logs = (await s.execute(select(AuditLog))).scalars().all()
    assert secret not in json.dumps([l.audit_metadata for l in logs])
    for d in await _deliveries(db_session, trig["id"]):
        assert secret not in json.dumps(d.headers) and "signature" not in json.dumps(d.headers).lower()


async def test_valid_signed_request_triggers_correct_workflow_end_to_end(client, db_session):
    from unittest.mock import patch

    from app.workers.workflow_jobs import process_workflow_execution_job

    wf, trig, secret = await _hook(client, payloadSchema=SCHEMA)
    body = json.dumps({"order_id": 42, "note": "hi"}).encode()
    with patch_enqueue() as enqueue:
        r = await client.post(_path(trig), content=body, headers=signed_headers(secret, body))
    assert r.status_code == 202, r.text
    data = r.json()
    assert data["status"] == "queued" and data["duplicate"] is False
    enqueue.assert_awaited_once()

    execs = await _executions(db_session)
    assert len(execs) == 1
    ex = execs[0]
    assert str(ex.workflow_id) == wf["id"] and str(ex.id) == data["executionId"]
    assert ex.input_data["payload"] == {"order_id": 42, "note": "hi"}
    assert ex.metadata_json["trigger"]["type"] == "webhook"

    with patch("app.workers.workflow_jobs.AsyncSessionLocal", new=db_session):
        await process_workflow_execution_job({"worker_id": "t"}, str(ex.id), str(ex.tenant_id))
    detail = (await client.get(f"{BASE}/executions/{ex.id}")).json()
    assert detail["status"] == "completed"

    deliveries = await _deliveries(db_session, trig["id"])
    assert deliveries[0].outcome == "accepted" and str(deliveries[0].execution_id) == data["executionId"]
    assert deliveries[0].body_size == len(body) and "order_id" in deliveries[0].payload_preview
    history = (await client.get(f"{BASE}/triggers/{trig['id']}/runs")).json()
    assert history[0]["status"] == "enqueued" and history[0]["executionStatus"] == "completed"
    shown = (await client.get(f"{BASE}/triggers/{trig['id']}/deliveries")).json()
    assert shown[0]["outcome"] == "accepted"


async def test_signature_failures_are_rejected_uniformly(client, db_session):
    wf, trig, secret = await _hook(client)
    body = b'{"a": 1}'
    good = signed_headers(secret, body)
    cases = {
        "no headers": {"Content-Type": "application/json"},
        "wrong secret": signed_headers("whsec_wrong", body),
        "tampered body": good,
        "stale timestamp": signed_headers(secret, body, ts=int(time.time()) - 3600),
        "future timestamp": signed_headers(secret, body, ts=int(time.time()) + 3600),
        "bad timestamp": {**good, "X-AgentSphere-Timestamp": "abc"},
    }
    with patch_enqueue() as enqueue:
        for name, headers in cases.items():
            payload = b'{"a": 2}' if name == "tampered body" else body
            r = await client.post(_path(trig), content=payload, headers=headers)
            assert r.status_code == 401, name
            assert r.json()["error"]["code"] == "unauthorized"
    enqueue.assert_not_awaited()
    assert await _executions(db_session) == []
    outcomes = {d.outcome for d in await _deliveries(db_session, trig["id"])}
    assert outcomes == {"auth_failed"}
    for d in await _deliveries(db_session, trig["id"]):
        assert d.payload_preview is None  # never store unauthenticated bodies


async def test_shared_secret_mode(client, db_session):
    wf, trig, secret = await _hook(client, authMode="secret")
    with patch_enqueue():
        bad = await client.post(_path(trig), json={}, headers={"X-Webhook-Secret": "nope"})
        ok = await client.post(_path(trig), json={"x": 1}, headers={"X-Webhook-Secret": secret})
    assert bad.status_code == 401 and ok.status_code == 202


async def test_replay_of_signed_request_is_rejected(client, db_session):
    wf, trig, secret = await _hook(client)
    body = b'{"n": 1}'
    headers = signed_headers(secret, body)
    with patch_enqueue():
        first = await client.post(_path(trig), content=body, headers=headers)
        replay = await client.post(_path(trig), content=body, headers=headers)
    assert first.status_code == 202
    assert replay.status_code == 409 and replay.json()["error"]["code"] == "replay_detected"
    assert len(await _executions(db_session)) == 1


async def test_idempotency_key_returns_original_without_new_execution(client, db_session):
    wf, trig, secret = await _hook(client)
    body = b'{"n": 1}'
    with patch_enqueue() as enqueue:
        a = await client.post(
            _path(trig), content=body, headers=signed_headers(secret, body, extra={"Idempotency-Key": "evt-1"})
        )
        # Retried with a fresh timestamp/signature but the same key.
        b = await client.post(
            _path(trig), content=body, headers=signed_headers(secret, body, ts=int(time.time()) + 1, extra={"Idempotency-Key": "evt-1"})
        )
        c = await client.post(
            _path(trig), content=body, headers=signed_headers(secret, body, ts=int(time.time()) + 2, extra={"Idempotency-Key": "evt-2"})
        )
    assert a.status_code == 202 and b.status_code == 200 and c.status_code == 202
    assert b.json()["duplicate"] is True and b.json()["executionId"] == a.json()["executionId"]
    assert len(await _executions(db_session)) == 2
    assert enqueue.await_count == 2


async def test_concurrent_identical_requests_create_one_execution(client, db_session):
    wf, trig, secret = await _hook(client, authMode="secret")
    with patch_enqueue():
        rs = await asyncio.gather(
            *(
                client.post(
                    _path(trig), json={"n": 1},
                    headers={"X-Webhook-Secret": secret, "Idempotency-Key": "same"},
                )
                for _ in range(5)
            )
        )
    assert sorted(r.status_code for r in rs).count(202) == 1
    assert all(r.status_code in (200, 202) for r in rs)
    assert len(await _executions(db_session)) == 1


async def test_invalid_payload_and_schema_errors(client, db_session):
    wf, trig, secret = await _hook(client, payloadSchema=SCHEMA)
    with patch_enqueue() as enqueue:
        body = b'{"order_id": "not-int"}'
        r = await client.post(_path(trig), content=body, headers=signed_headers(secret, body))
        assert r.status_code == 422
        err = r.json()["error"]
        assert err["code"] == "payload_validation_failed"
        assert err["details"][0]["path"] == "/order_id"

        body = b"{not json"
        r = await client.post(_path(trig), content=body, headers=signed_headers(secret, body))
        assert r.status_code == 400 and r.json()["error"]["code"] == "invalid_json"
    enqueue.assert_not_awaited()
    assert {d.outcome for d in await _deliveries(db_session, trig["id"])} == {"invalid_payload"}


async def test_method_restrictions_and_get_query_payload(client, db_session):
    wf, trig, secret = await _hook(client, allowedMethods=["GET"], authMode="secret")
    with patch_enqueue():
        bad = await client.post(_path(trig), json={}, headers={"X-Webhook-Secret": secret})
        ok = await client.get(_path(trig) + "?a=1", headers={"X-Webhook-Secret": secret})
    assert bad.status_code == 405 and "GET" in bad.headers["allow"]
    assert ok.status_code == 202
    assert (await _executions(db_session))[0].input_data["payload"] == {"a": "1"}


async def test_body_size_limit(client, db_session, monkeypatch):
    monkeypatch.setenv("WEBHOOK_MAX_BODY_BYTES", "100")
    from app.core.config import get_settings

    get_settings.cache_clear()
    wf, trig, secret = await _hook(client, authMode="secret")
    big = json.dumps({"x": "y" * 500}).encode()
    with patch_enqueue():
        r = await client.post(
            _path(trig), content=big, headers={"X-Webhook-Secret": secret, "Content-Type": "application/json"}
        )
    assert r.status_code == 413 and r.json()["error"]["code"] == "payload_too_large"
    assert await _executions(db_session) == []


async def test_rate_limiting(client, db_session):
    wf, trig, secret = await _hook(client, authMode="secret", rateLimitPerMinute=3)
    statuses = []
    with patch_enqueue():
        for i in range(5):
            r = await client.post(_path(trig), json={"i": i}, headers={"X-Webhook-Secret": secret})
            statuses.append(r.status_code)
    assert statuses == [202, 202, 202, 429, 429]
    assert "retry-after" in r.headers
    assert r.json()["error"]["code"] == "rate_limited"
    assert len(await _executions(db_session)) == 3


async def test_unknown_and_inactive_webhooks_404(client, db_session):
    wf, trig, secret = await _hook(client, authMode="secret")
    assert (await client.post("/api/v1/hooks/wh_doesnotexist12345", json={})).status_code == 404
    assert (await client.post("/api/v1/hooks/x", json={})).status_code == 404
    await client.post(f"{BASE}/triggers/{trig['id']}/disable")
    r = await client.post(_path(trig), json={}, headers={"X-Webhook-Secret": secret})
    assert r.status_code == 404 and r.json()["error"]["code"] == "webhook_inactive"
    await client.post(f"{BASE}/triggers/{trig['id']}/enable")
    with patch_enqueue():
        r = await client.post(_path(trig), json={}, headers={"X-Webhook-Secret": secret})
    assert r.status_code == 202


async def test_secret_rotation_with_grace_and_hard_cutover(client, db_session):
    wf, trig, old = await _hook(client)
    body = b'{"n": 1}'
    rot = (await client.post(f"{BASE}/triggers/{trig['id']}/rotate-secret", json={"graceSeconds": 600})).json()
    new = rot["secret"]
    assert new != old and rot["webhook"]["previousSecretValidUntil"] is not None
    with patch_enqueue():
        r_new = await client.post(_path(trig), content=body, headers=signed_headers(new, body))
        r_old = await client.post(
            _path(trig), content=b'{"n": 2}', headers=signed_headers(old, b'{"n": 2}')
        )
    assert r_new.status_code == 202 and r_old.status_code == 202  # grace window

    rot2 = (await client.post(f"{BASE}/triggers/{trig['id']}/rotate-secret", json={"graceSeconds": 0})).json()
    with patch_enqueue():
        for stale in (old, new):
            b = b'{"n": 3}'
            r = await client.post(_path(trig), content=b, headers=signed_headers(stale, b))
            assert r.status_code == 401
        b = b'{"n": 4}'
        ok = await client.post(_path(trig), content=b, headers=signed_headers(rot2["secret"], b))
    assert ok.status_code == 202
    # GET never returns the new secret.
    assert rot2["secret"] not in (await client.get(f"{BASE}/triggers/{trig['id']}")).text
    async with db_session() as s:
        actions = [l.action for l in (await s.execute(select(AuditLog))).scalars().all()]
    assert actions.count("trigger.secret_rotated") == 2


async def test_unpublished_workflow_returns_409_and_allows_retry(client, db_session):
    wf = await create_workflow(client, basic_definition(), publish=False)
    trig = await create_trigger(
        client, wf["id"], "webhook", "Early", {"authMode": "secret"}
    )
    secret = trig["secret"]
    hdr = {"X-Webhook-Secret": secret, "Idempotency-Key": "k1"}
    with patch_enqueue():
        r = await client.post(_path(trig), json={}, headers=hdr)
        assert r.status_code == 409 and r.json()["error"]["code"] == "workflow_unavailable"
        assert await _executions(db_session) == []
        assert (await client.post(f"{BASE}/workflows/{wf['id']}/publish")).status_code == 200
        retry = await client.post(_path(trig), json={}, headers=hdr)
    assert retry.status_code == 202  # failed attempt did not burn the idempotency key


async def test_payload_over_execution_input_limit_rejected(client, db_session, monkeypatch):
    monkeypatch.setenv("WORKFLOW_EXECUTION_MAX_INPUT_BYTES", "300")
    from app.core.config import get_settings

    get_settings.cache_clear()
    wf, trig, secret = await _hook(client, authMode="secret")
    with patch_enqueue():
        r = await client.post(
            _path(trig), json={"x": "y" * 400}, headers={"X-Webhook-Secret": secret}
        )
    assert r.status_code == 413


async def test_webhook_cannot_reach_another_tenants_workflow(client, db_session, make_tenant, as_tenant):
    """The workflow is determined solely by the trigger row; the caller has
    no way to name a workflow or tenant."""
    wf_a, trig_a, secret_a = await _hook(client, authMode="secret")
    tenant_b, user_b, role_b = await make_tenant("tenant-b", "b@example.com")
    as_tenant(tenant_b, user_b, role_b)
    wf_b = await create_workflow(client, basic_definition(), name="B WF")
    trig_b = await create_trigger(client, wf_b["id"], "webhook", "B hook", {"authMode": "secret"})

    with patch_enqueue():
        # A's secret against B's endpoint: rejected.
        bad = await client.post(
            _path(trig_b), json={"workflow_id": wf_a["id"], "tenant_id": "x"},
            headers={"X-Webhook-Secret": secret_a},
        )
        # B's secret against B's endpoint, hostile body naming A's workflow/tenant + query.
        ok = await client.post(
            _path(trig_b) + f"?workflow_id={wf_a['id']}", json={"workflow_id": wf_a["id"]},
            headers={"X-Webhook-Secret": trig_b["secret"], "X-Tenant-Id": str(tenant_b)},
        )
    assert bad.status_code == 401 and ok.status_code == 202
    execs = await _executions(db_session)
    assert len(execs) == 1
    assert str(execs[0].workflow_id) == wf_b["id"] and execs[0].tenant_id == tenant_b


async def test_rls_app_role_can_resolve_webhook_only_via_lookup_function(
    client, db_session, app_role_sessionmaker
):
    from sqlalchemy import text

    wf, trig, secret = await _hook(client)
    async with app_role_sessionmaker() as s:
        # Direct table access without tenant context sees nothing (RLS).
        assert (await s.execute(text("SELECT count(*) FROM workflow_triggers"))).scalar_one() == 0
        found = (
            await s.execute(
                text("SELECT trigger_id, tenant_id FROM resolve_webhook_trigger(:p)"),
                {"p": trig["webhook"]["publicId"]},
            )
        ).first()
        assert str(found.trigger_id) == trig["id"]
        assert (await s.execute(text("SELECT count(*) FROM workflow_triggers"))).scalar_one() == 0
