"""AI Agent executor: calls a model directly or via managed Agent config.

Config:
    model (str, optional): defaults to the configured provider's default
        model (`settings.openai_default_model` / `settings.ollama_default_model`).
    system_prompt (str, optional): defaults to "".
    user_prompt (str, required): may reference state via `{{ path }}`
        placeholders, e.g. "Research {{ input.topic }}".

Provider is selected server-side via `settings.llm_provider`
(`LLM_PROVIDER` env var) -- not per-node -- so a node's config never
controls which credentials/network egress are used:

    - "openai" (default): calls the real OpenAI API. If `OPENAI_API_KEY`
      isn't configured, this raises a clear configuration error -- it
      never silently returns a fake/placeholder response.
    - "ollama": calls a local Ollama server via its OpenAI-compatible
      endpoint (`OLLAMA_BASE_URL`, default `http://localhost:11434/v1`).
      No real API key or network egress required; good for local dev
      without an OpenAI account.
"""

import uuid
from typing import Any

from langchain_core.messages import HumanMessage, SystemMessage
from langchain_openai import ChatOpenAI
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.billing import quota
from app.billing import usage as usage_lib
from app.billing.errors import QuotaError
from app.core.config import get_settings
from app.engine.node_executors.base import NodeExecutionContext, NodeExecutionError
from app.engine.registry import register
from app.engine.state import WorkflowExecutionState
from app.engine.template import render_template
from app.schemas.workflow import WorkflowNodeDefinition
from app.services.agent_execution import AgentExecutionError, execute_agent


def _provider_config(settings) -> tuple[str, str, str | None]:
    """Returns (api_key, default_model, base_url) for the configured
    provider, raising NodeExecutionError if misconfigured."""
    if settings.llm_provider == "ollama":
        return settings.ollama_api_key, settings.ollama_default_model, settings.ollama_base_url
    if settings.llm_provider == "openai":
        if not settings.openai_api_key:
            raise NodeExecutionError(
                "ai_agent node requires an OpenAI API key, but OPENAI_API_KEY "
                "is not configured on the server. Set OPENAI_API_KEY, or set "
                "LLM_PROVIDER=ollama to use a local Ollama server instead."
            )
        return settings.openai_api_key, settings.openai_default_model, None
    raise NodeExecutionError(f"Unsupported LLM_PROVIDER '{settings.llm_provider}'")


@register("ai_agent")
async def execute_ai_agent(
    state: WorkflowExecutionState,
    node: WorkflowNodeDefinition,
    context: NodeExecutionContext,
) -> dict[str, Any]:
    config = node.config

    if config.get("agent_id"):
        return await _execute_managed_agent(state, node, context)

    settings = get_settings()
    api_key, default_model, base_url = _provider_config(settings)

    user_prompt_template = config.get("user_prompt")
    if not user_prompt_template or not isinstance(user_prompt_template, str):
        raise NodeExecutionError(
            "ai_agent node config requires a non-empty string 'user_prompt'"
        )
    system_prompt = config.get("system_prompt") or ""
    model_name = config.get("model") or default_model

    rendered_prompt = render_template(user_prompt_template, state)
    messages = []
    if system_prompt:
        messages.append(SystemMessage(content=render_template(system_prompt, state)))
    messages.append(HumanMessage(content=rendered_prompt))

    db = context.db_session
    tenant_uuid = uuid.UUID(context.tenant_id)
    if db is not None:
        try:
            await quota.check_remaining(db, tenant_uuid, "llm_tokens", 1)
        except QuotaError as exc:
            raise NodeExecutionError(f"Quota: {exc.message}") from exc

    try:
        llm = ChatOpenAI(
            model=model_name,
            api_key=api_key,
            base_url=base_url,
            timeout=settings.ai_agent_timeout_seconds,
        )
        response = await llm.ainvoke(messages)
    except NodeExecutionError:
        raise
    except Exception as exc:
        # Never leak the API key or raw provider payloads; just the
        # error type/message, which LangChain already sanitizes of
        # credentials.
        raise NodeExecutionError(f"AI provider error: {exc}") from exc

    if db is not None:
        # Meter this model call: provider-reported tokens when present, otherwise a labelled estimate.
        um = getattr(response, "usage_metadata", None) or {}
        reported = isinstance(um.get("input_tokens"), int) or isinstance(um.get("output_tokens"), int)
        in_t = int(um.get("input_tokens") or 0) if reported else usage_lib.estimate_tokens(
            *(m.content for m in messages if isinstance(m.content, str)))
        out_t = int(um.get("output_tokens") or 0) if reported else usage_lib.estimate_tokens(str(response.content))
        base = f"inline:{context.execution_id}:{node.id}:{int(state.get('attempt') or 0)}"
        common = {"source": "provider" if reported else "estimated", "unit": "tokens", "resource_id": node.id,
                  "execution_id": uuid.UUID(context.execution_id) if context.execution_id else None,
                  "metadata": {"model": model_name, "mode": "inline"}}
        await usage_lib.record_usage(db, tenant_uuid, "llm_input_tokens", in_t, key=base + ":in", **common)
        await usage_lib.record_usage(db, tenant_uuid, "llm_output_tokens", out_t, key=base + ":out",
                                     cost_usd=usage_lib.llm_cost_usd(in_t, out_t), **common)

    return {"response": response.content, "model": model_name}


