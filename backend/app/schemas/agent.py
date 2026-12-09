from __future__ import annotations

from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

AgentStatus = Literal["draft", "published", "archived"]
AgentExecutionStatus = Literal["pending", "running", "completed", "failed"]


class AgentToolConfig(BaseModel):
    #: Registry key, e.g. "github.list_repos" (see GET /tools).
    tool_key: str = Field(min_length=3, max_length=128)
    #: "read" and/or "write"; write tools only run when "write" is granted.
    permissions: list[Literal["read", "write"]] = Field(default_factory=lambda: ["read"])
    configuration: dict[str, Any] = Field(default_factory=dict)


class AgentKnowledgeBaseConfig(BaseModel):
    knowledge_base_id: UUID
    retrieval_configuration: dict[str, Any] = Field(default_factory=dict)


class AgentVersionConfig(BaseModel):
    role: str | None = Field(default=None, max_length=128)
    system_prompt: str = Field(default="", max_length=12000)
    model_provider: Literal["openai"] = "openai"
    model_name: str = Field(min_length=1, max_length=128, default="gpt-4o-mini")
    temperature: float = Field(default=0.2, ge=0.0, le=2.0)
    max_tokens: int = Field(default=1024, ge=1, le=8192)
    timeout: int = Field(default=30, ge=1, le=300)
    input_schema: dict[str, Any] = Field(default_factory=dict)
    output_schema: dict[str, Any] = Field(default_factory=dict)
    configuration: dict[str, Any] = Field(default_factory=dict)
    tools: list[AgentToolConfig] = Field(default_factory=list)
    knowledge_bases: list[AgentKnowledgeBaseConfig] = Field(default_factory=list)


class AgentCreate(BaseModel):
    name: str = Field(min_length=1, max_length=255)
    description: str | None = Field(default=None, max_length=5000)
    version: AgentVersionConfig = Field(default_factory=AgentVersionConfig)


class AgentUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=255)
    description: str | None = Field(default=None, max_length=5000)
    status: AgentStatus | None = None


class AgentVersionCreate(BaseModel):
    version: AgentVersionConfig


class AgentTestRequest(BaseModel):
    input: dict[str, Any] = Field(default_factory=dict)
    version_number: int | None = Field(default=None, ge=1)


class AgentRead(BaseModel):
    model_config = ConfigDict(from_attributes=True, populate_by_name=True)

    id: UUID
    tenant_id: UUID
    name: str
    description: str | None
    status: AgentStatus
    created_by: UUID | None
    published_version_number: int | None
    created_at: datetime
    updated_at: datetime


class AgentToolRead(BaseModel):
    model_config = ConfigDict(from_attributes=True, populate_by_name=True)

    id: UUID
    tool_key: str | None = None
    permissions: list[str]
    configuration: dict[str, Any]


class AgentKnowledgeBaseRead(BaseModel):
    model_config = ConfigDict(from_attributes=True, populate_by_name=True)

    id: UUID
    knowledge_base_id: UUID
    retrieval_configuration: dict[str, Any]


class AgentVersionRead(BaseModel):
    model_config = ConfigDict(from_attributes=True, populate_by_name=True)

    id: UUID
    agent_id: UUID
    tenant_id: UUID
    version_number: int
    status: AgentStatus
    role: str | None
    system_prompt: str
    model_provider: str
    model_name: str
    temperature: float
    max_tokens: int
    timeout: int
    input_schema: dict[str, Any]
    output_schema: dict[str, Any]
    configuration: dict[str, Any]
    created_by: UUID | None
    created_at: datetime
    published_at: datetime | None
    tools: list[AgentToolRead] = Field(default_factory=list)
    knowledge_bases: list[AgentKnowledgeBaseRead] = Field(default_factory=list)


class AgentExecutionRead(BaseModel):
    model_config = ConfigDict(from_attributes=True, populate_by_name=True)

    id: UUID
    agent_id: UUID
    agent_version_id: UUID
    execution_id: UUID | None
    status: AgentExecutionStatus
    input_payload: dict[str, Any] = Field(validation_alias="input")
    output_payload: dict[str, Any] | None = Field(default=None, validation_alias="output")
    error_message: str | None = Field(default=None, validation_alias="error")
    token_usage: dict[str, Any]
    duration_ms: int | None
    created_at: datetime


class AgentDetail(BaseModel):
    agent: AgentRead
    draft: AgentVersionRead


class AgentPublishResponse(BaseModel):
    version: AgentVersionRead


class AgentTestResponse(BaseModel):
    execution: AgentExecutionRead
