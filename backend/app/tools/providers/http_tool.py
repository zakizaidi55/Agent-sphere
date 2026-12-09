"""Generic HTTP / REST tool. Credentials come only from the referenced
connection and are only sent to the hosts that connection allows."""

from __future__ import annotations

from typing import Any
from urllib.parse import urlsplit

from app.tools.base import RISK_READ, RISK_WRITE, RetryPolicy, ToolContext, ToolError, ToolSpec
from app.tools.net import validate_target
from app.tools.providers._common import raise_for_status
from app.tools.registry import register_tool

MAX_TEXT = 20_000


def _risk(args: dict[str, Any]) -> str:
    return RISK_READ if str(args.get("method", "GET")).upper() in {"GET", "HEAD"} else RISK_WRITE


def _validate_settings(settings: dict[str, Any]) -> None:
    for key in ("allowedHosts", "allowedMethods"):
        v = settings.get(key)
        if v is not None and not (isinstance(v, list) and all(isinstance(i, str) for i in v)):
            raise ValueError(f"{key} must be a list of strings")


async def handler(args: dict[str, Any], ctx: ToolContext) -> Any:
    method = str(args.get("method", "GET")).upper()
    url = args["url"]
    allowed_methods = [m.upper() for m in ctx.settings.get("allowedMethods") or ["GET"]]
    if method not in allowed_methods:
        raise ToolError("method_not_allowed", f"{method} is not enabled for this agent")
    allowed_hosts = ctx.settings.get("allowedHosts") or None
    host = (urlsplit(url).hostname or "").lower()
    if allowed_hosts is not None and host not in {h.lower() for h in allowed_hosts}:
        raise ToolError("host_not_allowed", f"Host '{host}' is not allowed for this agent")

    auth_headers: dict[str, str] = {}
    auth_query: dict[str, str] = {}
    credential_hosts = None
    if ctx.credentials:
        credential_hosts = [h.lower() for h in ctx.connection_config.get("allowedHosts") or []]
        if host not in credential_hosts:
            raise ToolError(
                "credential_host_mismatch",
                "The selected connection may not be used with this host",
            )
        kind = ctx.credentials.get("type")
        if kind == "bearer":
            auth_headers["Authorization"] = f"Bearer {ctx.credentials['token']}"
        elif kind == "basic":
            import base64

            raw = f"{ctx.credentials['username']}:{ctx.credentials['password']}".encode()
            auth_headers["Authorization"] = "Basic " + base64.b64encode(raw).decode()
        elif kind == "api_key_header":
            auth_headers[ctx.credentials["header_name"]] = ctx.credentials["value"]
        elif kind == "api_key_query":
            auth_query[ctx.credentials["param_name"]] = ctx.credentials["value"]
        else:
            raise ToolError("not_configured", "Connection has an unsupported credential type")

    resp = await ctx.http.request(
        method, url,
        headers={**(args.get("headers") or {}), "Accept": "application/json, text/plain;q=0.9"},
        params=args.get("query"),
        json_body=args.get("json"),
        timeout=ctx.timeout_seconds,
        allowed_hosts=allowed_hosts,
        auth_headers=auth_headers,
        auth_query=auth_query,
        credential_hosts=credential_hosts,
    )
    raise_for_status(resp, provider="HTTP")
    ctype = resp.content_type.lower()
    if "json" in ctype:
        body: Any = resp.json()
    elif ctype.startswith("text/") or not ctype:
        text = resp.text()
        body = text[:MAX_TEXT] + ("…[truncated]" if len(text) > MAX_TEXT else "")
    else:
        body = f"[binary content omitted: {ctype}, {len(resp.body)} bytes]"
    return {"status": resp.status, "contentType": ctype.split(";")[0], "body": body}


register_tool(ToolSpec(
    key="http.request",
    name="HTTP request",
    description="Call an external REST API (GET/POST/PUT/PATCH/DELETE) with optional JSON body. "
    "Only public hosts allowed by the agent configuration are reachable.",
    category="http",
    version="1.0.0",
    provider="http",
    timeout_seconds=20,
    retry=RetryPolicy(max_attempts=2, backoff_seconds=0.5),
    input_schema={
        "type": "object",
        "additionalProperties": False,
        "required": ["url"],
        "properties": {
            "method": {"type": "string", "enum": ["GET", "POST", "PUT", "PATCH", "DELETE", "HEAD"]},
            "url": {"type": "string", "maxLength": 2048},
            "headers": {"type": "object", "additionalProperties": {"type": "string", "maxLength": 1024}, "maxProperties": 20},
            "query": {"type": "object", "maxProperties": 30},
            "json": {},
        },
    },
    output_schema={"type": "object", "required": ["status", "body"]},
    risk=RISK_READ,
    risk_for=_risk,
    settings_schema={
        "type": "object",
        "properties": {
            "allowedHosts": {"type": "array", "items": {"type": "string"}},
            "allowedMethods": {"type": "array", "items": {"type": "string"}},
        },
    },
    validate_settings=_validate_settings,
    handler=handler,
    docs="Retries only on network errors / 429 / 5xx and only for safe (GET/HEAD) calls. "
    "Credentials are injected server-side from the connection and only sent to the connection's allowedHosts.",
))
