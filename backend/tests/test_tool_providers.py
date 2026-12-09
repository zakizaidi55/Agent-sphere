"""Provider tools executed through the real runtime with mocked HTTP
providers. These verify request shaping, auth injection, restrictions and
error mapping; they do NOT prove live provider access (see docs)."""

import asyncio

import httpx
import pytest

from app.core.config import get_settings
from tests.tool_helpers import BASE, MockProvider, create_connection, json_response

pytestmark = pytest.mark.asyncio


async def run_tool(client, key, args, *, connection_id=None, settings=None, access="read_only"):
    r = await client.post(f"{BASE}/tools/{key}/test", json={
        "connectionId": connection_id, "arguments": args, "settings": settings or {}, "access": access})
    assert r.status_code == 200, r.text
    return r.json()


# ------------------------------------------------------------------ GitHub


async def test_github_list_repos_uses_official_api_and_bearer_auth(client):
    c = await create_connection(client, credentials={"token": "ghp_abcdef123456"})

    def h(request: httpx.Request):
        assert request.url.host == "api.github.com" and request.url.path == "/user/repos"
        assert request.headers["authorization"] == "Bearer ghp_abcdef123456"
        assert request.headers["x-github-api-version"]
        return json_response([{"id": 1, "full_name": "octo/hello", "private": False, "secret_field": "x"}])

    with MockProvider(h):
        out = await run_tool(client, "github.list_repos", {}, connection_id=c["id"])
    assert out["status"] == "succeeded"
    repos = out["result"]["repositories"]
    assert repos[0]["full_name"] == "octo/hello" and "secret_field" not in repos[0]
    assert "ghp_abcdef" not in str(out)


async def test_github_issue_and_pr_reads(client):
    c = await create_connection(client)

    def h(request):
        p = request.url.path
        if p.endswith("/issues"):
            return json_response([{"number": 1, "title": "bug", "state": "open", "user": {"login": "a"}, "labels": []},
                                  {"number": 2, "title": "a PR", "pull_request": {}, "user": {"login": "b"}, "labels": []}])
        if p.endswith("/pulls"):
            return json_response([{"number": 5, "title": "pr", "state": "open", "user": {"login": "z"},
                                   "head": {"ref": "feat"}, "base": {"ref": "main"}}])
        if p.endswith("/pulls/5"):
            return json_response({"number": 5, "title": "pr", "state": "open", "user": {"login": "z"},
                                  "head": {"ref": "feat"}, "base": {"ref": "main"}, "additions": 3, "changed_files": 1})
        return json_response({"id": 9, "full_name": "o/r"})

    with MockProvider(h):
        issues = await run_tool(client, "github.list_issues", {"owner": "o", "repo": "r"}, connection_id=c["id"])
        prs = await run_tool(client, "github.list_pull_requests", {"owner": "o", "repo": "r"}, connection_id=c["id"])
        pr = await run_tool(client, "github.get_pull_request", {"owner": "o", "repo": "r", "number": 5}, connection_id=c["id"])
        repo = await run_tool(client, "github.get_repo", {"owner": "o", "repo": "r"}, connection_id=c["id"])
    assert [i["number"] for i in issues["result"]["issues"]] == [1]  # PRs filtered out
    assert prs["result"]["pullRequests"][0]["head"] == "feat"
    assert pr["result"]["additions"] == 3 and repo["result"]["full_name"] == "o/r"


async def test_github_create_issue_requires_explicit_write_access(client):
    c = await create_connection(client)
    args = {"owner": "o", "repo": "r", "title": "T", "body": "B"}
    with MockProvider(lambda r: json_response({"number": 7, "title": "T", "labels": [], "user": {}})) as mp:
        denied = await run_tool(client, "github.create_issue", args, connection_id=c["id"])
        assert denied["status"] == "error" and denied["error"]["code"] == "write_not_permitted"
        assert mp.requests == []
        ok = await run_tool(client, "github.create_issue", args, connection_id=c["id"], access="read_write")
    assert ok["status"] == "succeeded" and ok["result"]["number"] == 7
    assert mp.requests[0].method == "POST" and b'"title":"T"' in mp.requests[0].content.replace(b" ", b"")


