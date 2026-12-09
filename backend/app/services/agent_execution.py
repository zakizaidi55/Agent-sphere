from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime
from time import perf_counter
from typing import Any

from langgraph.errors import GraphBubbleUp
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models.agent import (
    Agent,
    AgentExecution,
    AgentExecutionStatus,
    AgentStatus,
    AgentVersion,
)
from app.billing import quota
from app.billing import usage as usage_lib
from app.billing.errors import QuotaError
from app.core.config import get_settings
from app.services.tool_runtime import AgentToolBinding, CallContext, binding_from_row
from app.services.model_providers import (
    AgentProviderRequest,
    ModelProviderError,
    ProviderValidationError,
    get_provider,
)


class AgentExecutionError(Exception):
    def __init__(self, message: str, *, status_code: int = 400) -> None:
        super().__init__(message)
        self.status_code = status_code


MAX_AGENT_PAYLOAD_BYTES = 100_000


def _json_schema_validate(payload: dict[str, Any], schema: dict[str, Any], label: str) -> None:
    if not schema:
        return
    required = schema.get("required", [])
    if isinstance(required, list):
        missing = [key for key in required if key not in payload]
        if missing:
            raise AgentExecutionError(f"{label} missing required fields: {missing}")


def _payload_size_guard(payload: dict[str, Any]) -> None:
    if len(json.dumps(payload).encode("utf-8")) > MAX_AGENT_PAYLOAD_BYTES:
        raise AgentExecutionError(
            f"input payload exceeds maximum allowed size of {MAX_AGENT_PAYLOAD_BYTES} bytes"
        )


async def _commit(db: AsyncSession, tenant_id: uuid.UUID) -> None:
    """Commit and re-apply the (transaction-local) tenant context so reads
    after the commit still work under the RLS-enforced app role."""
    await db.commit()
    await db.execute(text("SELECT set_config('app.current_tenant_id', :t, true)"), {"t": str(tenant_id)})


async def get_owned_agent(
    db: AsyncSession, tenant_id: uuid.UUID, agent_id: uuid.UUID
) -> Agent | None:
    result = await db.execute(
        select(Agent)
        .options(
            selectinload(Agent.versions).selectinload(AgentVersion.tools),
            selectinload(Agent.versions).selectinload(AgentVersion.knowledge_bases),
        )
        .where(Agent.id == agent_id, Agent.tenant_id == tenant_id)
    )
    return result.scalar_one_or_none()


def resolve_agent_version(agent: Agent, version_number: int | None) -> AgentVersion:
    versions = sorted(agent.versions, key=lambda version: version.version_number)
    if not versions:
        raise AgentExecutionError("Agent has no versions", status_code=409)

    if version_number is None:
        if agent.published_version_number is None:
            raise AgentExecutionError(
                "Agent has no published version to execute", status_code=409
            )
        selected = next(
            (
                version
                for version in versions
                if version.version_number == agent.published_version_number
                and version.status == AgentStatus.published
            ),
            None,
        )
        if selected is None:
            raise AgentExecutionError(
                "Published agent version record is missing or inconsistent", status_code=409
            )
        return selected

    selected = next(
        (version for version in versions if version.version_number == version_number), None
    )
    if selected is None:
        raise AgentExecutionError("Agent version not found", status_code=404)
    return selected


async def _meter_llm(db, tenant_id, execution_id, user_id, workflow_execution_id, request, response) -> None:
    """Reconcile the token reservation with what was really consumed. Provider-reported numbers are
    stored as `provider`; if the provider reported nothing the amount is a labelled `estimated` value."""
    tu = response.token_usage or {}
    in_t, out_t = tu.get("input_tokens"), tu.get("output_tokens")
    if in_t is None and out_t is None:
        source = "estimated"
        in_t = usage_lib.estimate_tokens(request.system_prompt, request.user_prompt)
        out_t = usage_lib.estimate_tokens(response.output_text)
    else:
        source = "provider"
        in_t, out_t = int(in_t or 0), int(out_t or 0)
    meta = {"model": response.model, "provider": response.provider}
    common = {"source": source, "unit": "tokens", "execution_id": workflow_execution_id, "user_id": user_id,
              "resource_id": str(execution_id), "metadata": meta}
    await quota.commit_reservation(db, tenant_id, f"llm:{execution_id}", events=[
        {"resource_type": "llm_input_tokens", "quantity": in_t, **common},
        {"resource_type": "llm_output_tokens", "quantity": out_t, "cost_usd": usage_lib.llm_cost_usd(in_t, out_t),
         **common},
    ])


