from datetime import datetime
from typing import Annotated, Any, Literal, Union
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

WORKFLOW_SCHEMA_VERSION = 1

NodeType = Literal[
    "manual_trigger",
    "schedule_trigger",
    "webhook_trigger",
    "ai_agent",
    "api_request",
    "condition",
    "transform_data",
    "delay",
    "human_approval",
    "output",
]


class ReferenceMapping(BaseModel):
    kind: Literal["reference"] = "reference"
    fromNodeId: str
    outputKey: str


class LiteralMapping(BaseModel):
    kind: Literal["literal"] = "literal"
    value: Any


InputMappingValue = Annotated[
    Union[ReferenceMapping, LiteralMapping], Field(discriminator="kind")
]


class XYPosition(BaseModel):
    x: float
    y: float


class PortDefinition(BaseModel):
    key: str
    label: str


class WorkflowNodeDefinition(BaseModel):
    id: str
    type: NodeType
    name: str
    position: XYPosition
    config: dict[str, Any]
    inputMapping: dict[str, InputMappingValue] = Field(default_factory=dict)
    outputs: list[PortDefinition] = Field(default_factory=list)


class WorkflowEdgeDefinition(BaseModel):
    id: str
    source: str
    sourceHandle: str | None = None
    target: str
    targetHandle: str | None = None
    label: str | None = None


class WorkflowDefinition(BaseModel):
    schemaVersion: int = WORKFLOW_SCHEMA_VERSION
    nodes: list[WorkflowNodeDefinition] = Field(default_factory=list)
    edges: list[WorkflowEdgeDefinition] = Field(default_factory=list)
    variables: dict[str, Any] = Field(default_factory=dict)


class WorkflowCreate(BaseModel):
    name: str = Field(min_length=1, max_length=255)
    description: str | None = None


class WorkflowDraftUpdate(BaseModel):
    name: str = Field(min_length=1, max_length=255)
    description: str | None = None
    definition: WorkflowDefinition


class WorkflowVersionRead(BaseModel):
    model_config = ConfigDict(from_attributes=True, populate_by_name=True)

    id: UUID
    workflowId: UUID = Field(validation_alias="workflow_id")
    version: int
    definition: WorkflowDefinition
    status: str
    createdAt: datetime = Field(validation_alias="created_at")
    publishedAt: datetime | None = Field(
        default=None, validation_alias="published_at"
    )


class WorkflowSummary(BaseModel):
    model_config = ConfigDict(from_attributes=True, populate_by_name=True)

    id: UUID
    name: str
    description: str | None
    status: str
    latestVersion: int = Field(validation_alias="latest_version")
    publishedVersion: int | None = Field(
        default=None, validation_alias="published_version_number"
    )
    createdAt: datetime = Field(validation_alias="created_at")
    updatedAt: datetime = Field(validation_alias="updated_at")


class WorkflowDetail(WorkflowSummary):
    draft: WorkflowVersionRead


class WorkflowMetadataUpdate(BaseModel):
    """PUT /workflows/{id}: updates workflow-level metadata only (does
    not touch the draft definition)."""

    name: str = Field(min_length=1, max_length=255)
    description: str | None = None


class WorkflowDefinitionUpdate(BaseModel):
    """PUT /workflows/{id}/definition: updates only the draft
    definition (Milestone 3's dedicated endpoint). The combined
    PUT /workflows/{id}/draft endpoint from Milestone 1 remains for the
    editor's autosave and is unchanged."""

    definition: WorkflowDefinition


class ValidationIssueRead(BaseModel):
    code: str
    message: str
    nodeId: str | None = None


class WorkflowValidationResult(BaseModel):
    valid: bool
    errors: list[ValidationIssueRead] = Field(default_factory=list)


class WorkflowPublishResult(BaseModel):
    model_config = ConfigDict(from_attributes=True, populate_by_name=True)

    id: UUID
    workflowId: UUID = Field(validation_alias="workflow_id")
    version: int
    status: str
    publishedAt: datetime | None = Field(validation_alias="published_at")


class WorkflowVersionSummary(BaseModel):
    model_config = ConfigDict(from_attributes=True, populate_by_name=True)

    id: UUID
    version: int
    status: str
    createdAt: datetime = Field(validation_alias="created_at")
    publishedAt: datetime | None = Field(
        default=None, validation_alias="published_at"
    )

