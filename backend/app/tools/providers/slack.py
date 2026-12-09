"""Slack Web API. Every call is restricted to the channel IDs configured on
the agent (``allowedChannels``); with no allow-list nothing is permitted."""

from __future__ import annotations

import re
from typing import Any

from app.tools.base import RISK_READ, RISK_WRITE, RetryPolicy, ToolContext, ToolError, ToolSpec
from app.tools.providers._common import clamp_int, pick, raise_for_status, require_credential
from app.tools.registry import register_tool

API = "https://slack.com/api/"
HOSTS = ["slack.com"]
_CHANNEL = re.compile(r"^[CGD][A-Z0-9]{6,}$")
_BROADCAST = re.compile(r"<!(channel|here|everyone)\b|@(channel|here|everyone)\b", re.I)


def _allowed(ctx: ToolContext) -> list[str]:
    allowed = [c for c in ctx.settings.get("allowedChannels") or [] if isinstance(c, str)]
    if not allowed:
        raise ToolError("channel_not_allowed", "No Slack channels are enabled for this agent")
    return allowed


def _check_channel(ctx: ToolContext, channel: str) -> None:
    if not _CHANNEL.fullmatch(channel):
        raise ToolError("invalid_argument", "channel must be a Slack channel ID (e.g. C0123456789)")
    if channel not in _allowed(ctx):
        raise ToolError("channel_not_allowed", "This channel is not enabled for this agent")


async def _call(ctx: ToolContext, method: str, *, params=None, body=None, http="GET"):
    creds = require_credential(ctx, "token")
    resp = await ctx.http.request(
        http, API + method, params=params, json_body=body, timeout=ctx.timeout_seconds,
        allowed_hosts=HOSTS, auth_headers={"Authorization": f"Bearer {creds['token']}"},
        credential_hosts=HOSTS,
    )
    raise_for_status(resp, provider="Slack")
    data = resp.json()
    if not data.get("ok"):
        err = str(data.get("error", "unknown_error"))[:60]
        raise ToolError("slack_" + re.sub(r"[^a-z0-9_]", "", err.lower()), f"Slack error: {err}",
                        retryable=err in {"ratelimited", "internal_error", "service_unavailable"})
    return data


def _chan(c: dict) -> dict:
    return pick(c, "id", "name", "is_private", "is_archived", "num_members", "topic", "purpose")


async def post_message(args, ctx):
    _check_channel(ctx, args["channel"])
    text = args["text"]
    if not ctx.settings.get("allowBroadcastMentions") and _BROADCAST.search(text):
        raise ToolError("broadcast_blocked", "Messages may not use @channel/@here/@everyone")
    data = await _call(ctx, "chat.postMessage", http="POST",
                       body={"channel": args["channel"], "text": text, "unfurl_links": False})
    return {"channel": data.get("channel"), "ts": data.get("ts")}


async def list_channels(args, ctx):
    allowed = _allowed(ctx)
    data = await _call(ctx, "conversations.list", params={
        "types": "public_channel,private_channel", "exclude_archived": "true",
        "limit": clamp_int(args.get("limit"), 200, 1, 1000)})
    return {"channels": [_chan(c) for c in data.get("channels", []) if c.get("id") in allowed]}


async def channel_info(args, ctx):
    _check_channel(ctx, args["channel"])
    data = await _call(ctx, "conversations.info", params={"channel": args["channel"]})
    return _chan(data.get("channel") or {})


def _validate_settings(settings: dict[str, Any]) -> None:
    ch = settings.get("allowedChannels")
    if ch is not None and not (isinstance(ch, list) and all(isinstance(c, str) and _CHANNEL.fullmatch(c) for c in ch)):
        raise ValueError("allowedChannels must be a list of Slack channel IDs")


SETTINGS = {"type": "object", "properties": {
    "allowedChannels": {"type": "array", "items": {"type": "string"}},
    "allowBroadcastMentions": {"type": "boolean"}}}
_CH = {"channel": {"type": "string", "maxLength": 32}}

for _key, _name, _desc, _props, _req, _h, _risk in [
    ("slack.post_message", "Send Slack message", "Post a message to an allowed Slack channel.",
     {**_CH, "text": {"type": "string", "minLength": 1, "maxLength": 4000}}, ["channel", "text"], post_message, RISK_WRITE),
    ("slack.list_channels", "List Slack channels", "List the Slack channels enabled for this agent.",
     {"limit": {"type": "integer", "minimum": 1, "maximum": 1000}}, [], list_channels, RISK_READ),
    ("slack.get_channel_info", "Get Slack channel info", "Retrieve information about an allowed channel.",
     _CH, ["channel"], channel_info, RISK_READ),
]:
    register_tool(ToolSpec(
        key=_key, name=_name, description=_desc, category="slack", version="1.0.0", provider="slack",
        input_schema={"type": "object", "additionalProperties": False, "required": _req, "properties": _props},
        risk=_risk, settings_schema=SETTINGS, validate_settings=_validate_settings, handler=_h,
        retry=RetryPolicy(max_attempts=2 if _risk == RISK_READ else 1),
        docs="Uses the Slack Web API with a bot token. Channels must be listed by ID in the agent's allowedChannels.",
    ))
