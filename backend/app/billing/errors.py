"""Structured quota errors. A quota rejection is a *policy* outcome (HTTP 402,
code `quota_exceeded`), deliberately distinct from technical failures (5xx)."""

from __future__ import annotations

from typing import Any

RESOURCE_LABELS = {
    "members": "workspace members", "agents": "AI agents", "workflows": "workflows",
    "knowledge_bases": "knowledge bases", "documents": "documents", "storage_bytes": "document storage",
    "integrations": "integration connections", "workflow_executions": "workflow executions this month",
    "agent_executions": "agent executions this month", "llm_tokens": "LLM tokens this month",
    "embedding_tokens": "embedding tokens this month", "tool_calls": "tool calls this month",
    "kb_documents_processed": "knowledge-base documents processed this month",
    "concurrent_executions": "concurrent executions",
}
MONTHLY = {"workflow_executions", "agent_executions", "llm_tokens", "embedding_tokens", "tool_calls",
           "kb_documents_processed"}


class QuotaError(Exception):
    status_code = 402
    code = "quota_error"

    def __init__(self, message: str, **extra: Any) -> None:
        super().__init__(message)
        self.message = message
        self.extra = extra

    def detail(self) -> dict[str, Any]:
        return {"code": self.code, "message": self.message, **self.extra}


class QuotaExceeded(QuotaError):
    code = "quota_exceeded"

    def __init__(self, resource: str, *, current: float, limit: float | None, requested: float = 1,
                 reserved: float = 0) -> None:
        label = RESOURCE_LABELS.get(resource, resource)
        if resource == "concurrent_executions":
            action = "Wait for running executions to finish, or upgrade your plan for more concurrency."
        elif resource in MONTHLY:
            action = "Upgrade your plan or wait until the monthly allowance resets (first day of next month, UTC)."
        else:
            action = "Remove unused items or upgrade your plan to raise this limit."
        super().__init__(
            f"Your plan's limit for {label} has been reached ({_fmt(current)} of {_fmt(limit)} used).",
            resource=resource, current=_num(current), limit=_num(limit), requested=_num(requested),
            reserved=_num(reserved), suggestedAction=action,
        )


class FeatureNotAvailable(QuotaError):
    code = "plan_feature_unavailable"

    def __init__(self, feature: str, plan: str) -> None:
        super().__init__(f"'{feature}' is not included in the {plan} plan.", feature=feature, plan=plan,
                         suggestedAction="Upgrade your plan to use this feature.")


class WorkspaceInactive(QuotaError):
    status_code = 423
    code = "workspace_inactive"

    def __init__(self, status: str) -> None:
        super().__init__(f"This workspace is {status}; new work is not accepted.", workspaceStatus=status,
                         suggestedAction="Ask a workspace owner to reactivate it.")


def _num(v: float | None) -> float | int | None:
    if v is None:
        return None
    return int(v) if float(v).is_integer() else float(v)


def _fmt(v: float | None) -> str:
    return "unlimited" if v is None else f"{_num(v):,}"
