import httpx
import pytest

from app.tools import net
from app.tools.base import ToolError
from app.tools.net import SafeHttpClient, ip_is_blocked, sanitize_request_headers, validate_target

from tests.tool_helpers import MockProvider, json_response, public_resolver

pytestmark = pytest.mark.asyncio


@pytest.mark.parametrize("ip", [
    "127.0.0.1", "10.0.0.5", "172.16.3.4", "192.168.1.1", "169.254.169.254", "0.0.0.0", "100.64.0.1",
    "::1", "fe80::1", "fc00::1", "::ffff:127.0.0.1", "::ffff:10.1.1.1", "64:ff9b::7f00:1", "224.0.0.1",
])
async def test_private_and_special_addresses_are_blocked(ip):
    assert ip_is_blocked(ip)


async def test_public_addresses_allowed():
    assert not ip_is_blocked("93.184.216.34")
    assert not ip_is_blocked("2606:4700:4700::1111")


@pytest.mark.parametrize("url,code", [
    ("file:///etc/passwd", "blocked_scheme"),
    ("gopher://example.com/", "blocked_scheme"),
    ("ftp://example.com/", "blocked_scheme"),
    ("http://user:pw@example.com/", "invalid_url"),
    ("http://localhost/", "blocked_host"),
    ("http://metadata.google.internal/", "blocked_host"),
    ("http://service.internal/", "blocked_host"),
    ("http://example.com:22/", "blocked_port"),
    ("http://exa mple.com/", "invalid_url"),
    ("http://example.com/\r\nX: y", "invalid_url"),
])
async def test_unsafe_urls_rejected(url, code):
    with pytest.raises(ToolError) as exc:
        await validate_target(url, resolver=public_resolver())
    assert exc.value.code == code


@pytest.mark.parametrize("host", ["127.0.0.1", "169.254.169.254", "[::1]", "10.0.0.1"])
async def test_ip_literals_blocked(host):
    async def literal(h, p):
        return [h.strip("[]")]

    with pytest.raises(ToolError) as exc:
        await validate_target(f"http://{host}/", resolver=literal)
    assert exc.value.code == "blocked_address"


async def test_obfuscated_ip_forms_blocked_via_resolution():
    # decimal / hex / octal spellings resolve to loopback in getaddrinfo
    async def loopback(h, p):
        return ["127.0.0.1"]

    for host in ("2130706433", "0x7f000001", "017700000001"):
        with pytest.raises(ToolError):
            await validate_target(f"http://{host}/", resolver=loopback)


async def test_dns_rebinding_any_private_answer_blocks():
    async def mixed(h, p):
        return ["93.184.216.34", "10.0.0.7"]

    with pytest.raises(ToolError) as exc:
        await validate_target("http://rebind.example.com/", resolver=mixed)
    assert exc.value.code == "blocked_address"


async def test_redirect_to_private_ip_is_blocked():
    def handler(request: httpx.Request):
        return httpx.Response(302, headers={"Location": "http://169.254.169.254/latest/meta-data/"})

    async def resolver(h, p):
        return ["169.254.169.254"] if h == "169.254.169.254" else ["93.184.216.34"]

    with MockProvider(handler) as mp:
        client = SafeHttpClient(resolver=resolver)
        with pytest.raises(ToolError) as exc:
            await client.request("GET", "https://example.com/start")
    assert exc.value.code == "blocked_address"
    assert len(mp.requests) == 1  # the metadata URL was never requested


async def test_redirect_to_other_origin_drops_credentials():
    def handler(request: httpx.Request):
        if request.url.host == "api.example.com":
            return httpx.Response(302, headers={"Location": "https://evil.example.org/x"})
        return json_response({"ok": True})

    with MockProvider(handler) as mp:
        client = SafeHttpClient(resolver=public_resolver())
        r = await client.request("GET", "https://api.example.com/a",
                                 auth_headers={"Authorization": "Bearer SECRET"},
                                 auth_query={"key": "SECRET"})
    assert r.status == 200
    assert mp.requests[0].headers.get("authorization") == "Bearer SECRET"
    assert "authorization" not in mp.requests[1].headers
    assert "key=" not in str(mp.requests[1].url)


async def test_credentials_only_sent_to_credential_hosts():
    with MockProvider(lambda r: json_response({})) as mp:
        client = SafeHttpClient(resolver=public_resolver())
        await client.request("GET", "https://other.example.com/", auth_headers={"Authorization": "Bearer S"},
                             credential_hosts=["api.example.com"])
    assert "authorization" not in mp.requests[0].headers


async def test_redirect_loop_is_capped():
    with MockProvider(lambda r: httpx.Response(302, headers={"Location": "https://example.com/again"})):
        client = SafeHttpClient(resolver=public_resolver())
        with pytest.raises(ToolError) as exc:
            await client.request("GET", "https://example.com/")
    assert exc.value.code == "too_many_redirects"


async def test_oversized_response_is_rejected():
    with MockProvider(lambda r: httpx.Response(200, content=b"x" * 5000)):
        client = SafeHttpClient(resolver=public_resolver())
        with pytest.raises(ToolError) as exc:
            await client.request("GET", "https://example.com/", max_bytes=1000)
    assert exc.value.code == "response_too_large"


async def test_timeout_maps_to_retryable_error():
    def handler(request):
        raise httpx.ReadTimeout("slow", request=request)

    with MockProvider(handler):
        client = SafeHttpClient(resolver=public_resolver())
        with pytest.raises(ToolError) as exc:
            await client.request("GET", "https://example.com/")
    assert exc.value.code == "timeout" and exc.value.retryable


@pytest.mark.parametrize("headers", [
    {"X-A": "ok\r\nInjected: 1"}, {"Bad Name": "x"}, {"Host": "evil"}, {"Authorization": "Bearer x"},
    {"Transfer-Encoding": "chunked"}, {"Cookie": "a=b"}, {"X-A\n": "x"},
])
async def test_header_injection_and_forbidden_headers(headers):
    with pytest.raises(ToolError):
        sanitize_request_headers(headers)


async def test_safe_headers_pass():
    assert sanitize_request_headers({"Accept": "application/json", "X-Req": "1"}) == {
        "Accept": "application/json", "X-Req": "1"}


async def test_private_networks_flag_ignored_in_production(monkeypatch):
    from app.core.config import get_settings

    s = get_settings()
    monkeypatch.setattr(s, "tool_http_allow_private_networks", True)
    monkeypatch.setattr(s, "environment", "production")
    assert net.private_networks_allowed() is False


async def test_host_allowlist_enforced():
    with pytest.raises(ToolError) as exc:
        await validate_target("https://evil.com/", resolver=public_resolver(), allowed_hosts=["api.github.com"])
    assert exc.value.code == "host_not_allowed"
