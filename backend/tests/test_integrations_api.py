import uuid
from unittest.mock import patch

import httpx
import pytest
from sqlalchemy import select

from app.core.config import get_settings
from app.models.integration import IntegrationConnection
from app.services import oauth

from tests.approval_helpers import add_member
from tests.tool_helpers import BASE, MockProvider, create_connection, json_response

pytestmark = pytest.mark.asyncio


async def test_connection_never_returns_secrets_and_is_encrypted_at_rest(client, db_session):
    conn = await create_connection(client, credentials={"token": "ghp_TOPSECRETVALUE9999"})
    assert "ghp_TOPSECRETVALUE9999" not in str(conn)
    assert conn["secretHint"] == "…9999" and conn["status"] == "active" and conn["scope"] == "tenant"
    assert "credentials" not in conn and "encryptedCredentials" not in conn

    for url in (f"{BASE}/integrations", f"{BASE}/integrations/{conn['id']}"):
        assert "TOPSECRETVALUE" not in (await client.get(url)).text

    async with db_session() as s:
        row = (await s.execute(select(IntegrationConnection))).scalar_one()
        assert "TOPSECRETVALUE" not in row.encrypted_credentials
        assert row.encrypted_credentials.startswith("gAAAA")  # Fernet token


async def test_validation_and_duplicates(client):
    r = await client.post(f"{BASE}/integrations", json={"provider": "github", "name": "x", "authType": "api_key", "credentials": {}})
    assert r.status_code == 422
    r = await client.post(f"{BASE}/integrations", json={"provider": "nope", "name": "x", "authType": "api_key", "credentials": {"a": "b"}})
    assert r.status_code == 422
    # http connections must pin the hosts the credential may be sent to
    r = await client.post(f"{BASE}/integrations", json={"provider": "http", "name": "h", "authType": "bearer", "credentials": {"token": "t"}})
    assert r.status_code == 422
    await create_connection(client, name="dup")
    r = await client.post(f"{BASE}/integrations", json={"provider": "github", "name": "dup", "authType": "api_key", "credentials": {"token": "t"}})
    assert r.status_code == 409


async def test_rotation_replaces_secret_and_revocation_destroys_it(client, db_session):
    conn = await create_connection(client, credentials={"token": "old-token-0001"})
    rot = await client.post(f"{BASE}/integrations/{conn['id']}/rotate", json={"credentials": {"token": "new-token-0002"}})
    assert rot.status_code == 200
    body = rot.json()
    assert body["secretHint"] == "…0002" and body["rotatedAt"] and "new-token" not in rot.text

    from app.core.crypto import decrypt_json

    async with db_session() as s:
        row = (await s.execute(select(IntegrationConnection))).scalar_one()
        assert decrypt_json(row.encrypted_credentials, context=f"{row.tenant_id}:{row.id}") == {"token": "new-token-0002"}

    assert (await client.delete(f"{BASE}/integrations/{conn['id']}")).status_code == 204
    async with db_session() as s:
        row = (await s.execute(select(IntegrationConnection))).scalar_one()
        assert row.status == "revoked" and row.revoked_at
        assert decrypt_json(row.encrypted_credentials, context=f"{row.tenant_id}:{row.id}") == {}
    again = await client.post(f"{BASE}/integrations/{conn['id']}/rotate", json={"credentials": {"token": "x"}})
    assert again.status_code == 409
    # the name is free again after revocation
    await create_connection(client, name=conn["name"])


async def test_tenant_isolation_of_connections(client, make_tenant, as_tenant):
    conn = await create_connection(client)
    t2, u2, r2 = await make_tenant("tenant-b", "b@example.com")
    as_tenant(t2, u2, r2)
    assert (await client.get(f"{BASE}/integrations")).json()["items"] == []
    assert (await client.get(f"{BASE}/integrations/{conn['id']}")).status_code == 404
    assert (await client.delete(f"{BASE}/integrations/{conn['id']}")).status_code == 404
    r = await client.post(f"{BASE}/integrations/{conn['id']}/rotate", json={"credentials": {"token": "x"}})
    assert r.status_code == 404