async def test_github_repo_allowlist_and_path_injection(client):
    c = await create_connection(client)
    with MockProvider(lambda r: json_response({})) as mp:
        out = await run_tool(client, "github.get_repo", {"owner": "o", "repo": "secret"}, connection_id=c["id"],
                             settings={"allowedRepos": ["o/public"]})
        assert out["error"]["code"] == "repo_not_allowed"
        out = await run_tool(client, "github.get_repo", {"owner": "../admin", "repo": "x"}, connection_id=c["id"])
        assert out["error"]["code"] == "invalid_argument"
    assert mp.requests == []


async def test_github_error_mapping_without_leaking_provider_body(client):
    c = await create_connection(client)
    with MockProvider(lambda r: httpx.Response(401, json={"message": "Bad credentials ghp_LEAK"})):
        out = await run_tool(client, "github.list_repos", {}, connection_id=c["id"])
    assert out["error"]["code"] == "auth_failed" and "LEAK" not in str(out)
    with MockProvider(lambda r: httpx.Response(404, json={})):
        out = await run_tool(client, "github.get_repo", {"owner": "o", "repo": "r"}, connection_id=c["id"])
    assert out["error"]["code"] == "not_found"


async def test_read_tools_retry_transient_errors_but_writes_do_not(client):
    c = await create_connection(client)
    calls = {"n": 0}

    def flaky(request):
        calls["n"] += 1
        return httpx.Response(503) if calls["n"] == 1 else json_response([])

    with MockProvider(flaky):
        out = await run_tool(client, "github.list_repos", {}, connection_id=c["id"])
    assert out["status"] == "succeeded" and calls["n"] == 2

    calls["n"] = 0
    with MockProvider(lambda r: (calls.__setitem__("n", calls["n"] + 1), httpx.Response(503))[1]):
        out = await run_tool(client, "github.create_issue", {"owner": "o", "repo": "r", "title": "t"},
                             connection_id=c["id"], access="read_write")
    assert out["status"] == "error" and calls["n"] == 1  # never re-sent

    hist = (await client.get(f"{BASE}/tool-executions?toolKey=github.list_repos")).json()["items"]
    assert hist[0]["attempts"] == 2


# ------------------------------------------------------------------- Slack


async def test_slack_post_message_enforces_channel_allowlist(client):
    c = await create_connection(client, provider="slack", credentials={"token": "xoxb-1234-secret"})
    s = {"allowedChannels": ["C0123456789"]}

    def h(request):
        assert request.url.host == "slack.com" and request.headers["authorization"] == "Bearer xoxb-1234-secret"
        return json_response({"ok": True, "channel": "C0123456789", "ts": "1.2"})

    with MockProvider(h) as mp:
        ok = await run_tool(client, "slack.post_message", {"channel": "C0123456789", "text": "hi"},
                            connection_id=c["id"], settings=s, access="read_write")
        assert ok["status"] == "succeeded" and ok["result"]["ts"] == "1.2"
        n = len(mp.requests)
        other = await run_tool(client, "slack.post_message", {"channel": "C9999999999", "text": "hi"},
                               connection_id=c["id"], settings=s, access="read_write")
        none = await run_tool(client, "slack.post_message", {"channel": "C0123456789", "text": "hi"},
                              connection_id=c["id"], settings={}, access="read_write")
        ro = await run_tool(client, "slack.post_message", {"channel": "C0123456789", "text": "hi"},
                            connection_id=c["id"], settings=s)
        mass = await run_tool(client, "slack.post_message", {"channel": "C0123456789", "text": "<!channel> hi"},
                              connection_id=c["id"], settings=s, access="read_write")
        assert len(mp.requests) == n
    assert other["error"]["code"] == "channel_not_allowed" and none["error"]["code"] == "channel_not_allowed"
    assert ro["error"]["code"] == "write_not_permitted" and mass["error"]["code"] == "broadcast_blocked"


