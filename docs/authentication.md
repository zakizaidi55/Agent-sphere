# Authentication & Authorization (Milestone 4)

This document covers AgentSphere's user authentication flow, token
lifecycle, organization/membership model, and role-based access control
(RBAC). See [docs/security.md](security.md) for the RLS/tenant-isolation
model this builds on.

## Overview

| Concept | AgentSphere model |
| --- | --- |
| Account | A `User` is global, never duplicated per tenant. |
| Organization | A `Tenant` (used interchangeably with "organization" in the API). |
| Membership | The *only* link between a `User` and a `Tenant`; carries a `role_id` and `status`. |
| Role | Shared (`tenant_id IS NULL`) role templates: `owner`, `admin`, `member`, `viewer`. |
| Permission | Fine-grained action grants (e.g. `workflow:publish`), joined to roles via `role_permissions`. |

A brand-new user registers once, then explicitly creates or is invited
into one or more organizations. Registration alone grants **no**
membership/tenant access.

## Auth flow

```mermaid
sequenceDiagram
    participant C as Client
    participant A as /api/v1/auth
    participant O as /api/v1/organizations
    participant W as /api/v1/workflows

    C->>A: POST /register {email, password}
    A-->>C: 201 UserRead

    C->>A: POST /login {email, password}
    A-->>C: 200 {access_token, refresh_token} + HttpOnly cookie

    C->>O: POST /organizations {name, slug} (Bearer access_token)
    O-->>C: 201 OrganizationRead (role=owner)

    C->>W: GET /workflows (Bearer access_token, X-Tenant-Id: <org id>)
    W-->>C: 200 [...]

    Note over C,A: access_token expires after 15 min
    C->>A: POST /refresh {refresh_token}
    A-->>C: 200 new {access_token, refresh_token} (old one revoked)
```

## Token lifecycle

- **Access token**: signed JWT (`HS256`), `exp` = 15 minutes (configurable
  via `ACCESS_TOKEN_EXPIRE_MINUTES`). Claims: `sub` (user id), `email`,
  `iat`, `exp`, and optionally `iss`/`aud` if `JWT_ISSUER`/`JWT_AUDIENCE`
  are configured. **Never** carries a tenant id or role — see
  [docs/security.md](security.md) for why tenant context is always
  re-derived from `Membership`.
- **Refresh token**: opaque random string (`secrets.token_urlsafe(48)`),
  `exp` = 30 days (configurable via `REFRESH_TOKEN_EXPIRE_DAYS`). Only a
  SHA-256 hash is stored server-side (`refresh_tokens.token_hash`).
- **Rotation**: every successful `/auth/refresh` call revokes the
  presented token (`revoked_at = now()`) and issues a new token in the
  same `family_id`.
- **Reuse detection**: if a refresh token with `revoked_at` already set is
  presented again, the entire `family_id` is revoked immediately — this
  is the standard signal that a refresh token was stolen and used after
  the legitimate client already rotated past it.
