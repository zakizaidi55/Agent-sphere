"""SSRF-safe outbound HTTP for tools.

Defences (all enforced here, in one place):
* only http/https, no embedded credentials, allow-listed ports
* the hostname is resolved by *us*; every resolved address must be globally
  routable (loopback, private, link-local incl. cloud metadata 169.254.x,
  CGNAT, multicast, reserved, IPv4-mapped/NAT64 forms are all rejected)
* the connection is made to the validated IP (DNS pinning) with the original
  Host header / TLS SNI, so DNS rebinding between check and connect is not
  possible
* redirects are followed manually, each hop is re-validated, credentials are
  dropped when the origin changes, hop count is capped
* request header names/values are validated (no CR/LF/NUL, no hop-by-hop or
  credential-smuggling headers)
* responses are streamed with a hard byte cap; timeouts are enforced
"""

from __future__ import annotations

import asyncio
import ipaddress
import re
import socket
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any
from urllib.parse import urljoin, urlsplit

import httpx

from app.core.config import get_settings
from app.tools.base import ToolError

_TOKEN_RE = re.compile(r"^[!#$%&'*+\-.^_`|~0-9A-Za-z]+$")
FORBIDDEN_REQUEST_HEADERS = {
    "host", "content-length", "transfer-encoding", "connection", "upgrade", "te", "trailer",
    "expect", "proxy-authorization", "proxy-connection", "keep-alive", "authorization",
    "cookie", "x-forwarded-for", "x-forwarded-host", "x-real-ip", "forwarded",
}
_BLOCKED_NAMES = {"localhost", "metadata.google.internal", "metadata", "instance-data"}
_BLOCKED_SUFFIXES = (".localhost", ".internal", ".local", ".localdomain", ".home.arpa")

Resolver = Callable[[str, int], Awaitable[list[str]]]


def private_networks_allowed() -> bool:
    s = get_settings()
    return bool(s.tool_http_allow_private_networks) and s.environment in {"development", "test"}


def ip_is_blocked(raw: str) -> bool:
    try:
        ip = ipaddress.ip_address(raw)
    except ValueError:
        return True
    if isinstance(ip, ipaddress.IPv6Address):
        if ip.ipv4_mapped is not None:
            return ip_is_blocked(str(ip.ipv4_mapped))
        if ip in ipaddress.ip_network("64:ff9b::/96") or ip in ipaddress.ip_network("2002::/16"):
            return True  # NAT64 / 6to4 can embed private IPv4
    return (not ip.is_global) or ip.is_multicast


async def default_resolver(host: str, port: int) -> list[str]:
    loop = asyncio.get_running_loop()
    try:
        infos = await loop.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except socket.gaierror as exc:
        raise ToolError("dns_error", f"Could not resolve host '{host}'") from exc
    return list(dict.fromkeys(i[4][0] for i in infos))


@dataclass
class ValidatedTarget:
    url: str
    scheme: str
    host: str
    port: int
    ips: list[str]


def _allowed_ports() -> set[int]:
    return {int(p) for p in get_settings().tool_http_allowed_ports.split(",") if p.strip()}


async def validate_target(
    url: str, *, resolver: Resolver | None = None, allowed_hosts: list[str] | None = None
) -> ValidatedTarget:
    if not isinstance(url, str) or not url or len(url) > 2048:
        raise ToolError("invalid_url", "URL is missing or too long")
    if any(ord(c) < 33 or ord(c) == 127 for c in url):
        raise ToolError("invalid_url", "URL contains illegal characters")
    parts = urlsplit(url)
    if parts.scheme not in {"http", "https"}:
        raise ToolError("blocked_scheme", "Only http and https URLs are allowed")
    if parts.username or parts.password or "@" in (parts.netloc or ""):
        raise ToolError("invalid_url", "URLs with embedded credentials are not allowed")
    host = (parts.hostname or "").lower().rstrip(".")
    if not host:
        raise ToolError("invalid_url", "URL has no host")
    try:
        port = parts.port or (443 if parts.scheme == "https" else 80)
    except ValueError as exc:
        raise ToolError("invalid_url", "URL has an invalid port") from exc
    allow_private = private_networks_allowed()
    if port not in _allowed_ports() and not allow_private:
        raise ToolError("blocked_port", f"Port {port} is not allowed")
    if allowed_hosts is not None and host not in {h.lower() for h in allowed_hosts}:
        raise ToolError("host_not_allowed", f"Host '{host}' is not on the allow-list")
    if not allow_private and (host in _BLOCKED_NAMES or host.endswith(_BLOCKED_SUFFIXES)):
        raise ToolError("blocked_host", "Requests to internal hosts are not allowed")
    try:
        literal = ipaddress.ip_address(host)  # IP literals are never resolved
        ips = [str(literal)]
    except ValueError:
        ips = await (resolver or default_resolver)(host, port)
    if not ips:
        raise ToolError("dns_error", f"Could not resolve host '{host}'")
    if not allow_private and any(ip_is_blocked(ip) for ip in ips):
        raise ToolError("blocked_address", "Requests to private, loopback or internal addresses are blocked")
    return ValidatedTarget(url=url, scheme=parts.scheme, host=host, port=port, ips=ips)


def sanitize_request_headers(headers: dict[str, Any] | None, *, allow_auth: bool = False) -> dict[str, str]:
    clean: dict[str, str] = {}
    for name, value in (headers or {}).items():
        if not isinstance(name, str) or not _TOKEN_RE.fullmatch(name):
            raise ToolError("invalid_header", "Header name is invalid")
        if not isinstance(value, (str, int, float)):
            raise ToolError("invalid_header", f"Header '{name}' must be a string")
        value = str(value)
        if any(c in value for c in ("\r", "\n", "\x00")):
            raise ToolError("invalid_header", f"Header '{name}' contains illegal characters")
        lname = name.lower()
        if lname in FORBIDDEN_REQUEST_HEADERS and not (allow_auth and lname == "authorization"):
            raise ToolError("forbidden_header", f"Header '{name}' may not be set")
        clean[name] = value[:4096]
    return clean