async def test_slack_channel_listing_is_filtered_and_errors_mapped(client):
    c = await create_connection(client, provider="slack", credentials={"token": "xoxb-1"})
    s = {"allowedChannels": ["C0123456789"]}
    with MockProvider(lambda r: json_response({"ok": True, "channels": [
            {"id": "C0123456789", "name": "general"}, {"id": "C0000000001", "name": "private-stuff"}]})):
        out = await run_tool(client, "slack.list_channels", {}, connection_id=c["id"], settings=s)
    assert [x["name"] for x in out["result"]["channels"]] == ["general"]
    with MockProvider(lambda r: json_response({"ok": False, "error": "not_in_channel"})):
        out = await run_tool(client, "slack.get_channel_info", {"channel": "C0123456789"}, connection_id=c["id"], settings=s)
    assert out["error"]["code"] == "slack_not_in_channel"


# -------------------------------------------------------------- Web search


async def test_web_search_returns_structured_results(client):
    c = await create_connection(client, provider="brave_search", credentials={"api_key": "BSA-key-0001"})

    def h(request):
        assert request.headers["x-subscription-token"] == "BSA-key-0001" and request.url.params["q"] == "agents"
        return json_response({"web": {"results": [
            {"title": "T1", "url": "https://a.example/1", "description": "d1"}, {"title": "no url"}]}})

    with MockProvider(h):
        out = await run_tool(client, "search.web", {"query": "agents", "count": 3}, connection_id=c["id"])
    assert out["result"]["results"] == [{"title": "T1", "url": "https://a.example/1", "snippet": "d1"}]


# ------------------------------------------------------------ Google Drive


async def test_gdrive_list_get_read_and_folder_restriction(client):
    c = await create_connection(client, provider="google_drive", auth_type="api_key",
                                credentials={"access_token": "ya29.token-0001"})
    s = {"allowedFolderIds": ["folderAAAAA"]}
    files = {
        "docAAAAAA": {"id": "docAAAAAA", "name": "Plan", "mimeType": "application/vnd.google-apps.document", "parents": ["folderAAAAA"]},
        "secretBBB": {"id": "secretBBB", "name": "Salaries", "mimeType": "text/plain", "parents": ["folderOther"]},
    }

    def h(request):
        assert request.headers["authorization"] == "Bearer ya29.token-0001"
        p = request.url.path
        if p == "/drive/v3/files":
            assert "folderAAAAA" in request.url.params["q"]
            return json_response({"files": [files["docAAAAAA"]]})
        if p.endswith("/export"):
            assert request.url.params["mimeType"] == "text/plain"
            return httpx.Response(200, text="Hello doc", headers={"content-type": "text/plain"})
        fid = p.rsplit("/", 1)[1]
        return json_response(files[fid])

    with MockProvider(h):
        lst = await run_tool(client, "gdrive.list_files", {"nameContains": "Pl'an"}, connection_id=c["id"], settings=s)
        meta = await run_tool(client, "gdrive.get_file", {"fileId": "docAAAAAA"}, connection_id=c["id"], settings=s)
        read = await run_tool(client, "gdrive.read_file", {"fileId": "docAAAAAA"}, connection_id=c["id"], settings=s)
        denied = await run_tool(client, "gdrive.read_file", {"fileId": "secretBBB"}, connection_id=c["id"], settings=s)
        bad = await run_tool(client, "gdrive.get_file", {"fileId": "../x"}, connection_id=c["id"], settings=s)
        folder = await run_tool(client, "gdrive.list_files", {"folderId": "folderOther"}, connection_id=c["id"], settings=s)
    assert lst["result"]["files"][0]["name"] == "Plan" and meta["result"]["id"] == "docAAAAAA"
    assert read["result"]["content"] == "Hello doc"
    assert denied["error"]["code"] == "file_not_allowed" and bad["error"]["code"] == "invalid_argument"
    assert folder["error"]["code"] == "file_not_allowed"


