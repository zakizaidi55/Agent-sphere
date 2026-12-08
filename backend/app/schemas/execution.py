from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class ExecutionCreate(BaseModel):
    input_data: dict[str, Any] = Field(default_factory=dict)
    idempotency_key: str | None = Field(default=None, min_length=1, max_length=128)
    timeout_seconds: int | None = Field(default=None, ge=1, le=3600)


class NodeExecutionRead(BaseModel):
    model_config = ConfigDict(from_attributes=True, populate_by_name=True)

    id: UUID
    nodeId: str = Field(validation_alias="node_id")
    nodeType: str = Field(validation_alias="node_type")
    status: str
    inputData: dict[str, Any] | None = Field(default=None, validation_alias="input_data")
    outputData: dict[str, Any] | None = Field(default=None, validation_alias="output_data")
    errorMessage: str | None = Field(default=None, validation_alias="error_message")
    startedAt: datetime | None = Field(default=None, validation_alias="started_at")
    completedAt: datetime | None = Field(default=None, validation_alias="completed_at")
    durationMs: int | None = Field(default=None, validation_alias="duration_ms")
    createdAt: datetime = Field(validation_alias="created_at")


class WorkflowExecutionSummary(BaseModel):
    model_config = ConfigDict(from_attributes=True, populate_by_name=True)

    id: UUID
    workflowId: UUID = Field(validation_alias="workflow_id")
    workflowVersionId: UUID = Field(validation_alias="workflow_version_id")
    status: str
    queueJobId: str | None = Field(default=None, validation_alias="queue_job_id")
    retryCount: int = Field(validation_alias="retry_count")
    maxRetries: int = Field(validation_alias="max_retries")
    timeoutSeconds: int | None = Field(default=None, validation_alias="timeout_seconds")
    cancelRequestedAt: datetime | None = Field(
        default=None, validation_alias="cancel_requested_at"
    )
    startedAt: datetime | None = Field(default=None, validation_alias="started_at")
    completedAt: datetime | None = Field(default=None, validation_alias="completed_at")
    createdAt: datetime = Field(validation_alias="created_at")


class WorkflowExecutionDetail(WorkflowExecutionSummary):
    inputData: dict[str, Any] = Field(validation_alias="input_data")
    outputData: dict[str, Any] | None = Field(default=None, validation_alias="output_data")
    errorMessage: str | None = Field(default=None, validation_alias="error_message")
    nextRetryAt: datetime | None = Field(default=None, validation_alias="next_retry_at")
    deadLetteredAt: datetime | None = Field(default=None, validation_alias="dead_lettered_at")
    workerId: str | None = Field(default=None, validation_alias="worker_id")
    metadata: dict[str, Any] = Field(validation_alias="metadata_json")
    workflowName: str | None = Field(default=None, validation_alias="workflow_name")
    workflowVersionNumber: int | None = Field(
        default=None, validation_alias="workflow_version_number"
    )
    currentNodeId: str | None = Field(default=None, validation_alias="current_node_id")
    tokenUsage: dict[str, Any] = Field(default_factory=dict, validation_alias="token_usage")
    estimatedCostUsd: float | None = Field(
        default=None, validation_alias="estimated_cost_usd"
    )
    nodeExecutions: list[NodeExecutionRead] = Field(
        default_factory=list, validation_alias="node_executions"
    )


class ExecutionEventRead(BaseModel):
    model_config = ConfigDict(from_attributes=True, populate_by_name=True)

    id: int
    executionId: UUID = Field(validation_alias="execution_id")
    workflowId: UUID = Field(validation_alias="workflow_id")
    workflowVersionId: UUID = Field(validation_alias="workflow_version_id")
    eventType: str = Field(validation_alias="event_type")
    status: str | None = None
    nodeId: str | None = Field(default=None, validation_alias="node_id")
    nodeType: str | None = Field(default=None, validation_alias="node_type")
    retryCount: int | None = Field(default=None, validation_alias="retry_count")
    workerId: str | None = Field(default=None, validation_alias="worker_id")
    queueJobId: str | None = Field(default=None, validation_alias="queue_job_id")
    correlationId: str | None = Field(default=None, validation_alias="correlation_id")
    message: str | None = None
    payload: dict[str, Any] = Field(validation_alias="payload_json")
    createdAt: datetime = Field(validation_alias="created_at")


class ExecutionOverviewRead(BaseModel):
    total: int
    running: int
    completed: int
    failed: int
    queued: int
    retrying: int
    cancelled: int
    recent: list[WorkflowExecutionSummary] = Field(default_factory=list)


class ExecutionHistoryRead(BaseModel):
    items: list[WorkflowExecutionSummary] = Field(default_factory=list)
    page: int
    pageSize: int
    total: int
