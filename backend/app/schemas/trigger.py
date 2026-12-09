from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, Field

TriggerTypeLiteral = Literal["schedule", "webhook", "event"]


class TriggerCreate(BaseModel):
    workflowId: UUID
    type: TriggerTypeLiteral
    name: str = Field(min_length=1, max_length=255)
    config: dict[str, Any] = Field(default_factory=dict)


class TriggerUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=255)
    config: dict[str, Any] | None = None


class RotateSecretRequest(BaseModel):
    graceSeconds: int | None = Field(default=None, ge=0, le=86_400)


class WebhookInfo(BaseModel):
    publicId: str
    path: str
    hasSecret: bool
    secretRotatedAt: datetime | None = None
    previousSecretValidUntil: datetime | None = None
    signatureHeader: str = "X-AgentSphere-Signature"
    timestampHeader: str = "X-AgentSphere-Timestamp"
    secretHeader: str = "X-Webhook-Secret"


class TriggerRead(BaseModel):
    id: UUID
    workflowId: UUID
    workflowName: str | None = None
    nodeId: str | None = None
    source: Literal["node", "api"]
    type: TriggerTypeLiteral
    name: str
    state: str
    disabledReason: str | None = None
    config: dict[str, Any]
    nextRunAt: datetime | None = None
    lastRunAt: datetime | None = None
    lastRunStatus: str | None = None
    lastExecutionId: UUID | None = None
    runCount: int
    consecutiveFailures: int
    webhook: WebhookInfo | None = None
    createdAt: datetime
    updatedAt: datetime


class TriggerWithSecret(TriggerRead):
    """Returned ONLY by create (webhook) and rotate-secret. The plaintext
    secret is shown exactly once and is never retrievable afterwards."""

    secret: str | None = None


class TriggerRunRead(BaseModel):
    id: UUID
    triggerId: UUID
    idempotencyKey: str
    scheduledFor: datetime | None = None
    status: str
    executionId: UUID | None = None
    executionStatus: str | None = None
    error: str | None = None
    detail: dict[str, Any] = Field(default_factory=dict)
    createdAt: datetime


class WebhookDeliveryRead(BaseModel):
    id: UUID
    triggerId: UUID
    receivedAt: datetime
    method: str
    outcome: str
    statusCode: int
    idempotencyKey: str | None = None
    sourceIp: str | None = None
    headers: dict[str, Any] = Field(default_factory=dict)
    bodySize: int
    payloadPreview: str | None = None
    executionId: UUID | None = None
    error: str | None = None


class SchedulePreviewRequest(BaseModel):
    config: dict[str, Any]
    count: int = Field(default=5, ge=1, le=20)


class SchedulePreviewRun(BaseModel):
    utc: datetime
    local: str


class SchedulePreviewResponse(BaseModel):
    timezone: str
    runs: list[SchedulePreviewRun]


class EventTypeRead(BaseModel):
    type: str
    description: str
    source: str
    filterableFields: list[str]
    payloadSchema: dict[str, Any]