async def _execute_managed_agent(
    state: WorkflowExecutionState,
    node: WorkflowNodeDefinition,
    context: NodeExecutionContext,
) -> dict[str, Any]:
    config = node.config

    agent_id_raw = config.get("agent_id")
    if not isinstance(agent_id_raw, str) or not agent_id_raw.strip():
        raise NodeExecutionError("ai_agent managed mode requires non-empty string 'agent_id'")

    try:
        agent_id = uuid.UUID(agent_id_raw)
    except ValueError as exc:
        raise NodeExecutionError("ai_agent managed mode has invalid 'agent_id' UUID") from exc

    version_number = config.get("agent_version_number")
    if version_number is not None and not isinstance(version_number, int):
        raise NodeExecutionError("'agent_version_number' must be an integer when provided")

    input_payload = {"input": state.get("input", {}), "node_outputs": state.get("node_outputs", {})}

    workflow_execution_id: uuid.UUID | None = None
    execution_id_raw = context.execution_id
    if execution_id_raw:
        try:
            workflow_execution_id = uuid.UUID(execution_id_raw)
        except ValueError:
            workflow_execution_id = None

    tenant_id = uuid.UUID(context.tenant_id)
    user_id = uuid.UUID(str(state.get("user_id") or "00000000-0000-0000-0000-000000000000"))

    db = context.db_session
    if db is None:
        raise NodeExecutionError(
            "Managed agent execution requires a workflow-bound database session"
        )

    await db.execute(
        text("SELECT set_config('app.current_tenant_id', :tenant_id, true)"),
        {"tenant_id": str(tenant_id)},
    )
    try:
        execution = await execute_agent(
            db,
            tenant_id=tenant_id,
            user_id=user_id,
            agent_id=agent_id,
            input_payload=input_payload,
            version_number=version_number,
            workflow_execution_id=workflow_execution_id,
            node_id=node.id,
            attempt=int(state.get("attempt") or 0),
        )
    except AgentExecutionError as exc:
        raise NodeExecutionError(str(exc)) from exc
    except QuotaError as exc:
        raise NodeExecutionError(f"Quota: {exc.message}") from exc

    output = execution.output_payload or {}
    return {
        "response": output.get("response", ""),
        "model": output.get("model"),
        "provider": output.get("provider"),
        "agent_execution_id": str(execution.id),
        "agent_id": str(execution.agent_id),
        "agent_version_id": str(execution.agent_version_id),
        **{k: output[k] for k in ("citations", "unverifiedCitations", "retrievedSources", "grounded",
                                  "knowledgeSearched") if k in output},
    }