async def _knowledge_grounding(
    db: AsyncSession, tenant_id: uuid.UUID, agent_execution_id: uuid.UUID, answer: str
) -> dict[str, Any]:
    """Citations are built from what retrieval really returned in this run."""
    from app.kb.citations import build_citations
    from app.models.integration import ToolExecution

    rows = (await db.execute(
        select(ToolExecution).where(
            ToolExecution.tenant_id == tenant_id, ToolExecution.agent_execution_id == agent_execution_id,
            ToolExecution.tool_key == "knowledge.search", ToolExecution.status == "succeeded",
        ).order_by(ToolExecution.step_index)
    )).scalars().all()
    retrieved: list[dict[str, Any]] = []
    for row in rows:
        result = (row.output_meta or {}).get("result") or {}
        retrieved.extend(result.get("results") or [])
    info = build_citations(answer, retrieved)
    info["knowledgeSearched"] = bool(rows)
    return info


async def execute_agent(
    db: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
    agent_id: uuid.UUID,
    input_payload: dict[str, Any],
    version_number: int | None = None,
    workflow_execution_id: uuid.UUID | None = None,
    node_id: str | None = None,
    attempt: int = 0,
) -> AgentExecution:
    _payload_size_guard(input_payload)

    agent = await get_owned_agent(db, tenant_id, agent_id)
    if agent is None:
        raise AgentExecutionError("Agent not found", status_code=404)

    version = resolve_agent_version(agent, version_number)

    _json_schema_validate(input_payload, version.input_schema or {}, "input")

    # Resume a run that paused for a tool-call approval (same workflow node).
    execution: AgentExecution | None = None
    if workflow_execution_id and node_id:
        execution = (
            await db.execute(
                select(AgentExecution).where(
                    AgentExecution.tenant_id == tenant_id,
                    AgentExecution.execution_id == workflow_execution_id,
                    AgentExecution.node_id == node_id,
                    AgentExecution.status == AgentExecutionStatus.running,
                    AgentExecution.transcript.is_not(None),
                ).order_by(AgentExecution.created_at.desc()).limit(1)
            )
        ).scalar_one_or_none()
    if execution is None:
        execution = AgentExecution(
            tenant_id=tenant_id,
            agent_id=agent.id,
            agent_version_id=version.id,
            execution_id=workflow_execution_id,
            node_id=node_id,
            status=AgentExecutionStatus.running,
            input_payload=input_payload,
            token_usage={},
        )
        db.add(execution)
        await db.flush()

    user_prompt_template = (version.configuration or {}).get("user_prompt")
    if not isinstance(user_prompt_template, str) or not user_prompt_template.strip():
        execution.status = AgentExecutionStatus.failed
        execution.transcript = None
        execution.error_message = "Agent version configuration requires non-empty 'user_prompt'"
        await db.flush()
        await _commit(db, tenant_id)
        raise AgentExecutionError(execution.error_message, status_code=422)

    kb_assignments = [
        {"id": str(kb.knowledge_base_id), "config": kb.retrieval_configuration or {}}
        for kb in version.knowledge_bases
    ]
    system_prompt = version.system_prompt or ""
    if kb_assignments:
        from app.kb.grounding import GROUNDING_PROMPT

        system_prompt += GROUNDING_PROMPT

    request = AgentProviderRequest(
        model=version.model_name,
        system_prompt=system_prompt,
        user_prompt=user_prompt_template.format_map({"input": input_payload}),
        temperature=float(version.temperature),
        max_tokens=version.max_tokens,
        timeout_seconds=version.timeout,
        input_payload=input_payload,
        metadata={"agent_id": str(agent.id), "agent_version": version.version_number},
    )

    started = perf_counter()
    try:
        # --- plan enforcement (server side, before any model/tool work starts) ---
        # 1) reserve the expected LLM output allowance, 2) count the agent execution. A rejection
        # at either step counts nothing; resumes of a paused run reuse the same idempotency keys.
        await quota.reserve(db, tenant_id, "llm_tokens", request.max_tokens, key=f"llm:{execution.id}",
                            resource_id=str(execution.id))
        await quota.consume(db, tenant_id, "agent_executions", 1, key=f"agentexec:{execution.id}",
                            resource_id=str(execution.id), execution_id=workflow_execution_id, user_id=user_id,
                            metadata={"agent_id": str(agent.id), "version": version.version_number})
        bindings = {
            row.tool_key: binding_from_row(row)
            for row in version.tools
            if row.tool_key and binding_from_row(row).enabled
        }
        if kb_assignments:
            # Retrieval is a first-class capability of agents with knowledge bases:
            # read-only, no connection, kb list fixed server-side from the version.
            bindings["knowledge.search"] = AgentToolBinding(
                tool_key="knowledge.search", access="read_only",
                settings={"knowledgeBases": kb_assignments},
            )
        if bindings:
            # Tool-calling agent: tool_executions FK to this row, so commit it first.
            await _commit(db, tenant_id)
            from app.services.agent_tool_loop import run_tool_loop

            cc = CallContext(
                tenant_id=tenant_id,
                user_id=user_id,
                agent_id=agent.id,
                agent_execution_id=execution.id,
                workflow_execution_id=workflow_execution_id,
                node_id=node_id,
                attempt=attempt,
                bindings=bindings,
                can_pause=bool(workflow_execution_id and node_id),
            )
            max_calls = min(
                int((version.configuration or {}).get("maxToolCalls") or get_settings().tool_max_calls_per_agent_run),
                get_settings().tool_hard_max_calls_per_agent_run,
            )
            provider_response = await run_tool_loop(
                db, execution=execution, request=request, cc=cc, max_calls=max_calls,
                auto_retrieve=bool(kb_assignments) and (version.configuration or {}).get("autoRetrieve", True) is not False,
            )
        else:
            provider = get_provider(version.model_provider)
            try:
                provider_response = await provider.invoke(request)
            except Exception as exc:  # noqa: BLE001
                raise ModelProviderError(str(exc)) from exc

        output = {
            "response": provider_response.output_text,
            "model": provider_response.model,
            "provider": provider_response.provider,
            "raw": provider_response.raw_output,
        }
        if kb_assignments:
            output.update(await _knowledge_grounding(db, tenant_id, execution.id, provider_response.output_text))
        _json_schema_validate(output, version.output_schema or {}, "output")
        await _meter_llm(db, tenant_id, execution.id, user_id, workflow_execution_id, request, provider_response)

        execution.output_payload = output
        execution.token_usage = provider_response.token_usage
        execution.status = AgentExecutionStatus.completed
        execution.transcript = None
        execution.duration_ms = int((perf_counter() - started) * 1000)
        await db.flush()
        await _commit(db, tenant_id)
        await db.refresh(execution)
        # Best effort and isolated: never fails the agent run.
        from app.services.event_dispatch import emit_agent_completed_event

        await emit_agent_completed_event(execution)
        return execution
    except GraphBubbleUp:
        # Paused for a tool-call approval: not a failure; state is persisted.
        raise
    except (ProviderValidationError, ModelProviderError) as exc:
        await quota.release_reservation(db, tenant_id, f"llm:{execution.id}")
        execution.status = AgentExecutionStatus.failed
        execution.transcript = None
        execution.error_message = str(exc)
        execution.duration_ms = int((perf_counter() - started) * 1000)
        await db.flush()
        await _commit(db, tenant_id)
        raise AgentExecutionError(str(exc), status_code=502) from exc
    except AgentExecutionError as exc:
        await quota.release_reservation(db, tenant_id, f"llm:{execution.id}")
        execution.status = AgentExecutionStatus.failed
        execution.transcript = None
        execution.error_message = str(exc)
        execution.duration_ms = int((perf_counter() - started) * 1000)
        await db.flush()
        await _commit(db, tenant_id)
        raise
    except KeyError as exc:
        await quota.release_reservation(db, tenant_id, f"llm:{execution.id}")
        message = f"user_prompt template references unknown key: {exc}"
        execution.status = AgentExecutionStatus.failed
        execution.transcript = None
        execution.error_message = message
        execution.duration_ms = int((perf_counter() - started) * 1000)
        await db.flush()
        await _commit(db, tenant_id)
        raise AgentExecutionError(message, status_code=422) from exc
    except QuotaError as exc:
        # Policy rejection (not a technical failure): nothing was counted, the reservation is released.
        await quota.release_reservation(db, tenant_id, f"llm:{execution.id}")
        execution.status = AgentExecutionStatus.failed
        execution.transcript = None
        execution.error_message = f"Quota: {exc.message}"
        await db.flush()
        await _commit(db, tenant_id)
        raise
    except Exception as exc:  # noqa: BLE001
        await quota.release_reservation(db, tenant_id, f"llm:{execution.id}")
        message = f"Unexpected agent execution error: {exc}"
        execution.status = AgentExecutionStatus.failed
        execution.transcript = None
        execution.error_message = message
        execution.duration_ms = int((perf_counter() - started) * 1000)
        await db.flush()
        await _commit(db, tenant_id)
        raise AgentExecutionError(message, status_code=500) from exc


async def list_agent_executions(
    db: AsyncSession, *, tenant_id: uuid.UUID, agent_id: uuid.UUID
) -> list[AgentExecution]:
    result = await db.execute(
        select(AgentExecution)
        .where(
            AgentExecution.tenant_id == tenant_id,
            AgentExecution.agent_id == agent_id,
        )
        .order_by(AgentExecution.created_at.desc())
    )
    return result.scalars().all()
