"""Quota enforcement and metering across API requests, agents, tools, knowledge bases and workers."""

import json
from datetime import UTC, datetime
import uuid
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest
from arq.worker import Retry
from sqlalchemy import select

from app.billing import quota, usage
from app.kb import embeddings as emb
from app.kb.embeddings import set_embedding_provider
from app.models.billing import QuotaReservation, UsageEvent
from app.models.integration import ToolExecution
from app.workers.workflow_jobs import process_workflow_execution_job

from tests.approval_helpers import add_member, exec_tenant, publish, run_job, start
from tests.billing_helpers import BASE, events, set_overrides, set_plan, tenant_a_id
from tests.kb_helpers import create_kb, ingest, install_embedder, upload
from tests.tool_helpers import MockProvider, agent_payload, create_connection, json_response

pytestmark = pytest.mark.asyncio


@pytest.fixture
async def tid(client, db_session):
    return await tenant_a_id(db_session)


def quota_error(resp, resource):
    assert resp.status_code == 402, resp.text
    d = resp.json()["detail"]
    assert d["code"] == "quota_exceeded" and d["resource"] == resource, d
    assert {"current", "limit", "requested", "suggestedAction"} <= set(d)
    return d


# ----------------------------------------------------------- static resources


async def test_agent_workflow_and_kb_creation_limits(client, db_session, tid):
    await set_plan(db_session, tid, "free", overrides={"agents": 1, "workflows": 1, "knowledge_bases": 1})
    assert (await client.post(f"{BASE}/agents", json=agent_payload([]))).status_code == 201
    d = quota_error(await client.post(f"{BASE}/agents", json=agent_payload([])), "agents")
    assert d["current"] == 1 and d["limit"] == 1
    assert (await client.post(f"{BASE}/workflows", json={"name": "w1"})).status_code == 201
    quota_error(await client.post(f"{BASE}/workflows", json={"name": "w2"}), "workflows")
    assert (await client.post(f"{BASE}/knowledge-bases", json={"name": "k1"})).status_code == 201
    quota_error(await client.post(f"{BASE}/knowledge-bases", json={"name": "k2"}), "knowledge_bases")
    # existing resources stay fully usable at the limit; the rejection created nothing
    assert len((await client.get(f"{BASE}/agents")).json()) == 1
    assert len((await client.get(f"{BASE}/workflows")).json()) == 1
    # a plan upgrade immediately restores capacity
    await set_plan(db_session, tid, "professional")
    assert (await client.post(f"{BASE}/agents", json=agent_payload([]))).status_code == 201


async def test_document_count_and_storage_limits_and_rollback_on_reject(client, db_session, tid):
    install_embedder()
    emb._column_dims = None
    try:
        await set_plan(db_session, tid, "free", overrides={"documents": 2, "storage_bytes": 100})
        kb = await create_kb(client)
        assert (await upload(client, kb["id"], "a.txt", b"x" * 60)).status_code == 202
        d = quota_error(await upload(client, kb["id"], "b.txt", b"y" * 60), "storage_bytes")  # 120 > 100
        assert d["current"] == 60 and d["requested"] == 60
        assert (await upload(client, kb["id"], "c.txt", b"z" * 30)).status_code == 202
        quota_error(await upload(client, kb["id"], "d.txt", b"w" * 5), "documents")
        docs = (await client.get(f"{BASE}/knowledge-bases/{kb['id']}/documents")).json()
        assert docs["total"] == 2
        deleted = await client.delete(f"{BASE}/knowledge-bases/{kb['id']}/documents/{docs['items'][0]['id']}")
        assert deleted.status_code == 204
        assert (await upload(client, kb["id"], "e.txt", b"v" * 10)).status_code == 202  # deleting frees quota
        deltas = [float(e.quantity) for e in await events(db_session, tid, "storage_bytes_delta")]
        assert sorted(deltas)[0] < 0 and sum(deltas) == pytest.approx(60 + 30 - docs["items"][0]["sizeBytes"] + 10)
    finally:
        set_embedding_provider(None)