async def test_user_scoped_connection_is_private_to_its_owner(client, db_session, as_tenant):
    from tests.approval_helpers import exec_tenant  # noqa: F401

    conn = await create_connection(client, scope="user")
    assert conn["scope"] == "user"
    async with db_session() as s:
        row = (await s.execute(select(IntegrationConnection))).scalar_one()
        tenant_id = row.tenant_id
    other_id, other_role = await add_member(db_session, tenant_id, "admin", "other@example.com")
    as_tenant(tenant_id, other_id, other_role)
    assert (await client.get(f"{BASE}/integrations")).json()["items"] == []
    assert (await client.get(f"{BASE}/integrations/{conn['id']}")).status_code == 404


async def test_rbac_viewer_cannot_manage_member_cannot_create(client, db_session, as_tenant):
    conn = await create_connection(client)
    async with db_session() as s:
        tenant_id = (await s.execute(select(IntegrationConnection.tenant_id))).scalar_one()
    vid, vrole = await add_member(db_session, tenant_id, "viewer", "v@example.com")
    as_tenant(tenant_id, vid, vrole)
    assert (await client.get(f"{BASE}/integrations")).status_code == 403
    assert (await client.get(f"{BASE}/tools")).status_code == 200  # viewers may browse the catalog
    mid, mrole = await add_member(db_session, tenant_id, "member", "m@example.com")
    as_tenant(tenant_id, mid, mrole)
    assert (await client.get(f"{BASE}/integrations")).status_code == 200
    r = await client.post(f"{BASE}/integrations", json={"provider": "github", "name": "n", "authType": "api_key", "credentials": {"token": "t"}})
    assert r.status_code == 403
    assert (await client.delete(f"{BASE}/integrations/{conn['id']}")).status_code == 403
    assert (await client.post(f"{BASE}/tools/github.list_repos/test", json={})).status_code == 403


async def test_smtp_connection_to_private_host_rejected(client):
    r = await client.post(f"{BASE}/integrations", json={
        "provider": "smtp", "name": "smtp1", "authType": "smtp",
        "credentials": {"host": "127.0.0.1", "port": 25}, "config": {"fromAddress": "a@example.com"}})
    assert r.status_code == 422 and "private" in r.json()["detail"].lower()


async def test_health_check_records_result_and_marks_bad_credentials(client):
    conn = await create_connection(client)

    def ok(request: httpx.Request):
        assert request.headers["authorization"] == "Bearer ghp_supersecrettoken1234"
        return json_response({"login": "octo"})

    with MockProvider(ok):
        r = await client.post(f"{BASE}/integrations/{conn['id']}/test")
    assert r.json()["ok"] is True and "octo" in r.json()["message"]
    assert r.json()["connection"]["lastCheckOk"] is True

    with MockProvider(lambda req: httpx.Response(401, json={"message": "Bad credentials"})):
        bad = await client.post(f"{BASE}/integrations/{conn['id']}/test")
    assert bad.json()["ok"] is False
    assert bad.json()["connection"]["status"] == "error"
    assert "ghp_" not in bad.text


async def test_providers_endpoint_reports_oauth_configuration(client):
    body = (await client.get(f"{BASE}/integrations/providers")).json()["providers"]
    gh = next(p for p in body if p["provider"] == "github")
    assert gh["oauth"] == {"supported": True, "configured": False}
    assert any(a["authType"] == "api_key" and a["secretFields"] == ["token"] for a in gh["authTypes"])


# ----------------------------------------------------------------- OAuth


async def test_oauth_reports_not_configured(client):
    r = await client.post(f"{BASE}/integrations/oauth/start", json={"provider": "github", "name": "gh"})
    assert r.status_code == 501 and "not configured" in r.json()["detail"]


@pytest.fixture
def oauth_env(monkeypatch):
    s = get_settings()
    monkeypatch.setattr(s, "github_oauth_client_id", "cid")
    monkeypatch.setattr(s, "github_oauth_client_secret", "csecret")
    monkeypatch.setattr(s, "google_oauth_client_id", "gid")
    monkeypatch.setattr(s, "google_oauth_client_secret", "gsecret")


async def test_oauth_start_builds_scoped_authorize_url(client, oauth_env):
    r = await client.post(f"{BASE}/integrations/oauth/start", json={"provider": "github", "name": "gh", "access": "read"})
    assert r.status_code == 200
    url = r.json()["url"]
    assert url.startswith("https://github.com/login/oauth/authorize?") and "client_id=cid" in url
    assert "repo" not in url.split("scope=")[1].split("&")[0].replace("read%3Auser", "")  # read access: no write scope
    w = await client.post(f"{BASE}/integrations/oauth/start", json={"provider": "github", "name": "gh2", "access": "write"})
    assert "repo" in w.json()["url"]


