import pytest

from app.core import crypto
from app.core.crypto import CryptoError, decrypt_json, encrypt_json, re_encrypt
from app.tools.base import ToolSpec
from app.tools.registry import (
    ToolRegistrationError,
    get_tool,
    list_tools,
    register_tool,
    unregister_tool,
    validate_args,
    validate_output,
)

from tests.tool_helpers import BASE

pytestmark = pytest.mark.asyncio


async def _noop(args, ctx):
    return {"ok": True}


def _spec(key="demo.echo", **kw):
    base = dict(
        key=key, name="Echo", description="d", category="demo", version="1.0.0",
        input_schema={"type": "object", "required": ["msg"], "additionalProperties": False,
                      "properties": {"msg": {"type": "string", "maxLength": 5}}},
        handler=_noop,
    )
    base.update(kw)
    return ToolSpec(**base)


async def test_builtin_tools_registered_with_metadata():
    keys = {t.key for t in list_tools()}
    assert {"http.request", "github.list_repos", "github.create_issue", "slack.post_message",
            "email.send", "gdrive.read_file", "search.web"} <= keys
    spec = get_tool("github.create_issue")
    assert spec.risk == "write" and spec.version and spec.input_schema["type"] == "object"
    assert get_tool("email.send").availability()["status"] == "requires_connection"


async def test_register_discover_and_reject_bad_tools():
    register_tool(_spec())
    try:
        assert get_tool("demo.echo") is not None
        assert [t.key for t in list_tools(category="demo")] == ["demo.echo"]
        with pytest.raises(ToolRegistrationError):
            register_tool(_spec())  # duplicate
        with pytest.raises(ToolRegistrationError):
            register_tool(_spec(key="BadKey"))
        with pytest.raises(ToolRegistrationError):
            register_tool(_spec(key="demo.bad", input_schema={"type": "object", "properties": {"x": {"type": "nope"}}}))
    finally:
        unregister_tool("demo.echo")


async def test_input_and_output_schema_validation():
    spec = _spec(output_schema={"type": "object", "required": ["ok"]})
    assert validate_args(spec, {"msg": "hi"}) == []
    errs = validate_args(spec, {"msg": "toolongvalue", "extra": 1})
    assert errs and all("toolongvalue" not in e for e in errs)  # values never echoed
    assert validate_args(spec, "not-an-object")
    assert validate_output(spec, {"ok": True}) is None
    assert validate_output(spec, {}) is not None


async def test_catalog_api_lists_tools_and_details(client):
    r = await client.get(f"{BASE}/tools")
    assert r.status_code == 200
    body = r.json()
    assert any(t["key"] == "http.request" for t in body["tools"])
    assert "github" in body["categories"]
    d = await client.get(f"{BASE}/tools/slack.post_message")
    assert d.status_code == 200 and d.json()["risk"] == "write"
    assert (await client.get(f"{BASE}/tools/nope.nothing")).status_code == 404


# ---------------------------------------------------------------- crypto


async def test_credentials_encrypt_decrypt_and_binding():
    token = encrypt_json({"token": "s3cret"}, context="t1:c1")
    assert "s3cret" not in token
    assert decrypt_json(token, context="t1:c1") == {"token": "s3cret"}
    with pytest.raises(CryptoError):  # moved to another tenant/connection
        decrypt_json(token, context="t2:c1")
    with pytest.raises(CryptoError):
        decrypt_json(token[:-3] + "abc", context="t1:c1")


async def test_key_rotation_keeps_old_ciphertext_readable(monkeypatch):
    from app.core.config import get_settings

    old, new = crypto.generate_key(), crypto.generate_key()
    s = get_settings()
    monkeypatch.setattr(s, "integration_encryption_keys", old)
    token = encrypt_json({"a": 1}, context="x")
    monkeypatch.setattr(s, "integration_encryption_keys", f"{new},{old}")
    assert decrypt_json(token, context="x") == {"a": 1}  # old key still decrypts
    rotated = re_encrypt(token, context="x")
    monkeypatch.setattr(s, "integration_encryption_keys", new)  # old key retired
    assert decrypt_json(rotated, context="x") == {"a": 1}
    with pytest.raises(CryptoError):
        decrypt_json(token, context="x")


async def test_missing_key_outside_development_is_an_error(monkeypatch):
    from app.core.config import get_settings

    s = get_settings()
    monkeypatch.setattr(s, "integration_encryption_keys", None)
    monkeypatch.setattr(s, "environment", "production")
    with pytest.raises(RuntimeError):
        encrypt_json({}, context="x")