async def test_integration_limit_and_plan_feature_gating(client, db_session, tid):
    await set_plan(db_session, tid, "free", overrides={"integrations": 1})
    gh = {"provider": "github", "name": "gh", "authType": "api_key", "credentials": {"token": "t1234"}}
    blocked = await client.post(f"{BASE}/integrations", json=gh)
    assert blocked.status_code == 402 and blocked.json()["detail"]["code"] == "plan_feature_unavailable"
    assert "free" in blocked.json()["detail"]["message"].lower() and blocked.json()["detail"]["suggestedAction"]
    ok = {"provider": "brave_search", "name": "b1", "authType": "api_key", "credentials": {"api_key": "k1234"}}
    assert (await client.post(f"{BASE}/integrations", json=ok)).status_code == 201
    quota_error(await client.post(f"{BASE}/integrations", json={**ok, "name": "b2"}), "integrations")
    await set_plan(db_session, tid, "starter")
    assert (await client.post(f"{BASE}/integrations", json=gh)).status_code == 201


# ---------------------------------------------------------- workflow executions


async def simple_workflow(client):
    d = {"schemaVersion": 1, "nodes": [
        {"id": "t", "type": "manual_trigger", "name": "S", "position": {"x": 0, "y": 0}, "config": {}},
        {"id": "o", "type": "output", "name": "O", "position": {"x": 1, "y": 0}, "config": {"output_key": "r", "value": "ok"}}],
        "edges": [{"id": "e", "source": "t", "target": "o"}], "variables": {}}
    return await publish(client, d)


async def test_execution_quota_reserve_commit_cancel_and_idempotent_worker(client, db_session, tid):
    await set_plan(db_session, tid, "free", overrides={"workflow_executions": 2})
    wf = await simple_workflow(client)
    e1 = await start(client, wf["id"], {})
    e2 = await start(client, wf["id"], {})
    with patch("app.api.v1.workflows.enqueue_workflow_execution_job", new=AsyncMock()):
        d = quota_error(await client.post(f"{BASE}/workflows/{wf['id']}/execute", json={"input_data": {}}), "workflow_executions")
    assert d["reserved"] == 2 and d["current"] == 2
    # nothing counted as *used* yet: queued executions only hold reservations
    async with db_session() as s:
        assert await usage.month_total(s, tid, "workflow_executions") == 0
    # cancelling a queued execution releases its reservation (never started => never billed)
    assert (await client.post(f"{BASE}/executions/{e2['id']}/cancel")).status_code == 200
    e3 = await start(client, wf["id"], {})
    # the worker counts the start exactly once, even if the same job is delivered twice
    await run_job(db_session, e1["id"])
    await run_job(db_session, e1["id"])
    await run_job(db_session, e3["id"])
    assert (await client.get(f"{BASE}/executions/{e1['id']}")).json()["status"] == "completed"
    evs = await events(db_session, tid, "workflow_executions")
    assert len(evs) == 2 and {str(e.execution_id) for e in evs} == {e1["id"], e3["id"]}
    async with db_session() as s:
        used, reserved = await quota.current_usage(s, tid, "workflow_executions")
        assert (used, reserved) == (2, 0)
        res = {r.idempotency_key: r.status for r in (await s.execute(select(QuotaReservation).where(
            QuotaReservation.resource_type == "workflow_executions"))).scalars()}
        assert res[f"wfexec:{e2['id']}"] == "released" and res[f"wfexec:{e1['id']}"] == "committed"
    quota_error(await client.post(f"{BASE}/workflows/{wf['id']}/execute", json={"input_data": {}}), "workflow_executions")
    # completed executions stay readable at the limit
    assert (await client.get(f"{BASE}/executions/{e1['id']}")).status_code == 200


async def test_failed_enqueue_never_counts(client, db_session, tid):
    await set_plan(db_session, tid, "free", overrides={"workflow_executions": 1})
    wf = await simple_workflow(client)
    with patch("app.api.v1.workflows.enqueue_workflow_execution_job", new=AsyncMock(side_effect=RuntimeError("redis down"))):
        r = await client.post(f"{BASE}/workflows/{wf['id']}/execute", json={"input_data": {}})
    assert r.status_code == 503
    assert (await start(client, wf["id"], {}))["status"] == "queued"      # the failed attempt did not consume the quota


