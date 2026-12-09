"""Internal event dispatch: event -> matching event triggers -> executions.

Safety properties:
* payloads are validated against the registry schema;
* the tenant is taken from the emitting execution/agent row, never from
  the payload, and only that tenant's triggers are considered;
* idempotent per (trigger, event id) via `trigger_runs`;
* recursion guard: executions started by event triggers carry the chain
  of workflow ids that led to them. A trigger whose workflow is already
  in the chain (including the emitting workflow itself) is skipped as
  ``skipped_loop``, and the chain length is capped by
  ``EVENT_TRIGGER_MAX_DEPTH``;
* emitters call `safe_dispatch_event`, which never raises — event
  delivery problems must not fail the thing that emitted the event.
"""

from __future__ import annotations

import logging
import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select

from app.core.config import get_settings
from app.core.database import AsyncSessionLocal
from app.models.trigger import TriggerRunStatus, TriggerState, TriggerType, WorkflowTrigger
from app.models.workflow import WorkflowExecution
from app.services.event_registry import (
    AGENT_COMPLETED,
    WORKFLOW_COMPLETED,
    WORKFLOW_FAILED,
    get_event_definition,
    validate_event_payload,
)
from app.services.trigger_dispatch import (
    FireResult,
    enqueue_trigger_execution,
    fire_trigger,
    set_tenant_context,
)

LOGGER = logging.getLogger("agentsphere.events")


def _matches(filters: dict[str, Any], payload: dict[str, Any]) -> bool:
    return all(str(payload.get(k)) == str(v) for k, v in filters.items())


async def dispatch_event(
    *,
    tenant_id: uuid.UUID,
    event_type: str,
    payload: dict[str, Any],
    event_id: str,
    source_execution_id: uuid.UUID | None = None,
    session_factory=None,
) -> list[FireResult]:
    settings = get_settings()
    definition = get_event_definition(event_type)
    if definition is None:
        raise ValueError(f"Unknown event type '{event_type}'")
    clean_payload = validate_event_payload(event_type, payload)
    factory = session_factory or AsyncSessionLocal
    results: list[FireResult] = []
    to_enqueue = []

    async with factory() as session:
        await set_tenant_context(session, tenant_id)

        chain: list[str] = []
        depth = 0
        source_workflow_id: str | None = None
        if source_execution_id is not None:
            source = (
                await session.execute(
                    select(WorkflowExecution).where(
                        WorkflowExecution.id == source_execution_id,
                        WorkflowExecution.tenant_id == tenant_id,
                    )
                )
            ).scalar_one_or_none()
            if source is not None:
                source_workflow_id = str(source.workflow_id)
                meta = (source.metadata_json or {}).get("trigger") or {}
                chain = list(meta.get("chain") or [])
                depth = int(meta.get("depth") or 0)
        if source_workflow_id and source_workflow_id not in chain:
            chain.append(source_workflow_id)

        triggers = (
            await session.execute(
                select(WorkflowTrigger).where(
                    WorkflowTrigger.tenant_id == tenant_id,
                    WorkflowTrigger.trigger_type == TriggerType.event.value,
                    WorkflowTrigger.state == TriggerState.active.value,
                    WorkflowTrigger.config["eventType"].astext == event_type,
                )
            )
        ).scalars().all()

        occurred_at = datetime.now(UTC).isoformat()
        for trigger in triggers:
            if not _matches(trigger.config.get("filters") or {}, clean_payload):
                continue
            key = f"evt:{event_id}"
            looped = str(trigger.workflow_id) in chain or depth + 1 > settings.event_trigger_max_depth
            if looped:
                results.append(
                    await fire_trigger(
                        session,
                        trigger,
                        idempotency_key=key,
                        input_data={},
                        force_status=TriggerRunStatus.skipped_loop,
                        detail={"event_type": event_type, "chain": chain, "depth": depth},
                    )
                )
                continue
            fired = await fire_trigger(
                session,
                trigger,
                idempotency_key=key,
                input_data={
                    "event": {
                        "id": event_id,
                        "type": event_type,
                        "occurredAt": occurred_at,
                        "payload": clean_payload,
                    }
                },
                context={
                    "event_type": event_type,
                    "event_id": event_id,
                    "chain": chain,
                    "depth": depth + 1,
                },
            )
            results.append(fired)
            if fired.execution is not None:
                to_enqueue.append(fired.execution)
        await session.commit()

    for execution in to_enqueue:
        await enqueue_trigger_execution(execution)
    return results


async def safe_dispatch_event(**kwargs: Any) -> list[FireResult]:
    try:
        return await dispatch_event(**kwargs)
    except Exception:  # noqa: BLE001
        LOGGER.exception("event dispatch failed for %s", kwargs.get("event_type"))
        return []


async def emit_workflow_terminal_event(
    execution: WorkflowExecution, *, failed: bool, session_factory=None
) -> None:
    """Called by the worker once an execution reaches a terminal state
    that will not be retried."""
    event_type = WORKFLOW_FAILED if failed else WORKFLOW_COMPLETED
    await safe_dispatch_event(
        tenant_id=execution.tenant_id,
        event_type=event_type,
        event_id=f"{event_type}:{execution.id}",
        source_execution_id=execution.id,
        session_factory=session_factory,
        payload={
            "execution_id": str(execution.id),
            "workflow_id": str(execution.workflow_id),
            "status": execution.status.value,
            "error_message": execution.error_message,
            "output": execution.output_data if not failed else None,
        },
    )


async def emit_agent_completed_event(agent_execution, *, session_factory=None) -> None:
    await safe_dispatch_event(
        tenant_id=agent_execution.tenant_id,
        event_type=AGENT_COMPLETED,
        event_id=f"{AGENT_COMPLETED}:{agent_execution.id}",
        source_execution_id=agent_execution.execution_id,
        session_factory=session_factory,
        payload={
            "agent_execution_id": str(agent_execution.id),
            "agent_id": str(agent_execution.agent_id),
            "workflow_execution_id": (
                str(agent_execution.execution_id) if agent_execution.execution_id else None
            ),
            "output": agent_execution.output_payload,
        },
    )
