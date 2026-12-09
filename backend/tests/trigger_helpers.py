from __future__ import annotations

import time
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, patch

from app.services.webhook_security import compute_signature

BASE = "/api/v1"


def basic_definition(extra_nodes: list[dict] | None = None) -> dict:
    return {
        "schemaVersion": 1,
        "nodes": [
            {
                "id": "trigger_1",
                "type": "manual_trigger",
                "name": "Start",
                "position": {"x": 0, "y": 0},
                "config": {},
            },
            {
                "id": "output_1",
                "type": "output",
                "name": "Out",
                "position": {"x": 1, "y": 0},
                "config": {"output_key": "result", "value": "ok"},
            },
            *(extra_nodes or []),
        ],
        "edges": [{"id": "e1", "source": "trigger_1", "target": "output_1"}],
        "variables": {},
    }


def schedule_node(node_id="sched_1", **config) -> dict:
    cfg = {"scheduleType": "cron", "cronExpression": "0 9 * * *", "timezone": "UTC", "enabled": True}
    cfg.update(config)
    return {
        "id": node_id,
        "type": "schedule_trigger",
        "name": "Daily",
        "position": {"x": 0, "y": 2},
        "config": cfg,
    }


def webhook_node(node_id="hook_1", **config) -> dict:
    cfg = {"allowedMethods": ["POST"], "authMode": "signature", "enabled": True}
    cfg.update(config)
    return {
        "id": node_id,
        "type": "webhook_trigger",
        "name": "Hook",
        "position": {"x": 0, "y": 3},
        "config": cfg,
    }


async def create_workflow(client, definition: dict | None = None, *, publish=True, name="Trig WF") -> dict:
    created = (await client.post(f"{BASE}/workflows", json={"name": name})).json()
    if definition is not None:
        r = await client.put(
            f"{BASE}/workflows/{created['id']}/definition", json={"definition": definition}
        )
        assert r.status_code == 200, r.text
    if publish:
        r = await client.post(f"{BASE}/workflows/{created['id']}/publish")
        assert r.status_code == 200, r.text
    return created


async def create_trigger(client, workflow_id, type_, name, config, expect=201) -> dict:
    r = await client.post(
        f"{BASE}/triggers",
        json={"workflowId": workflow_id, "type": type_, "name": name, "config": config},
    )
    assert r.status_code == expect, r.text
    return r.json()


def future_iso(hours: float = 1) -> str:
    return (datetime.now(UTC) + timedelta(hours=hours)).isoformat()


def signed_headers(secret: str, body: bytes, *, ts: int | None = None, extra=None) -> dict:
    ts_str = str(ts if ts is not None else int(time.time()))
    headers = {
        "X-AgentSphere-Timestamp": ts_str,
        "X-AgentSphere-Signature": compute_signature(secret, ts_str, body),
        "Content-Type": "application/json",
    }
    headers.update(extra or {})
    return headers


def patch_enqueue():
    return patch("app.services.trigger_dispatch.enqueue_workflow_execution_job", new=AsyncMock())