async def test_concurrency_slot_defers_the_job_and_is_released_afterwards(client, db_session, tid):
    await set_plan(db_session, tid, "free", overrides={"concurrent_executions": 1})
    wf = await simple_workflow(client)
    ex = await start(client, wf["id"], {})
    async with db_session() as s:   # another execution of this workspace is running somewhere
        await quota.acquire_slot(s, tid, "slot:someone-else")
        await s.commit()
    with pytest.raises(Retry):      # not a failure: the job is deferred
        await run_job(db_session, ex["id"])
    detail = (await client.get(f"{BASE}/executions/{ex['id']}")).json()
    assert detail["status"] == "queued" and detail["errorMessage"] is None
    assert await events(db_session, tid, "workflow_executions") == []   # not counted until it really starts
    async with db_session() as s:
        await quota.release_slot(s, tid, "slot:someone-else")
        await s.commit()
    await run_job(db_session, ex["id"])
    assert (await client.get(f"{BASE}/executions/{ex['id']}")).json()["status"] == "completed"
    async with db_session() as s:
        assert await quota.reserved_total(s, tid, "concurrent_executions") == 0   # slot released after the run


async def test_slot_released_and_start_counted_when_execution_fails(client, db_session, tid):
    """A run that starts and then fails consumed resources: it is counted once, and its slot is freed."""
    await set_plan(db_session, tid, "free", overrides={"concurrent_executions": 1, "workflow_executions": 5})
    d = {"schemaVersion": 1, "nodes": [
        {"id": "t", "type": "manual_trigger", "name": "S", "position": {"x": 0, "y": 0}, "config": {}},
        {"id": "a", "type": "ai_agent", "name": "inline", "position": {"x": 1, "y": 0},
         "config": {"user_prompt": "hello"}},
        {"id": "o", "type": "output", "name": "O", "position": {"x": 2, "y": 0}, "config": {"output_key": "r"}}],
        "edges": [{"id": "e1", "source": "t", "target": "a"}, {"id": "e2", "source": "a", "target": "o"}], "variables": {}}
    wf = await publish(client, d)
    ex = await start(client, wf["id"], {})
    from app.core.config import get_settings

    with patch.object(get_settings(), "openai_api_key", None), patch.object(get_settings(), "llm_provider", "openai"):
        try:
            await run_job(db_session, ex["id"])
        except Retry:
            pass
    assert (await client.get(f"{BASE}/executions/{ex['id']}")).json()["status"] in {"retrying", "failed"}
    assert len(await events(db_session, tid, "workflow_executions")) == 1
    async with db_session() as s:
        assert await quota.reserved_total(s, tid, "concurrent_executions") == 0


# -------------------------------------------------------------- agents & tokens


def fake_response(usage_dict):
    return MagicMock(output_text="hello there", model="gpt-4o-mini", provider="openai", raw_output={}, token_usage=usage_dict)


async def published_agent(client):
    r = await client.post(f"{BASE}/agents", json=agent_payload([]))
    aid = r.json()["agent"]["id"]
    await client.post(f"{BASE}/agents/{aid}/publish")
    return aid


async def run_agent(client, aid):
    return await client.post(f"{BASE}/agents/{aid}/test", json={"input": {}})


async def test_agent_execution_and_token_metering_provider_reported(client, db_session, tid):
    aid = await published_agent(client)
    with patch("app.services.model_providers.OpenAIProvider.invoke",
               AsyncMock(return_value=fake_response({"input_tokens": 120, "output_tokens": 30, "total_tokens": 150}))):
        assert (await run_agent(client, aid)).status_code == 200
    ae = await events(db_session, tid, "agent_executions")
    tokens = {e.resource_type: e for e in await events(db_session, tid) if e.resource_type.startswith("llm_")}
    assert len(ae) == 1 and ae[0].source == "measured"
    assert tokens["llm_input_tokens"].quantity == 120 and tokens["llm_input_tokens"].source == "provider"
    assert tokens["llm_output_tokens"].quantity == 30 and tokens["llm_output_tokens"].event_metadata["model"] == "gpt-4o-mini"
    async with db_session() as s:
        assert await usage.month_total(s, tid, "llm_tokens") == 150
        assert await quota.reserved_total(s, tid, "llm_tokens") == 0   # reservation reconciled to the actual numbers
    assert tokens["llm_output_tokens"].cost_usd is None                 # no pricing configured => no invented cost


