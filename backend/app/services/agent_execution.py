from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime
from time import perf_counter
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models.agent import (
    Agent,
    AgentExecution,
    AgentExecutionStatus,
    AgentStatus,
    AgentVersion,
)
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


async def execute_agent(
    db: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
    agent_id: uuid.UUID,
    input_payload: dict[str, Any],
    version_number: int | None = None,
    workflow_execution_id: uuid.UUID | None = None,
) -> AgentExecution:
    _payload_size_guard(input_payload)

    agent = await get_owned_agent(db, tenant_id, agent_id)
    if agent is None:
        raise AgentExecutionError("Agent not found", status_code=404)

    version = resolve_agent_version(agent, version_number)

    _json_schema_validate(input_payload, version.input_schema or {}, "input")

    execution = AgentExecution(
        tenant_id=tenant_id,
        agent_id=agent.id,
        agent_version_id=version.id,
        execution_id=workflow_execution_id,
        status=AgentExecutionStatus.running,
        input_payload=input_payload,
        token_usage={},
    )
    db.add(execution)
    await db.flush()

    user_prompt_template = (version.configuration or {}).get("user_prompt")
    if not isinstance(user_prompt_template, str) or not user_prompt_template.strip():
        execution.status = AgentExecutionStatus.failed
        execution.error_message = "Agent version configuration requires non-empty 'user_prompt'"
        await db.flush()
        await db.commit()
        raise AgentExecutionError(execution.error_message, status_code=422)

    request = AgentProviderRequest(
        model=version.model_name,
        system_prompt=version.system_prompt or "",
        user_prompt=user_prompt_template.format_map({"input": input_payload}),
        temperature=float(version.temperature),
        max_tokens=version.max_tokens,
        timeout_seconds=version.timeout,
        input_payload=input_payload,
        metadata={"agent_id": str(agent.id), "agent_version": version.version_number},
    )

    started = perf_counter()
    try:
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
        _json_schema_validate(output, version.output_schema or {}, "output")

        execution.output_payload = output
        execution.token_usage = provider_response.token_usage
        execution.status = AgentExecutionStatus.completed
        execution.duration_ms = int((perf_counter() - started) * 1000)
        await db.flush()
        await db.commit()
        await db.refresh(execution)
        return execution
    except (ProviderValidationError, ModelProviderError) as exc:
        execution.status = AgentExecutionStatus.failed
        execution.error_message = str(exc)
        execution.duration_ms = int((perf_counter() - started) * 1000)
        await db.flush()
        await db.commit()
        raise AgentExecutionError(str(exc), status_code=502) from exc
    except AgentExecutionError as exc:
        execution.status = AgentExecutionStatus.failed
        execution.error_message = str(exc)
        execution.duration_ms = int((perf_counter() - started) * 1000)
        await db.flush()
        await db.commit()
        raise
    except KeyError as exc:
        message = f"user_prompt template references unknown key: {exc}"
        execution.status = AgentExecutionStatus.failed
        execution.error_message = message
        execution.duration_ms = int((perf_counter() - started) * 1000)
        await db.flush()
        await db.commit()
        raise AgentExecutionError(message, status_code=422) from exc
    except Exception as exc:  # noqa: BLE001
        message = f"Unexpected agent execution error: {exc}"
        execution.status = AgentExecutionStatus.failed
        execution.error_message = message
        execution.duration_ms = int((perf_counter() - started) * 1000)
        await db.flush()
        await db.commit()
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
