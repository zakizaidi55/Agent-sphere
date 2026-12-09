from __future__ import annotations

import re
from typing import Any

from app.tools.base import ToolContext, ToolError
from app.tools.net import HttpResult

_SLUG = re.compile(r"^[A-Za-z0-9_.-]{1,100}$")


def require_credential(ctx: ToolContext, *keys: str) -> dict[str, Any]:
    creds = ctx.credentials or {}
    missing = [k for k in keys if not creds.get(k)]
    if missing:
        raise ToolError("not_configured", "A connection with valid credentials is required for this tool")
    return creds


def check_slug(value: str, label: str) -> str:
    if not isinstance(value, str) or not _SLUG.fullmatch(value) or value in {".", ".."}:
        raise ToolError("invalid_argument", f"Invalid {label}")
    return value


def raise_for_status(resp: HttpResult, *, provider: str) -> None:
    if resp.status < 400:
        return
    retryable = resp.status in {408, 429, 500, 502, 503, 504}
    messages = {
        401: "authentication failed (credential invalid, expired or revoked)",
        403: "permission denied by the provider (insufficient scopes or rate limited)",
        404: "resource not found or not accessible",
        422: "the provider rejected the request as invalid",
        429: "provider rate limit reached",
    }
    detail = messages.get(resp.status, f"provider returned HTTP {resp.status}")
    code = {401: "auth_failed", 403: "forbidden", 404: "not_found", 429: "rate_limited"}.get(
        resp.status, "provider_error"
    )
    raise ToolError(code, f"{provider}: {detail}", retryable=retryable)


def pick(obj: dict[str, Any], *keys: str) -> dict[str, Any]:
    return {k: obj.get(k) for k in keys}


def clamp_int(value: Any, default: int, lo: int, hi: int) -> int:
    try:
        return max(lo, min(hi, int(value)))
    except (TypeError, ValueError):
        return default