async def test_unreported_tokens_are_labelled_estimates(client, db_session, tid):
    aid = await published_agent(client)
    with patch("app.services.model_providers.OpenAIProvider.invoke", AsyncMock(return_value=fake_response({}))):
        await run_agent(client, aid)
    toks = [e for e in await events(db_session, tid) if e.resource_type.startswith("llm_")]
    assert toks and {e.source for e in toks} == {"estimated"}


async def test_estimated_cost_only_with_pricing_configured(client, db_session, tid, monkeypatch):
    from decimal import Decimal

    from app.core.config import get_settings

    monkeypatch.setattr(get_settings(), "openai_input_cost_per_1k_tokens", Decimal("0.01"))
    monkeypatch.setattr(get_settings(), "openai_output_cost_per_1k_tokens", Decimal("0.03"))
    aid = await published_agent(client)
    with patch("app.services.model_providers.OpenAIProvider.invoke",
               AsyncMock(return_value=fake_response({"input_tokens": 1000, "output_tokens": 1000}))):
        await run_agent(client, aid)
    out = next(e for e in await events(db_session, tid, "llm_output_tokens"))
    assert out.cost_usd == Decimal("0.040000") and out.cost_source == "estimated"
    s = (await client.get(f"{BASE}/usage/summary")).json()
    assert s["cost"]["estimatedUsd"] == pytest.approx(0.04) and s["cost"]["providerReportedUsd"] == 0


async def test_agent_execution_limit_counts_started_runs_only(client, db_session, tid):
    await set_plan(db_session, tid, "free", overrides={"agent_executions": 1})
    aid = await published_agent(client)
    with patch("app.services.model_providers.OpenAIProvider.invoke",
               AsyncMock(return_value=fake_response({"input_tokens": 5, "output_tokens": 5}))) as inv:
        assert (await run_agent(client, aid)).status_code == 200
        d = quota_error(await run_agent(client, aid), "agent_executions")
        assert inv.await_count == 1                      # the provider was never called for the rejected run
    assert len(await events(db_session, tid, "agent_executions")) == 1
    async with db_session() as s:
        assert await quota.reserved_total(s, tid, "llm_tokens") == 0   # the rejected run holds no reservation
    assert d["suggestedAction"]


async def test_llm_token_limit_blocks_before_the_model_is_called(client, db_session, tid):
    await set_plan(db_session, tid, "free", overrides={"llm_tokens": 50})   # default max_tokens (1024) reserve exceeds it
    aid = await published_agent(client)
    with patch("app.services.model_providers.OpenAIProvider.invoke", AsyncMock()) as inv:
        quota_error(await run_agent(client, aid), "llm_tokens")
        assert inv.await_count == 0
    assert await events(db_session, tid, "agent_executions") == []     # a rejected operation is not billable usage


async def test_failed_provider_call_releases_the_reservation(client, db_session, tid):
    aid = await published_agent(client)
    with patch("app.services.model_providers.OpenAIProvider.invoke", AsyncMock(side_effect=RuntimeError("provider down"))):
        r = await run_agent(client, aid)
    assert r.status_code == 502
    async with db_session() as s:
        assert await quota.reserved_total(s, tid, "llm_tokens") == 0
    assert len(await events(db_session, tid, "agent_executions")) == 1    # the run started => counted
    assert [e for e in await events(db_session, tid) if e.resource_type.startswith("llm_")] == []  # no tokens invented


# ------------------------------------------------------------------ tools


