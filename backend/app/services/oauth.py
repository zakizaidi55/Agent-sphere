"""OAuth 2.0 authorization-code flow for GitHub, Slack and Google Drive.

The browser returns to the *frontend* callback page, which POSTs ``code`` +
``state`` to the authenticated API; the signed ``state`` binds the flow to the
tenant, user and requested access level, so a callback can neither be replayed
into another tenant nor by another user. Token exchange only talks to the
providers' official hosts. Live use requires client credentials in the
environment; without them the API reports "not configured" (HTTP 501)."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import time
import uuid
from typing import Any
from urllib.parse import urlencode

from app.core.config import get_settings
from app.tools.base import ToolError
from app.tools.net import SafeHttpClient

OAUTH: dict[str, dict[str, Any]] = {
    "github": {
        "authorize": "https://github.com/login/oauth/authorize",
        "token": "https://github.com/login/oauth/access_token",
        "host": "github.com",
        # OAuth apps cannot grant read-only access to private repos; use a
        # fine-grained PAT for that. 'write' requests the repo scope.
        "scopes": {"read": ["read:user"], "write": ["read:user", "repo"]},
        "scope_sep": " ",
    },
    "slack": {
        "authorize": "https://slack.com/oauth/v2/authorize",
        "token": "https://slack.com/api/oauth.v2.access",
        "host": "slack.com",
        "scopes": {"read": ["channels:read", "groups:read"], "write": ["channels:read", "groups:read", "chat:write"]},
        "scope_sep": ",",
    },
    "google_drive": {
        "authorize": "https://accounts.google.com/o/oauth2/v2/auth",
        "token": "https://oauth2.googleapis.com/token",
        "host": "oauth2.googleapis.com",
        "scopes": {"read": ["https://www.googleapis.com/auth/drive.readonly"],
                   "write": ["https://www.googleapis.com/auth/drive.readonly"]},
        "scope_sep": " ",
    },
}


class OAuthError(Exception):
    def __init__(self, message: str, status_code: int = 400) -> None:
        super().__init__(message)
        self.status_code = status_code


def _client(provider: str) -> tuple[str, str]:
    s = get_settings()
    cid = getattr(s, f"{ {'google_drive': 'google'}.get(provider, provider) }_oauth_client_id", None)
    secret = getattr(s, f"{ {'google_drive': 'google'}.get(provider, provider) }_oauth_client_secret", None)
    if not cid or not secret:
        raise OAuthError(
            f"OAuth for '{provider}' is not configured on this server "
            f"(set the {provider.split('_')[0].upper()}_OAUTH_CLIENT_ID/SECRET environment variables).", 501)
    return cid, secret


def redirect_uri() -> str:
    return get_settings().oauth_redirect_base_url.rstrip("/") + "/integrations/oauth/callback"


def configured(provider: str) -> bool:
    try:
        _client(provider)
        return True
    except OAuthError:
        return False


def _key() -> bytes:
    return hashlib.sha256(b"agentsphere-oauth-state:" + get_settings().jwt_secret.encode()).digest()


def sign_state(payload: dict[str, Any]) -> str:
    body = base64.urlsafe_b64encode(json.dumps(payload, separators=(",", ":")).encode()).decode().rstrip("=")
    sig = hmac.new(_key(), body.encode(), hashlib.sha256).hexdigest()
    return f"{body}.{sig}"


def verify_state(state: str, *, tenant_id: uuid.UUID, user_id: uuid.UUID) -> dict[str, Any]:
    try:
        body, sig = state.rsplit(".", 1)
        expected = hmac.new(_key(), body.encode(), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(sig, expected):
            raise ValueError
        payload = json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))
    except (ValueError, TypeError) as exc:
        raise OAuthError("Invalid OAuth state") from exc
    if payload.get("exp", 0) < time.time():
        raise OAuthError("OAuth state expired; start again")
    if payload.get("tenant_id") != str(tenant_id) or payload.get("user_id") != str(user_id):
        raise OAuthError("OAuth state does not belong to this user", 403)
    return payload


def build_authorize_url(provider: str, *, tenant_id: uuid.UUID, user_id: uuid.UUID, name: str,
                        access: str, user_scoped: bool) -> dict[str, str]:
    cfg = OAUTH.get(provider)
    if cfg is None:
        raise OAuthError(f"OAuth is not supported for '{provider}'", 422)
    cid, _ = _client(provider)
    if access not in cfg["scopes"]:
        raise OAuthError("access must be 'read' or 'write'", 422)
    state = sign_state({
        "tenant_id": str(tenant_id), "user_id": str(user_id), "provider": provider, "name": name,
        "access": access, "user_scoped": user_scoped, "nonce": secrets.token_urlsafe(8),
        "exp": int(time.time()) + get_settings().oauth_state_ttl_seconds,
    })
    scope = cfg["scope_sep"].join(cfg["scopes"][access])
    params = {"client_id": cid, "redirect_uri": redirect_uri(), "state": state}
    params["scope" if provider != "slack" else "scope"] = scope
    if provider == "google_drive":
        params.update(response_type="code", access_type="offline", prompt="consent")
    return {"url": cfg["authorize"] + "?" + urlencode(params), "state": state}


async def exchange_code(provider: str, code: str, *, client: SafeHttpClient | None = None) -> dict[str, Any]:
    cfg = OAUTH[provider]
    cid, secret = _client(provider)
    resp = await (client or SafeHttpClient()).request(
        "POST", cfg["token"], allowed_hosts=[cfg["host"]], headers={"Accept": "application/json"},
        form_body={"client_id": cid, "client_secret": secret, "code": code,
                   "redirect_uri": redirect_uri(), "grant_type": "authorization_code"},
        timeout=15,
    )
    try:
        data = resp.json()
    except ToolError as exc:
        raise OAuthError("The provider returned an invalid token response", 502) from exc
    if resp.status >= 400 or data.get("error") or data.get("ok") is False:
        raise OAuthError("The provider rejected the authorization code", 400)
    if provider == "github":
        token = data.get("access_token")
        scopes = [s for s in str(data.get("scope", "")).split(",") if s]
        creds = {"token": token}
    elif provider == "slack":
        token = data.get("access_token")
        scopes = [s for s in str(data.get("scope", "")).split(",") if s]
        creds = {"token": token}
    else:
        token = data.get("access_token")
        scopes = [s for s in str(data.get("scope", "")).split(" ") if s]
        creds = {"access_token": token}
        if data.get("refresh_token"):
            creds["refresh_token"] = data["refresh_token"]
    if not token:
        raise OAuthError("The provider did not return an access token", 502)
    return {"credentials": creds, "scopes": scopes, "expires_in": data.get("expires_in")}


async def refresh_google_token(refresh_token: str, *, client: SafeHttpClient | None = None) -> dict[str, Any]:
    cid, secret = _client("google_drive")
    resp = await (client or SafeHttpClient()).request(
        "POST", OAUTH["google_drive"]["token"], allowed_hosts=["oauth2.googleapis.com"],
        form_body={"client_id": cid, "client_secret": secret, "refresh_token": refresh_token,
                   "grant_type": "refresh_token"}, timeout=15,
    )
    data = resp.json()
    if resp.status >= 400 or not data.get("access_token"):
        raise ToolError("auth_failed", "Google authentication failed; reconnect the connection")
    return data
