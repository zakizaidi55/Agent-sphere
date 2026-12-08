from __future__ import annotations

import json
import logging
import time
import uuid
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from fastapi import Request
from starlette.responses import Response

LOGGER = logging.getLogger("agentsphere.request")
SENSITIVE_QUERY_KEYS = {"access_token", "token", "api_key", "key", "secret"}


def _sanitize_url(url: str) -> str:
    parts = urlsplit(url)
    if not parts.query:
        return url
    sanitized = []
    for key, value in parse_qsl(parts.query, keep_blank_values=True):
        if key.lower() in SENSITIVE_QUERY_KEYS:
            sanitized.append((key, "***"))
        else:
            sanitized.append((key, value))
    return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(sanitized), parts.fragment))


async def request_logging_middleware(request: Request, call_next) -> Response:
    request_id = request.headers.get("X-Request-ID") or str(uuid.uuid4())
    start = time.perf_counter()

    response: Response
    status_code = 500
    try:
        response = await call_next(request)
        status_code = response.status_code
    except Exception:
        duration_ms = int((time.perf_counter() - start) * 1000)
        LOGGER.exception(
            json.dumps(
                {
                    "event": "http_request",
                    "request_id": request_id,
                    "method": request.method,
                    "path": request.url.path,
                    "url": _sanitize_url(str(request.url)),
                    "status_code": 500,
                    "duration_ms": duration_ms,
                }
            )
        )
        raise

    duration_ms = int((time.perf_counter() - start) * 1000)
    response.headers["X-Request-ID"] = request_id
    LOGGER.info(
        json.dumps(
            {
                "event": "http_request",
                "request_id": request_id,
                "method": request.method,
                "path": request.url.path,
                "url": _sanitize_url(str(request.url)),
                "status_code": status_code,
                "duration_ms": duration_ms,
            }
        )
    )
    return response