async def test_gdrive_unsupported_binary_types_are_not_read(client):
    c = await create_connection(client, provider="google_drive", auth_type="api_key", credentials={"access_token": "t0000001"})
    with MockProvider(lambda r: json_response({"id": "pdfAAAAAA", "name": "x.pdf", "mimeType": "application/pdf"})):
        out = await run_tool(client, "gdrive.read_file", {"fileId": "pdfAAAAAA"}, connection_id=c["id"])
    assert out["error"]["code"] == "unsupported_type"


# ----------------------------------------------------------------- HTTP tool


async def _http_conn(client, **kw):
    return await create_connection(client, provider="http", auth_type=kw.pop("auth_type", "bearer"),
                                   credentials=kw.pop("credentials", {"token": "api-token-0001"}),
                                   config={"allowedHosts": ["api.example.com"]}, **kw)


async def test_http_tool_methods_json_body_and_auth(client):
    c = await _http_conn(client)

    def h(request):
        assert request.headers["authorization"] == "Bearer api-token-0001"
        return json_response({"echo": request.method, "q": dict(request.url.params)})

    with MockProvider(h) as mp:
        got = await run_tool(client, "http.request", {"url": "https://api.example.com/v1/x", "query": {"a": "1"}},
                             connection_id=c["id"], settings={"allowedHosts": ["api.example.com"]})
        for method in ("POST", "PUT", "PATCH", "DELETE"):
            r = await run_tool(client, "http.request", {"method": method, "url": "https://api.example.com/v1/x", "json": {"k": 1}},
                               connection_id=c["id"], access="read_write",
                               settings={"allowedHosts": ["api.example.com"], "allowedMethods": [method]})
            assert r["status"] == "succeeded", r
    assert got["result"]["body"] == {"echo": "GET", "q": {"a": "1"}}
    assert [r.method for r in mp.requests] == ["GET", "POST", "PUT", "PATCH", "DELETE"]


async def test_http_tool_write_methods_need_write_access_and_enabled_method(client):
    c = await _http_conn(client)
    s = {"allowedHosts": ["api.example.com"]}
    with MockProvider(lambda r: json_response({})) as mp:
        a = await run_tool(client, "http.request", {"method": "POST", "url": "https://api.example.com/x"},
                           connection_id=c["id"], settings=s)
        b = await run_tool(client, "http.request", {"method": "POST", "url": "https://api.example.com/x"},
                           connection_id=c["id"], settings=s, access="read_write")
    assert a["error"]["code"] == "write_not_permitted" and b["error"]["code"] == "method_not_allowed"
    assert mp.requests == []


async def test_http_tool_credentials_never_sent_to_unlisted_hosts(client):
    c = await _http_conn(client)
    with MockProvider(lambda r: json_response({})) as mp:
        out = await run_tool(client, "http.request", {"url": "https://evil.example.org/steal"}, connection_id=c["id"])
    assert out["error"]["code"] == "credential_host_mismatch" and mp.requests == []


async def test_http_tool_variants_of_auth(client):
    seen = {}

    def h(request):
        seen["headers"], seen["url"] = dict(request.headers), str(request.url)
        return json_response({})

    cases = [("basic", {"username": "u", "password": "p"}, lambda: seen["headers"]["authorization"].startswith("Basic ")),
             ("api_key_header", {"header_name": "X-Api-Key", "value": "k1"}, lambda: seen["headers"]["x-api-key"] == "k1"),
             ("api_key_query", {"param_name": "key", "value": "k2"}, lambda: "key=k2" in seen["url"])]
    for auth_type, creds, check in cases:
        c = await _http_conn(client, auth_type=auth_type, credentials=creds)
        with MockProvider(h):
            out = await run_tool(client, "http.request", {"url": "https://api.example.com/p"}, connection_id=c["id"])
        assert out["status"] == "succeeded" and check()