async def test_tool_call_limit_counts_each_call_once_and_not_retries(client, db_session, tid):
    await set_plan(db_session, tid, "free", overrides={"tool_calls": 2})
    conn = await create_connection(client, provider="http", auth_type="none", credentials={},
                                   config={"allowedHosts": ["api.example.com"]})
    calls = {"n": 0}

    def flaky(request: httpx.Request):  # 503 then 200 => the runtime retries internally
        calls["n"] += 1
        return httpx.Response(503) if calls["n"] == 1 else json_response({"ok": True})

    async def call():
        return await client.post(f"{BASE}/tools/http.request/test", json={
            "connectionId": conn["id"], "arguments": {"url": "https://api.example.com/x"},
            "settings": {"allowedHosts": ["api.example.com"]}})

    with MockProvider(flaky):
        first = (await call()).json()
        second = (await call()).json()
        third = (await call()).json()
    assert first["status"] == "succeeded" and calls["n"] >= 3           # retried inside one logical call
    assert second["status"] == "succeeded"
    assert third["status"] == "error" and third["error"]["code"] == "quota_exceeded"
    assert third["error"]["resource"] == "tool_calls" and third["error"]["limit"] == 2
    assert len(await events(db_session, tid, "tool_calls")) == 2        # 2 calls, not 4 attempts
    async with db_session() as s:
        statuses = [r.status for r in (await s.execute(select(ToolExecution).order_by(ToolExecution.created_at))).scalars()]
    assert statuses == ["succeeded", "succeeded", "denied"]


async def test_tool_denied_by_plan_does_not_consume_quota(client, db_session, tid):
    await set_plan(db_session, tid, "free")
    # connection created while on a plan that allowed it, then the workspace downgrades
    await set_plan(db_session, tid, "starter")
    gh = await create_connection(client)                                  # github
    await set_plan(db_session, tid, "free")
    with MockProvider(lambda r: json_response([])) as mp:
        out = (await client.post(f"{BASE}/tools/github.list_repos/test", json={"connectionId": gh["id"], "arguments": {}})).json()
    assert out["status"] == "error" and out["error"]["code"] == "plan_feature_unavailable" and mp.requests == []
    assert await events(db_session, tid, "tool_calls") == []


# ---------------------------------------------------------- knowledge bases


async def test_kb_processing_and_embedding_metering_and_limits(client, db_session, tid):
    emb._column_dims = None
    embedder = install_embedder()
    try:
        await set_plan(db_session, tid, "free", overrides={"kb_documents_processed": 1})
        kb = await create_kb(client)
        a = (await upload(client, kb["id"], "a.txt", b"Refund policy: refunds within 30 days.")).json()
        b = (await upload(client, kb["id"], "b.txt", b"Shipping takes five days.")).json()
        assert (await ingest(db_session, a["id"]))["outcome"] == "ready"
        # idempotent: re-running the same revision never double counts
        await ingest(db_session, a["id"])
        failed = await ingest(db_session, b["id"])
        assert failed["outcome"] == "failed" and failed["code"] == "quota_exceeded"
        doc_b = (await client.get(f"{BASE}/knowledge-bases/{kb['id']}/documents/{b['id']}")).json()
        assert doc_b["status"] == "failed" and doc_b["errorCode"] == "quota_exceeded" and "limit" in doc_b["errorMessage"]
        assert len(await events(db_session, tid, "kb_documents_processed")) == 1
        emb_events = await events(db_session, tid, "embedding_tokens")
        assert len(emb_events) == 1 and emb_events[0].source == "estimated" and emb_events[0].event_metadata["purpose"] == "document"
        # retrieval embeds the query: metered too
        r = await client.post(f"{BASE}/knowledge-bases/{kb['id']}/search", json={"query": "refund days"})
        assert r.status_code == 200
        assert {e.event_metadata["purpose"] for e in await events(db_session, tid, "embedding_tokens")} == {"document", "query"}
        # exhausted embedding allowance blocks search with a structured error
        await set_overrides(db_session, tid, {"embedding_tokens": 1})
        quota_error(await client.post(f"{BASE}/knowledge-bases/{kb['id']}/search", json={"query": "again"}), "embedding_tokens")
    finally:
        set_embedding_provider(None)
        assert embedder


