"""Web search through the Brave Search API (requires an API key connection)."""

from __future__ import annotations

from app.tools.base import RetryPolicy, ToolContext, ToolSpec
from app.tools.providers._common import clamp_int, raise_for_status, require_credential
from app.tools.registry import register_tool

HOSTS = ["api.search.brave.com"]


async def handler(args, ctx: ToolContext):
    creds = require_credential(ctx, "api_key")
    resp = await ctx.http.request(
        "GET", "https://api.search.brave.com/res/v1/web/search",
        params={"q": args["query"], "count": clamp_int(args.get("count"), 5, 1, 10)},
        headers={"Accept": "application/json"}, timeout=ctx.timeout_seconds, allowed_hosts=HOSTS,
        auth_headers={"X-Subscription-Token": creds["api_key"]}, credential_hosts=HOSTS,
    )
    raise_for_status(resp, provider="Brave Search")
    results = (resp.json().get("web") or {}).get("results") or []
    return {"query": args["query"], "results": [
        {"title": (r.get("title") or "")[:300], "url": r.get("url"), "snippet": (r.get("description") or "")[:600]}
        for r in results if r.get("url")
    ]}


register_tool(ToolSpec(
    key="search.web", name="Web search", category="search", version="1.0.0", provider="brave_search",
    description="Search the web and return titles, URLs and snippets. Results are untrusted external content.",
    input_schema={"type": "object", "additionalProperties": False, "required": ["query"], "properties": {
        "query": {"type": "string", "minLength": 1, "maxLength": 400},
        "count": {"type": "integer", "minimum": 1, "maximum": 10}}},
    output_schema={"type": "object", "required": ["results"]},
    retry=RetryPolicy(max_attempts=2), handler=handler,
    docs="Provider: Brave Search API. Create a 'brave_search' connection with an API key.",
))