async def test_http_tool_blocks_ssrf_targets_and_bad_headers(client):
    c = await create_connection(client, provider="http", auth_type="none", credentials={},
                                config={"allowedHosts": ["169.254.169.254", "localhost", "internal.example.com"]})
    s = {}
    with MockProvider(lambda r: json_response({})) as mp:
        for url, code in [("http://169.254.169.254/latest/meta-data/", "blocked_address"),
                          ("http://localhost:8000/", "blocked_host"), ("file:///etc/passwd", "blocked_scheme"),
                          ("http://127.0.0.1/", "blocked_address")]:
            out = await run_tool(client, "http.request", {"url": url}, connection_id=c["id"], settings=s)
            assert out["error"]["code"] in {code, "blocked_port"}, (url, out)
        bad = await run_tool(client, "http.request", {"url": "https://example.com/", "headers": {"X": "a\r\nB: c"}},
                             connection_id=c["id"])
        assert bad["error"]["code"] in {"invalid_header", "host_not_allowed", "invalid_arguments"}
    assert mp.requests == []


async def test_http_tool_response_limits_and_binary_handling(client):
    c = await create_connection(client, provider="http", auth_type="none", credentials={},
                                config={"allowedHosts": ["api.example.com"]})
    with MockProvider(lambda r: httpx.Response(200, content=b"\x00" * 100, headers={"content-type": "image/png"})):
        out = await run_tool(client, "http.request", {"url": "https://api.example.com/i.png"}, connection_id=c["id"])
    assert "binary content omitted" in out["result"]["body"]
    get_settings().tool_max_response_bytes  # sanity
    from app.tools import net

    with MockProvider(lambda r: httpx.Response(200, content=b"x" * 3_000_000, headers={"content-type": "text/plain"})):
        out = await run_tool(client, "http.request", {"url": "https://api.example.com/big"}, connection_id=c["id"])
    assert out["error"]["code"] == "response_too_large"
    assert net  # imported for clarity


# --------------------------------------------------------------------- Email


async def test_email_validation_and_restrictions(client, monkeypatch):
    from app.tools.providers import email_tool as et

    sent = []
    monkeypatch.setattr(et, "_send_blocking", lambda creds, cfg, ip, msg, timeout: sent.append(msg))

    async def fake_resolve(host, port):
        return "93.184.216.34"

    monkeypatch.setattr(et, "_resolve_smtp", fake_resolve)
    import app.services.connections as cs  # noqa: F401

    c = await create_connection(client, provider="smtp", auth_type="smtp",
                                credentials={"host": "smtp.example.com", "port": 587, "username": "u", "password": "pw"},
                                config={"fromAddress": "bot@corp.example"})
    s = {"allowedRecipientDomains": ["corp.example"], "internalDomains": ["corp.example"]}
    ok_args = {"to": ["alice@corp.example"], "subject": "Hello", "body": "Body text"}

    ok = await run_tool(client, "email.send", ok_args, connection_id=c["id"], settings=s, access="read_write")
    assert ok["status"] == "succeeded" and ok["result"]["accepted"] == ["alice@corp.example"]
    assert sent[0]["From"] == "bot@corp.example" and sent[0]["Subject"] == "Hello"

    for args, code in [
        ({**ok_args, "to": ["mallory@evil.example"]}, "recipient_not_allowed"),
        ({**ok_args, "to": ["not-an-address"]}, "invalid_argument"),
        ({**ok_args, "to": ["a@corp.example\nBcc: x@evil.example"]}, "invalid_argument"),
        ({**ok_args, "subject": "Hi\r\nBcc: x@evil.example"}, "invalid_argument"),
        ({**ok_args, "to": ["Alice <alice@corp.example>"]}, "invalid_argument"),
        ({**ok_args, "body": "   "}, "invalid_argument"),
    ]:
        out = await run_tool(client, "email.send", args, connection_id=c["id"], settings=s, access="read_write")
        assert out["status"] == "error" and out["error"]["code"] in {code, "invalid_arguments"}, (args, out)
    assert len(sent) == 1
    ro = await run_tool(client, "email.send", ok_args, connection_id=c["id"], settings=s)
    assert ro["error"]["code"] == "write_not_permitted"


