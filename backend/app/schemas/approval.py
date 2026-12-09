from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel, Field


class DecisionRequest(BaseModel):
    comment: str | None = Field(default=None, max_length=5000)


class CommentRequest(BaseModel):
    comment: str = Field(min_length=1, max_length=5000)


class UserRef(BaseModel):
    id: UUID
    email: str | None = None
    name: str | None = None


class ApprovalEventRead(BaseModel):
    id: UUID
    eventType: str
    user: UserRef | None = None
    comment: str | None = None
    data: dict[str, Any] = Field(default_factory=dict)
    createdAt: datetime


class ApprovalSummary(BaseModel):
    id: UUID
    workflowId: UUID
    workflowName: str | None = None
    executionId: UUID
    nodeId: str
    title: str
    description: str | None = None
    status: str
    requestedBy: UserRef | None = None
    assignedUserIds: list[str]
    assignedRoles: list[str]
    requiredApprovals: int
    approvalsReceived: int
    allowSelfApproval: bool
    dueAt: datetime | None = None
    createdAt: datetime
    decidedAt: datetime | None = None
    decidedBy: UserRef | None = None
    decisionComment: str | None = None
    canDecide: bool
    canCancel: bool
    blockedReason: str | None = None


class ApprovalDetail(ApprovalSummary):
    context: dict[str, Any]
    onExpire: str
    executionStatus: str | None = None
    events: list[ApprovalEventRead]


class ApprovalList(BaseModel):
    items: list[ApprovalSummary]
    total: int


class ApprovalActionResult(BaseModel):
    approval: ApprovalSummary
    final: bool


class NotificationRead(BaseModel):
    id: UUID
    type: str
    title: str
    body: str | None = None
    link: str | None = None
    data: dict[str, Any] = Field(default_factory=dict)
    readAt: datetime | None = None
    createdAt: datetime


class NotificationList(BaseModel):
    items: list[NotificationRead]
    unread: int