- **Logout**: revokes the presented refresh token (idempotent — no error
  if it's already revoked or unknown) and clears the cookie. Does not
  require a valid access token, since the refresh token itself is the
  credential being surrendered.

## Role / permission matrix

Seeded by `app/db/seed.py::seed_permissions_and_roles` (also run against
the test database by `tests/conftest.py`, so tests exercise the exact
same RBAC data as production):

| Permission | owner | admin | member | viewer |
| --- | :-: | :-: | :-: | :-: |
| `workflow:create` | ✅ | ✅ | ✅ | |
| `workflow:read` | ✅ | ✅ | ✅ | ✅ |
| `workflow:update` | ✅ | ✅ | ✅ | |
| `workflow:delete` | ✅ | ✅ | | |
| `workflow:publish` | ✅ | ✅ | | |
| `workflow:execute` | ✅ | ✅ | ✅ | |
| `tenant:manage_members` | ✅ | ✅ | | |
| `tenant:manage_roles` | ✅ | | | |
| `tenant:manage_settings` | ✅ | | | |

A platform-scoped `platform_admin` role (all permissions, not tied to a
tenant) also exists for future platform-level tooling.

## RBAC enforcement

`app/core/authorization.py` exposes:

```python
require_permission("workflow:publish")  # FastAPI dependency factory
require_role("owner", "admin")          # alternative: check role name directly
```

Both depend on `TenantContext` (a verified, active `Membership`), so a
caller with no membership at all is rejected by the tenant-context layer
(`403`/`404`) before a permission check ever runs. All workflow and
execution-history routes use `require_permission(...)` — see the
per-route mapping in `app/api/v1/workflows.py` and
`app/api/v1/executions.py`.

## API reference

All request/response bodies are JSON. `Authorization: Bearer <access_token>`
is required on every endpoint below except `/register`, `/login`, and
`/refresh` (which accept the refresh token in the body or cookie instead).

### `POST /api/v1/auth/register`

```bash
curl -X POST http://localhost:8000/api/v1/auth/register \
  -H 'Content-Type: application/json' \
  -d '{"email": "ada@example.com", "password": "correct-horse-9", "first_name": "Ada"}'
```

Returns `201` with the created `UserRead` (never a password hash), or
`409` if the email is already registered. Rate-limited per email
(`RATE_LIMIT_REGISTER_MAX_ATTEMPTS` / `RATE_LIMIT_REGISTER_WINDOW_SECONDS`).

### `POST /api/v1/auth/login`

```bash
curl -X POST http://localhost:8000/api/v1/auth/login \
  -H 'Content-Type: application/json' \
  -d '{"email": "ada@example.com", "password": "correct-horse-9"}' \
  -c cookies.txt
```

Returns `200` with `{access_token, refresh_token, token_type, expires_in}`
and sets an `HttpOnly` refresh-token cookie. Returns `401 "Invalid email
or password"` for any failure (unknown email, wrong password, inactive
account) and `429` once rate-limited.

### `POST /api/v1/auth/refresh`

```bash
curl -X POST http://localhost:8000/api/v1/auth/refresh \
  -H 'Content-Type: application/json' \
  -d '{"refresh_token": "<raw refresh token>"}'
# or, relying on the cookie set by /login:
curl -X POST http://localhost:8000/api/v1/auth/refresh -b cookies.txt
```

Returns a new token pair and rotates the refresh token. `401` if the
token is missing, unknown, expired, or already-rotated (which also
revokes the whole token family).

### `POST /api/v1/auth/logout`

```bash
curl -X POST http://localhost:8000/api/v1/auth/logout \
  -H 'Content-Type: application/json' \
  -d '{"refresh_token": "<raw refresh token>"}'
```

Returns `200 {"message": "Logged out"}`. Always succeeds (idempotent).

### `GET /api/v1/auth/me`

```bash
curl http://localhost:8000/api/v1/auth/me \
  -H "Authorization: Bearer $ACCESS_TOKEN"
```

Returns the current user plus every active membership
(`{user, memberships: [{tenantId, tenantName, tenantSlug, roleId, roleName, status}]}`).

### `POST /api/v1/organizations`

```bash
curl -X POST http://localhost:8000/api/v1/organizations \
  -H "Authorization: Bearer $ACCESS_TOKEN" \
  -H 'Content-Type: application/json' \
  -d '{"name": "Acme Inc", "slug": "acme-inc"}'
```

Creates a new organization (tenant) and makes the caller its `owner` in
one transaction. `409` if the slug is already taken.

### `GET /api/v1/organizations`

Lists every organization the caller has an active membership in.

### `GET /api/v1/organizations/{organization_id}`

Returns one organization if the caller is an active member, else `404`
(never `403` — membership is never confirmed/denied to a non-member).

### `POST /api/v1/organizations/{organization_id}/switch`

Verifies membership and returns confirmation. This is a UX convenience,
**not** a new authorization boundary — the actual per-request tenant
resolution still goes through `X-Tenant-Id` + `get_tenant_context` on
every tenant-scoped request (see [docs/security.md](security.md)).

## Environment variables

| Variable | Default | Purpose |
| --- | --- | --- |
| `JWT_SECRET` | *(required)* | HMAC signing secret for access tokens. |
| `JWT_ALGORITHM` | `HS256` | JWT signing algorithm. |
| `JWT_ISSUER` / `JWT_AUDIENCE` | unset | Optional `iss`/`aud` claim verification. |
| `ACCESS_TOKEN_EXPIRE_MINUTES` | `15` | Access token lifetime. |
| `REFRESH_TOKEN_EXPIRE_DAYS` | `30` | Refresh token lifetime. |
| `RATE_LIMIT_LOGIN_MAX_ATTEMPTS` / `RATE_LIMIT_LOGIN_WINDOW_SECONDS` | `5` / `300` | Login rate limit. |
| `RATE_LIMIT_REGISTER_MAX_ATTEMPTS` / `RATE_LIMIT_REGISTER_WINDOW_SECONDS` | `3` / `3600` | Registration rate limit. |

## Testing

```bash
source backend/.venv/bin/activate
cd backend
python -m pytest -q tests/test_auth.py tests/test_organizations.py tests/test_rbac.py
```

These replay the real Alembic migrations (including the seeded
permission/role catalog) against a disposable `agentsphere_test`
database, so RBAC and token behavior are exercised end-to-end, not
mocked.
