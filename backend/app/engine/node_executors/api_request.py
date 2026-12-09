"""API request executor.

Performs outbound HTTP using the same SSRF-safe client used by tools.
Optionally supports credential injection from an existing integration
connection (e.g. provider=http).
"""

from __future__ import annotations

import json
import uuid
from urllib.parse import urlsplit

from app.engine.node_executors.base import NodeExecutionContext, NodeExecutionError
from app.engine.registry import register
from app.engine.state import WorkflowExecutionState
from app.engine.template import render_template
from app.schemas.workflow import WorkflowNodeDefinition
from app.services import connections as conn_service
from app.tools.net import SafeHttpClient
from app.tools.providers._common import raise_for_status


def _render_json_like(obj, state: WorkflowExecutionState):
    if isinstance(obj, dict):
        return {k: _render_json_like(v, state) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_render_json_like(v, state) for v in obj]
    if isinstance(obj, str):
        return render_template(obj, state)
    return obj


def _auth_for_http_connection(creds: dict, host: str) -> tuple[dict, dict, list[str]]:
    auth_headers: dict[str, str] = {}
    auth_query: dict[str, str] = {}
    credential_hosts = [host]

    kind = creds.get("type")
    if kind == "bearer":
        auth_headers["Authorization"] = f"Bearer {creds['token']}"
    elif kind == "basic":
        import base64

        raw = f"{creds['username']}:{creds['password']}".encode()
        auth_headers["Authorization"] = "Basic " + base64.b64encode(raw).decode()
    elif kind == "api_key_header":
        auth_headers[str(creds["header_name"])] = str(creds["value"])
    elif kind == "api_key_query":
        auth_query[str(creds["param_name"])] = str(creds["value"])
    elif kind in {None, "none"}:
        pass
    else:
        raise NodeExecutionError("Unsupported credential type for http connection")
    return auth_headers, auth_query, credential_hosts


@register("api_request")
async def execute_api_request(
    state: WorkflowExecutionState,
    node: WorkflowNodeDefinition,
    context: NodeExecutionContext,
) -> dict:
    config = node.config or {}
    method = str(config.get("method") or "GET").upper()
    if method not in {"GET", "POST", "PUT", "PATCH", "DELETE", "HEAD"}:
        raise NodeExecutionError("api_request.method must be one of GET/POST/PUT/PATCH/DELETE/HEAD")

    raw_url = config.get("url")
    if not isinstance(raw_url, str) or not raw_url.strip():
        raise NodeExecutionError("api_request node requires non-empty string 'url'")
    url = render_template(raw_url, state)

    headers_cfg = config.get("headers") or {}
    if not isinstance(headers_cfg, dict):
        raise NodeExecutionError("api_request.headers must be an object")
    headers = {
        str(k): render_template(str(v), state) for k, v in headers_cfg.items()
    }

    timeout_ms_raw = config.get("timeoutMs", 10_000)
    try:
        timeout_ms = int(timeout_ms_raw)
    except (TypeError, ValueError) as exc:
        raise NodeExecutionError("api_request.timeoutMs must be an integer") from exc
    if timeout_ms <= 0 or timeout_ms > 300_000:
        raise NodeExecutionError("api_request.timeoutMs must be between 1 and 300000")

    connection_id_raw = config.get("connection_id") or config.get("connectionId")
    auth_headers: dict[str, str] = {}
    auth_query: dict[str, str] = {}
    credential_hosts: list[str] | None = None
    allowed_hosts: list[str] | None = None

    if connection_id_raw is not None:
        if context.db_session is None:
            raise NodeExecutionError("api_request connection usage requires database session")
        try:
            connection_id = uuid.UUID(str(connection_id_raw))
        except ValueError as exc:
            raise NodeExecutionError("api_request.connection_id must be a UUID") from exc

        conn = await conn_service.get_connection(context.db_session, uuid.UUID(context.tenant_id), connection_id)
        conn = conn_service.assert_usable(
            conn,
            tenant_id=uuid.UUID(context.tenant_id),
            user_id=uuid.UUID(str(state.get("user_id"))) if state.get("user_id") else None,
            provider=None,
        )
        creds = await conn_service.credentials_for_use(context.db_session, conn)
        if conn.provider == "http":
            host = (urlsplit(url).hostname or "").lower()
            allowed_hosts = [h.lower() for h in (conn.config or {}).get("allowedHosts") or []]
            if not allowed_hosts:
                raise NodeExecutionError("HTTP connection has no allowedHosts configured")
            if host not in set(allowed_hosts):
                raise NodeExecutionError(f"Host '{host}' is not allowed by the selected connection")
            auth_headers, auth_query, credential_hosts = _auth_for_http_connection(creds, host)
        elif conn.provider in {"github", "slack", "google_drive", "brave_search"}:
            # Generic header fallback for simple API nodes.
            if "token" in creds:
                auth_headers["Authorization"] = f"Bearer {creds['token']}"
            elif "access_token" in creds:
                auth_headers["Authorization"] = f"Bearer {creds['access_token']}"
            elif "api_key" in creds:
                auth_headers["X-API-Key"] = str(creds["api_key"])

    client = SafeHttpClient()
    body = config.get("body")
    json_payload = None
    if isinstance(body, str) and body.strip():
        rendered_body = render_template(body, state)
        try:
            json_payload = json.loads(rendered_body)
        except ValueError:
            json_payload = rendered_body
    elif body is not None:
        json_payload = _render_json_like(body, state)

    response = await client.request(
        method,
        url,
        headers=headers,
        json_body=json_payload,
        timeout=timeout_ms / 1000,
        allowed_hosts=allowed_hosts,
        auth_headers=auth_headers,
        auth_query=auth_query,
        credential_hosts=credential_hosts,
    )
    raise_for_status(response, provider="HTTP")

    content_type = response.content_type.split(";")[0].lower()
    if "json" in content_type:
        body_out = response.json()
    else:
        body_out = response.text()

    return {
        "status": response.status,
        "contentType": content_type,
        "body": body_out,
        "url": url,
        "method": method,
    }