async def test_email_approval_policy_flags_external_recipients():
    from app.tools.providers.email_tool import approval_policy

    s = {"internalDomains": ["corp.example"]}
    assert approval_policy({"to": ["a@corp.example"]}, s) is None
    assert "external" in approval_policy({"to": ["a@corp.example", "b@other.com"]}, s)
    assert approval_policy({"to": ["a@corp.example"], "cc": ["x@gmail.com"]}, s)
    assert approval_policy({"to": ["a@corp.example"]}, {})  # no internal domains => all external


class _SmtpSink:
    """Minimal real SMTP server (asyncio) used to prove genuine SMTP delivery."""

    def __init__(self):
        self.messages: list[dict] = []
        self.auth = None

    async def handle(self, reader, writer):
        async def send(line):
            writer.write((line + "\r\n").encode())
            await writer.drain()

        await send("220 sink ESMTP")
        mail = {"rcpt": [], "data": b""}
        while True:
            line = (await reader.readline()).decode().strip()
            if not line:
                break
            cmd = line.upper()
            if cmd.startswith("EHLO") or cmd.startswith("HELO"):
                writer.write(b"250-sink\r\n250 AUTH PLAIN LOGIN\r\n")
                await writer.drain()
            elif cmd.startswith("AUTH PLAIN"):
                self.auth = line
                await send("235 ok")
            elif cmd.startswith("MAIL FROM"):
                mail["from"] = line
                await send("250 ok")
            elif cmd.startswith("RCPT TO"):
                mail["rcpt"].append(line)
                await send("250 ok")
            elif cmd == "DATA":
                await send("354 go")
                data = b""
                while not data.endswith(b"\r\n.\r\n"):
                    data += await reader.readline()
                mail["data"] = data
                self.messages.append(mail)
                await send("250 queued")
            elif cmd.startswith("NOOP"):
                await send("250 ok")
            elif cmd == "QUIT":
                await send("221 bye")
                break
            else:
                await send("250 ok")
        writer.close()


async def test_email_really_delivers_over_smtp_to_a_local_server(client, monkeypatch):
    """Genuine SMTP protocol delivery against a local sink (private networks
    explicitly enabled for this test only)."""
    sink = _SmtpSink()
    server = await asyncio.start_server(sink.handle, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    s = get_settings()
    monkeypatch.setattr(s, "tool_http_allow_private_networks", True)
    c = await create_connection(client, provider="smtp", auth_type="smtp",
                                credentials={"host": "127.0.0.1", "port": port, "security": "none",
                                             "username": "user", "password": "pw"},
                                config={"fromAddress": "bot@corp.example"})
    async with server:
        out = await run_tool(client, "email.send",
                             {"to": ["alice@corp.example"], "subject": "Real mail", "body": "It works"},
                             connection_id=c["id"], access="read_write")
        health = await client.post(f"{BASE}/integrations/{c['id']}/test")
    assert out["status"] == "succeeded", out
    assert len(sink.messages) == 1
    raw = sink.messages[0]["data"].decode()
    assert "Subject: Real mail" in raw and "It works" in raw and "alice@corp.example" in sink.messages[0]["rcpt"][0]
    assert health.json()["ok"] is True
    # and with private networks disabled (the default) the same host is refused
    monkeypatch.setattr(s, "tool_http_allow_private_networks", False)
    out = await run_tool(client, "email.send", {"to": ["a@corp.example"], "subject": "x", "body": "y"},
                         connection_id=c["id"], access="read_write")
    assert out["error"]["code"] == "blocked_address"
