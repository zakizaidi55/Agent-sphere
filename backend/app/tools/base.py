"""Provider-independent tool interface.

A tool is a ``ToolSpec`` (declarative metadata + JSON-schema contract) plus an
async handler ``(args, ctx) -> data``. Handlers never see the database or the
LLM; they get validated arguments and a ``ToolContext`` carrying decrypted
credentials *only for the duration of the call*.
"""

from __future__ import annotations

import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

RISK_READ = "read"
RISK_WRITE = "write"
RISK_DESTRUCTIVE = "destructive"


class ToolError(Exception):
    """Expected, safe-to-show tool failure. ``message`` is returned to the LLM
    and stored in history, so it must never contain credentials."""

    def __init__(self, code: str, message: str, *, retryable: bool = False) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.retryable = retryable


@dataclass(frozen=True)
class RetryPolicy:
    max_attempts: int = 1
    backoff_seconds: float = 0.5


@dataclass
class ToolContext:
    tenant_id: uuid.UUID
    user_id: uuid.UUID | None
    agent_id: uuid.UUID | None
    #: per-agent, non-secret settings for this tool (allowlists etc.)
    settings: dict[str, Any]
    #: decrypted credentials of the selected connection (never logged)
    credentials: dict[str, Any] | None
    #: non-secret connection config (e.g. SMTP host, allowed hosts)
    connection_config: dict[str, Any]
    http: Any  # SafeHttpClient (typed loosely to avoid an import cycle)
    timeout_seconds: float
    correlation: dict[str, Any] = field(default_factory=dict)
    #: request/worker DB session (only tools that need it, e.g. knowledge.search)
    db: Any = None


Handler = Callable[[dict[str, Any], ToolContext], Awaitable[Any]]


@dataclass(frozen=True)
class ToolSpec:
    key: str
    name: str
    description: str
    category: str
    version: str
    input_schema: dict[str, Any]
    handler: Handler
    #: connection provider this tool needs (None = no connection needed)
    provider: str | None = None
    output_schema: dict[str, Any] | None = None
    risk: str = RISK_READ
    #: dynamic risk (e.g. HTTP verb); overrides ``risk`` when set
    risk_for: Callable[[dict[str, Any]], str] | None = None
    #: platform permissions the *invoking user* needs (checked at runtime)
    required_permissions: tuple[str, ...] = ()
    timeout_seconds: float = 20
    retry: RetryPolicy = RetryPolicy()
    #: JSON schema of the per-agent ``settings`` object
    settings_schema: dict[str, Any] = field(default_factory=lambda: {"type": "object"})
    #: returns a human reason when this *specific call* should need approval
    #: under the ``policy`` approval mode
    approval_policy: Callable[[dict[str, Any], dict[str, Any]], str | None] | None = None
    #: validates per-agent settings at configuration time (raise ValueError)
    validate_settings: Callable[[dict[str, Any]], None] | None = None
    docs: str = ""
    #: extra check that may mark the tool unavailable (returns reason or None)
    unavailable_reason: Callable[[], str | None] | None = None

    def risk_of(self, args: dict[str, Any]) -> str:
        return self.risk_for(args) if self.risk_for else self.risk

    def availability(self) -> dict[str, str | None]:
        reason = self.unavailable_reason() if self.unavailable_reason else None
        if reason:
            return {"status": "unavailable", "reason": reason}
        if self.provider:
            return {"status": "requires_connection", "reason": f"Needs a '{self.provider}' connection"}
        return {"status": "available", "reason": None}