async def test_oauth_callback_exchanges_code_and_stores_encrypted_token(client, oauth_env, db_session):
    start = (await client.post(f"{BASE}/integrations/oauth/start", json={"provider": "github", "name": "gh-oauth"})).json()

    def token_endpoint(request: httpx.Request):
        assert request.url.host == "github.com"
        body = request.content.decode()
        assert "code=the-code" in body and "client_secret=csecret" in body
        return json_response({"access_token": "gho_OAUTHTOKEN7777", "scope": "read:user", "token_type": "bearer"})

    with MockProvider(token_endpoint):
        r = await client.post(f"{BASE}/integrations/oauth/callback", json={"code": "the-code", "state": start["state"]})
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["authType"] == "oauth" and body["scopes"] == ["read:user"] and "OAUTHTOKEN" not in r.text
    async with db_session() as s:
        row = (await s.execute(select(IntegrationConnection).where(IntegrationConnection.name == "gh-oauth"))).scalar_one()
        assert "OAUTHTOKEN" not in row.encrypted_credentials


async def test_oauth_state_is_bound_to_user_and_tamper_proof(client, oauth_env, db_session, as_tenant):
    start = (await client.post(f"{BASE}/integrations/oauth/start", json={"provider": "github", "name": "g"})).json()
    state = start["state"]
    r = await client.post(f"{BASE}/integrations/oauth/callback", json={"code": "c", "state": state[:-4] + "AAAA"})
    assert r.status_code == 400
    async with db_session() as s:
        from app.models.identity import Tenant

        tenant_id = (await s.execute(select(Tenant.id).where(Tenant.slug == "tenant-a"))).scalar_one()
    uid, rid = await add_member(db_session, tenant_id, "owner", "o2@example.com")
    as_tenant(tenant_id, uid, rid)
    r = await client.post(f"{BASE}/integrations/oauth/callback", json={"code": "c", "state": state})
    assert r.status_code == 403  # another user cannot complete someone else's flow


async def test_oauth_state_expires(client, oauth_env, monkeypatch):
    monkeypatch.setattr(get_settings(), "oauth_state_ttl_seconds", -1)
    start = (await client.post(f"{BASE}/integrations/oauth/start", json={"provider": "github", "name": "g"})).json()
    r = await client.post(f"{BASE}/integrations/oauth/callback", json={"code": "c", "state": start["state"]})
    assert r.status_code == 400 and "expired" in r.json()["detail"]


async def test_oauth_rejected_code_creates_no_connection(client, oauth_env):
    start = (await client.post(f"{BASE}/integrations/oauth/start", json={"provider": "github", "name": "g"})).json()
    with MockProvider(lambda r: json_response({"error": "bad_verification_code"})):
        r = await client.post(f"{BASE}/integrations/oauth/callback", json={"code": "c", "state": start["state"]})
    assert r.status_code == 400
    assert (await client.get(f"{BASE}/integrations")).json()["items"] == []


async def test_google_access_token_refresh_is_persisted(client, oauth_env, db_session):
    from datetime import UTC, datetime, timedelta

    from app.services import connections as svc

    c = await create_connection(client, provider="google_drive", auth_type="oauth",
                                credentials={"access_token": "old-access-1111", "refresh_token": "refresh-2222"})
    async with db_session() as s:
        row = (await s.execute(select(IntegrationConnection))).scalar_one()
        row.expires_at = datetime.now(UTC) - timedelta(minutes=5)
        await s.commit()

    def google(request: httpx.Request):
        assert request.url.host == "oauth2.googleapis.com" and "refresh_token=refresh-2222" in request.content.decode()
        return json_response({"access_token": "fresh-access-3333", "expires_in": 3600})

    with MockProvider(google):
        async with db_session() as s:
            row = (await s.execute(select(IntegrationConnection))).scalar_one()
            creds = await svc.credentials_for_use(s, row)
            await s.commit()
    assert creds["access_token"] == "fresh-access-3333" and creds["refresh_token"] == "refresh-2222"
    async with db_session() as s:
        row = (await s.execute(select(IntegrationConnection))).scalar_one()
        assert svc.decrypt_credentials(row)["access_token"] == "fresh-access-3333"
        assert row.expires_at > datetime.now(UTC)