@dataclass
class HttpResult:
    status: int
    headers: dict[str, str]
    body: bytes
    url: str
    content_type: str

    def json(self) -> Any:
        import json

        try:
            return json.loads(self.body.decode("utf-8", "replace"))
        except ValueError as exc:
            raise ToolError("invalid_response", "Response was not valid JSON") from exc

    def text(self) -> str:
        return self.body.decode("utf-8", "replace")


TransportFactory = Callable[[], httpx.AsyncBaseTransport | None]
_transport_factory: TransportFactory | None = None


def set_transport_factory(factory: TransportFactory | None) -> None:
    """Test hook: route all tool traffic through a mock transport. Validation
    (scheme/IP/redirect rules) still runs; only the socket is replaced."""
    global _transport_factory
    _transport_factory = factory


class SafeHttpClient:
    def __init__(self, *, resolver: Resolver | None = None) -> None:
        self._resolver = resolver
        s = get_settings()
        self._max_redirects = s.tool_http_max_redirects
        self._max_bytes = s.tool_max_response_bytes

    async def request(
        self,
        method: str,
        url: str,
        *,
        headers: dict[str, Any] | None = None,
        params: dict[str, Any] | None = None,
        json_body: Any = None,
        form_body: dict[str, str] | None = None,
        timeout: float = 20,
        max_bytes: int | None = None,
        allowed_hosts: list[str] | None = None,
        auth_headers: dict[str, str] | None = None,
        auth_query: dict[str, str] | None = None,
        credential_hosts: list[str] | None = None,
    ) -> HttpResult:
        """``auth_*`` are credentials injected server-side; they are only sent
        to ``credential_hosts`` (defaults to the original host) and are dropped
        on any redirect to a different origin."""
        method = method.upper()
        if method not in {"GET", "POST", "PUT", "PATCH", "DELETE", "HEAD"}:
            raise ToolError("invalid_method", "Unsupported HTTP method")
        clean_headers = sanitize_request_headers(headers)
        limit = min(max_bytes or self._max_bytes, self._max_bytes)
        current_url = url
        origin = None
        body = json_body
        query = dict(params or {})
        deadline = asyncio.get_running_loop().time() + timeout

        for hop in range(self._max_redirects + 1):
            target = await validate_target(current_url, resolver=self._resolver, allowed_hosts=allowed_hosts)
            this_origin = (target.scheme, target.host, target.port)
            if origin is None:
                origin = this_origin
            send_auth = this_origin == origin and (
                credential_hosts is None or target.host in {h.lower() for h in credential_hosts}
            )
            req_headers = dict(clean_headers)
            req_query = dict(query)
            if send_auth:
                req_headers.update(auth_headers or {})
                req_query.update(auth_query or {})
            remaining = max(deadline - asyncio.get_running_loop().time(), 0.1)
            response = await self._send_once(
                method, target, req_headers, req_query, body, remaining, limit, form_body
            )
            if response.status in {301, 302, 303, 307, 308} and "location" in response.headers:
                if hop >= self._max_redirects:
                    raise ToolError("too_many_redirects", "Too many redirects")
                current_url = urljoin(target.url, response.headers["location"])
                query = {}  # location carries its own query string
                if response.status == 303 or (response.status in {301, 302} and method == "POST"):
                    method, body, form_body = "GET", None, None
                continue
            return response
        raise ToolError("too_many_redirects", "Too many redirects")

    async def _send_once(
        self, method: str, target: ValidatedTarget, headers: dict[str, str],
        query: dict[str, Any], body: Any, timeout: float, limit: int,
        form: dict[str, str] | None = None,
    ) -> HttpResult:
        custom = _transport_factory() if _transport_factory else None
        parts = urlsplit(target.url)
        if custom is None:
            ip = target.ips[0]
            ip_host = f"[{ip}]" if ":" in ip else ip
            netloc = f"{ip_host}:{target.port}"
            send_url = parts._replace(netloc=netloc).geturl()
            req_headers = {**headers, "Host": parts.netloc.split("@")[-1]}
            extensions = {"sni_hostname": target.host} if target.scheme == "https" else {}
        else:
            send_url, req_headers, extensions = target.url, headers, {}
        try:
            async with httpx.AsyncClient(
                transport=custom, follow_redirects=False, timeout=timeout, trust_env=False
            ) as client:
                request = client.build_request(
                    method, send_url, headers=req_headers, params=query or None,
                    json=body if body is not None else None, data=form, extensions=extensions,
                )
                response = await client.send(request, stream=True)
                try:
                    chunks: list[bytes] = []
                    total = 0
                    async for chunk in response.aiter_bytes():
                        total += len(chunk)
                        if total > limit:
                            raise ToolError("response_too_large", f"Response exceeded {limit} bytes")
                        chunks.append(chunk)
                finally:
                    await response.aclose()
        except ToolError:
            raise
        except httpx.TimeoutException as exc:
            raise ToolError("timeout", "The request timed out", retryable=True) from exc
        except httpx.HTTPError as exc:
            raise ToolError("network_error", f"Network error ({type(exc).__name__})", retryable=True) from exc
        resp_headers = {k.lower(): v for k, v in response.headers.items()}
        return HttpResult(
            status=response.status_code,
            headers=resp_headers,
            body=b"".join(chunks),
            url=target.url,
            content_type=resp_headers.get("content-type", ""),
        )
