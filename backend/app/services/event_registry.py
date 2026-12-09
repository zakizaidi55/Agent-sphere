"""Event registry: the extension point for event-driven triggers.

Each event type has a pydantic payload schema and a set of payload
fields a trigger may filter on. Future integrations (Milestone 12) add
their own events by calling `register_event(...)` at import time — no
dispatcher changes needed.

Registered here: the five internal events required by Milestone 10.
Emitters exist today for workflow/agent execution events; approval and
knowledge-base emitters arrive with Milestones 11 and 13 (the event
types are registered and dispatchable now).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from pydantic import BaseModel, ConfigDict


class EventPayload(BaseModel):
    model_config = ConfigDict(extra="allow")


class WorkflowExecutionEventPayload(EventPayload):
    execution_id: str
    workflow_id: str
    workflow_name: str | None = None
    status: str
    error_message: str | None = None
    output: dict[str, Any] | None = None


class AgentExecutionCompletedPayload(EventPayload):
    agent_execution_id: str
    agent_id: str
    status: str = "completed"
    workflow_execution_id: str | None = None
    output: dict[str, Any] | None = None


class ApprovalCompletedPayload(EventPayload):
    approval_id: str
    decision: str
    workflow_id: str | None = None
    execution_id: str | None = None


class KnowledgeBaseProcessingCompletedPayload(EventPayload):
    knowledge_base_id: str
    document_id: str | None = None
    status: str = "completed"


@dataclass(frozen=True)
class EventDefinition:
    type: str
    description: str
    payload_model: type[EventPayload]
    filterable_fields: frozenset[str] = field(default_factory=frozenset)
    source: str = "internal"

    def json_schema(self) -> dict[str, Any]:
        return self.payload_model.model_json_schema()


_REGISTRY: dict[str, EventDefinition] = {}


def register_event(definition: EventDefinition) -> None:
    if definition.type in _REGISTRY:
        raise ValueError(f"Event type '{definition.type}' is already registered")
    _REGISTRY[definition.type] = definition


def get_event_definition(event_type: str | None) -> EventDefinition | None:
    return _REGISTRY.get(event_type or "")


def list_event_definitions() -> list[EventDefinition]:
    return sorted(_REGISTRY.values(), key=lambda d: d.type)


class EventValidationError(ValueError):
    pass


def validate_event_payload(event_type: str, payload: dict[str, Any]) -> dict[str, Any]:
    definition = get_event_definition(event_type)
    if definition is None:
        raise EventValidationError(f"Unknown event type '{event_type}'")
    try:
        return definition.payload_model.model_validate(payload).model_dump(mode="json")
    except Exception as exc:
        raise EventValidationError(f"Invalid payload for '{event_type}': {exc}") from exc


WORKFLOW_COMPLETED = "workflow.execution.completed"
WORKFLOW_FAILED = "workflow.execution.failed"
AGENT_COMPLETED = "agent.execution.completed"
APPROVAL_COMPLETED = "approval.completed"
KNOWLEDGE_BASE_COMPLETED = "knowledge_base.processing.completed"

register_event(
    EventDefinition(
        WORKFLOW_COMPLETED,
        "A workflow execution finished successfully",
        WorkflowExecutionEventPayload,
        frozenset({"workflow_id"}),
    )
)
register_event(
    EventDefinition(
        WORKFLOW_FAILED,
        "A workflow execution failed permanently (retries exhausted or not retryable)",
        WorkflowExecutionEventPayload,
        frozenset({"workflow_id"}),
    )
)
register_event(
    EventDefinition(
        AGENT_COMPLETED,
        "An AI agent execution completed",
        AgentExecutionCompletedPayload,
        frozenset({"agent_id"}),
    )
)
register_event(
    EventDefinition(
        APPROVAL_COMPLETED,
        "A human approval request was decided (emitter ships with Milestone 11)",
        ApprovalCompletedPayload,
        frozenset({"decision", "workflow_id"}),
    )
)
register_event(
    EventDefinition(
        KNOWLEDGE_BASE_COMPLETED,
        "Knowledge-base document processing finished (emitter ships with Milestone 13)",
        KnowledgeBaseProcessingCompletedPayload,
        frozenset({"knowledge_base_id"}),
    )
)