async def test_provider_reported_embedding_usage_is_preferred(db_session, tid, monkeypatch):
    from tests.test_kb_embeddings import mock_http, provider

    def h(request):
        n = len(json.loads(request.content)["input"])
        return httpx.Response(200, json={"data": [{"index": i, "embedding": [0.0] * 8} for i in range(n)],
                                         "usage": {"prompt_tokens": 11 * n, "total_tokens": 11 * n}})

    mock_http(monkeypatch, h)
    p = provider(batch_size=2)
    await p.embed(["a", "b", "c"])
    assert p.last_usage_tokens == 33


async def test_unreported_embedding_usage_is_none(db_session, monkeypatch):
    from tests.test_kb_embeddings import mock_http, provider

    mock_http(monkeypatch, lambda r: httpx.Response(200, json={"data": [{"index": 0, "embedding": [0.0] * 8}]}))
    q = provider()
    await q.embed(["a"])
    assert q.last_usage_tokens is None                                    # not reported => caller estimates and labels it


# ------------------------------------------------------------- usage APIs


async def test_usage_apis_summary_series_events_and_rbac(client, db_session, tid, as_tenant):
    await set_plan(db_session, tid, "free", overrides={"tool_calls": 10})
    async with db_session() as s:
        for i in range(9):
            await usage.record_usage(s, tid, "tool_calls", 1, key=f"api{i}")
        await s.commit()
    summ = (await client.get(f"{BASE}/usage/summary")).json()
    tc = next(r for r in summ["resources"] if r["resource"] == "tool_calls")
    assert summ["plan"]["key"] == "free" and tc["used"] == 9 and tc["limit"] == 10 and tc["remaining"] == 1
    assert tc["percent"] == 90.0 and tc["level"] == "critical" and tc["kind"] == "monthly"
    assert sorted(w["threshold"] for w in summ["warnings"]) == [80, 90]
    assert summ["sources"]["tool_calls"] == {"measured": 9.0}
    series = (await client.get(f"{BASE}/usage/series", params={"period": "day", "days": 7, "resource": "tool_calls"})).json()
    assert sum(p["quantity"] for p in series["points"]) == 9 and series["period"] == "day"
    month = (await client.get(f"{BASE}/usage/series", params={"period": "month", "days": 40})).json()
    assert sum(p["quantity"] for p in month["points"]) == 9
    ev = (await client.get(f"{BASE}/usage/events", params={"resourceType": "tool_calls", "limit": 5})).json()
    assert ev["total"] == 9 and len(ev["items"]) == 5
    assert (await client.get(f"{BASE}/usage/events", params={"resourceType": "nope"})).status_code == 422
    assert (await client.get(f"{BASE}/usage/series", params={"period": "week"})).status_code == 422
    assert (await client.get(f"{BASE}/usage/reservations")).json() == {"items": []}
    # counters cannot be written through the API
    for method in ("post", "put", "patch", "delete"):
        assert (await getattr(client, method)(f"{BASE}/usage/events")).status_code in (404, 405)
    # viewers may not read usage
    viewer, vrole = await add_member(db_session, tid, "viewer", "viewer@usage.example")
    as_tenant(tid, viewer, vrole)
    assert (await client.get(f"{BASE}/usage/summary")).status_code == 403
    assert (await client.get(f"{BASE}/plans")).status_code == 200      # but can see plan info (workspace:read)


async def test_usage_and_plans_are_tenant_isolated(client, db_session, tid, make_tenant, as_tenant):
    await set_plan(db_session, tid, "free", overrides={"agents": 1})
    async with db_session() as s:
        await usage.record_usage(s, tid, "tool_calls", 5, key="iso1")
        await quota.reserve(s, tid, "workflow_executions", 1, key="iso-res")
        await s.commit()
    t2, u2, r2 = await make_tenant("tenant-q2", "q2@example.com")
    as_tenant(t2, u2, r2)
    summ = (await client.get(f"{BASE}/usage/summary")).json()
    assert summ["plan"]["key"] == "enterprise"                                   # B's own (legacy) plan, not A's Free
    assert next(r for r in summ["resources"] if r["resource"] == "tool_calls")["used"] == 0
    assert (await client.get(f"{BASE}/usage/events")).json()["total"] == 0
    assert (await client.get(f"{BASE}/usage/reservations")).json()["items"] == []
    assert (await client.post(f"{BASE}/agents", json=agent_payload([]))).status_code == 201   # A's limit of 1 doesn't apply
    sub = (await client.get(f"{BASE}/subscription")).json()
    assert sub["current"]["limitOverrides"] == {} and sub["history"] == []
    # B changing its own plan never touches A
    await client.put(f"{BASE}/subscription", json={"planKey": "starter"})
    async with db_session() as s:
        from app.billing.plans import resolve_plan

        assert (await resolve_plan(s, tid)).plan_key == "free"


