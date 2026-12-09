from __future__ import annotations

import json
import uuid
from typing import Any
from unittest.mock import patch

import httpx
from langchain_core.messages import AIMessage

import app.tools.providers  # noqa: F401  (load providers before resolver patching)
from app.tools import net

BASE = "/api/v1"


def public_resolver(mapping: dict[str, list[str]] | None = None):
    """Resolver stub: hostnames map to given IPs (default: a public IP)."""
    mapping = mapping or {}

    async def _resolve(host: str, port: int) -> list[str]:
        return mapping.get(host, ["93.184.216.34"])

    return _resolve


class MockProvider:
    """Records requests and answers from a handler(request)->httpx.Response."""

    def __init__(self, handler):
        self.requests: list[httpx.Request] = []
        self._handler = handler

    def __enter__(self):
        def transport():
            def _h(request: httpx.Request) -> httpx.Response:
                self.requests.append(request)
                return self._handler(request)

            return httpx.MockTransport(_h)

        net.set_transport_factory(transport)
        # Make the default resolver public for every host in tests.
        self._p = patch("app.tools.net.default_resolver", new=public_resolver())
        self._p.start()
        return self

    def __exit__(self, *exc):
        self._p.stop()
        net.set_transport_factory(None)


def json_response(data: Any, status: int = 200) -> httpx.Response:
    return httpx.Response(status, json=data)


class ScriptedChat:
    """Fake chat model: returns the scripted AIMessages in order."""

    def __init__(self, script: list[AIMessage]):
        self.script = list(script)
        self.calls: list[list] = []

    def bind_tools(self, tools):
        self.tools = tools
        return self

    async def ainvoke(self, messages):
        self.calls.append(list(messages))
        return self.script.pop(0)


def ai_call(name: str, args: dict, call_id: str | None = None) -> AIMessage:
    return AIMessage(content="", tool_calls=[
        {"id": call_id or f"call_{uuid.uuid4().hex[:8]}", "name": name, "args": args, "type": "tool_call"}])


def ai_text(text: str) -> AIMessage:
    return AIMessage(content=text)


def agent_payload(tools: list[dict]) -> dict:
    return {
        "name": f"Tool Agent {uuid.uuid4().hex[:6]}",
        "version": {
            "system_prompt": "You are helpful", "model_provider": "openai", "model_name": "gpt-4o-mini",
            "configuration": {"user_prompt": "Perform the assigned task."},
            "tools": tools,
        },
    }


async def create_connection(client, provider="github", name=None, auth_type="api_key", credentials=None, **extra):
    body = {"provider": provider, "name": name or f"{provider}-{uuid.uuid4().hex[:5]}", "authType": auth_type,
            "credentials": credentials or {"token": "ghp_supersecrettoken1234"}, **extra}
    r = await client.post(f"{BASE}/integrations", json=body)
    assert r.status_code == 201, r.text
    return r.json()


async def create_published_agent(client, tools: list[dict]) -> str:
    r = await client.post(f"{BASE}/agents", json=agent_payload(tools))
    assert r.status_code == 201, r.text
    agent_id = r.json()["agent"]["id"]
    p = await client.post(f"{BASE}/agents/{agent_id}/publish")
    assert p.status_code == 200, p.text
    return agent_id


def tool_cfg(key: str, *, connection_id=None, write=False, settings=None, approval=None, limits=None) -> dict:
    cfg: dict[str, Any] = {}
    if connection_id:
        cfg["connectionId"] = connection_id
    if settings:
        cfg["settings"] = settings
    if approval:
        cfg["approval"] = approval
    if limits:
        cfg["limits"] = limits
    return {"tool_key": key, "permissions": ["read", "write"] if write else ["read"], "configuration": cfg}


def dump(x) -> str:
    return json.dumps(x)