async def test_rls_on_billing_tables_for_the_app_role(client, db_session, tid, app_role_sessionmaker, make_tenant):
    from sqlalchemy import text

    await set_plan(db_session, tid, "free")
    async with db_session() as s:
        await usage.record_usage(s, tid, "tool_calls", 1, key="rls")
        await quota.reserve(s, tid, "workflow_executions", 1, key="rls-res")
        await s.commit()
    t2, _, _ = await make_tenant("tenant-rls2", "rls2@example.com")
    tables = ["workspace_subscriptions", "usage_events", "usage_rollups", "quota_reservations", "usage_warnings"]
    async with app_role_sessionmaker() as s:
        for t in tables:
            assert (await s.execute(text(f"SELECT count(*) FROM {t}"))).scalar_one() == 0
        await s.execute(text("SELECT set_config('app.current_tenant_id', :t, true)"), {"t": str(t2)})
        for t in tables:
            assert (await s.execute(text(f"SELECT count(*) FROM {t}"))).scalar_one() == 0
        with pytest.raises(Exception):  # cannot forge usage for another workspace
            await s.execute(text("INSERT INTO usage_events (id, tenant_id, resource_type, quantity, idempotency_key) "
                                 "VALUES (gen_random_uuid(), :t, 'tool_calls', 1, 'forged')"), {"t": str(tid)})
    async with app_role_sessionmaker() as s:
        await s.execute(text("SELECT set_config('app.current_tenant_id', :t, true)"), {"t": str(tid)})
        assert (await s.execute(text("SELECT count(*) FROM usage_events"))).scalar_one() == 1
        with pytest.raises(Exception, match="permission denied"):   # plan definitions are read-only for the app role
            await s.execute(text("UPDATE plans SET limits = '{}'"))


async def test_unsubscribed_legacy_workspace_is_not_blocked(client, db_session, tid):
    for i in range(6):
        assert (await client.post(f"{BASE}/agents", json=agent_payload([]))).status_code == 201
    summ = (await client.get(f"{BASE}/usage/summary")).json()
    assert summ["plan"]["key"] == "enterprise"
    assert next(r for r in summ["resources"] if r["resource"] == "agents")["limit"] is None


# ------------------------------------------------------------- triggers


async def test_scheduled_run_blocked_by_quota_is_recorded_not_crashed(client, db_session, tid):
    from datetime import timedelta

    from app.models.trigger import TriggerRun
    from app.services.trigger_scheduler import run_scheduler_tick
    from tests.trigger_helpers import basic_definition, create_trigger, create_workflow, patch_enqueue

    await set_plan(db_session, tid, "free", overrides={"workflow_executions": 1})
    wf = await create_workflow(client, basic_definition())
    run_at = datetime.now(UTC) + timedelta(hours=1)
    # one slot taken by a manual execution that is still queued
    await start(client, wf["id"], {})
    trig = await create_trigger(client, wf["id"], "schedule", "Once", {
        "scheduleType": "once", "runAt": run_at.isoformat(), "timezone": "UTC"})
    with patch_enqueue() as enqueue:
        res = await run_scheduler_tick(now=run_at + timedelta(seconds=20))
    assert res.fired == 0 and res.failed == 1               # reported as a failed run, the tick itself did not crash
    enqueue.assert_not_awaited()                            # nothing was queued
    async with db_session() as s:
        run = (await s.execute(select(TriggerRun).where(TriggerRun.trigger_id == uuid.UUID(trig["id"])))).scalar_one()
        assert run.status == "failed" and "limit" in run.error and run.execution_id is None
