# Security: Tenant Isolation & Row-Level Security

This document covers how AgentSphere enforces multi-tenant isolation at
both the application and database layers. See
[docs/database-design.md](database-design.md) for the schema itself.

## Threat model summary

A single shared database/schema is used for all tenants (not
database-per-tenant or schema-per-tenant). That means a single
application-layer bug (a forgotten `WHERE tenant_id = ...` clause) could
otherwise leak one tenant's data to another. AgentSphere defends against
this with **two independent layers**:

1. **Application layer**: every tenant-scoped query includes an explicit
   `WHERE tenant_id = :tenant_id` clause, and tenant id is always sourced
   from `TenantContext`, never from client input.
2. **Database layer**: PostgreSQL row-level security (RLS), **forced**
   even for the table owner, so a bug in layer 1 cannot leak cross-tenant
   data — the database itself refuses to return/modify rows outside the
   current tenant.

## Never trust tenant id from the client

`app/core/security.py::get_current_user` verifies the request's JWT and
extracts **only** the user's own identity (`sub`, `email`) — the token
carries no tenant claim at all.

`app/core/tenant_context.py::get_tenant_context` then resolves the active
tenant:

1. An optional `X-Tenant-Id` header is accepted **only as a hint** —
   which of the user's several tenant memberships to activate.
2. That hint (or, if omitted, the user's single membership) is checked
   against a real `Membership` row: `user_id = <verified user>` AND
   `status = 'active'`. If no matching, active membership exists, the
   request is rejected with `403` — the header value is never trusted on
   its own.
3. Only after that check passes is the resolved `tenant_id` written to a
   Postgres session variable for RLS to consume (see below).

Every tenant-scoped endpoint depends on `TenantContext`, not on a raw
tenant id parsed from the request.

## PostgreSQL row-level security

### Tables with RLS

RLS is **enabled and forced** (`ALTER TABLE ... ENABLE ROW LEVEL
SECURITY; ALTER TABLE ... FORCE ROW LEVEL SECURITY;`) on every
tenant-owned table:

| Table | Policy |
| --- | --- |
| `workflows`, `workflow_versions`, `invitations` | `tenant_id = current_setting('app.current_tenant_id')::uuid` |
| `roles`, `audit_logs` | `tenant_id IS NULL OR tenant_id = current_setting('app.current_tenant_id')::uuid` (platform-level rows, e.g. `roles` templates or pre-tenant-context auth events, are visible to every tenant) |
| `memberships` | `tenant_id = current_setting('app.current_tenant_id')::uuid OR user_id = current_setting('app.current_user_id')::uuid` (see below) |

`FORCE ROW LEVEL SECURITY` matters because PostgreSQL normally exempts a
table's **owner** from its own RLS policies — without `FORCE`, a bug that
accidentally connects as the owning role would silently bypass isolation.

### Tables without RLS

`users`, `tenants`, `permissions`, `role_permissions`, and
`refresh_tokens` are **global**, not tenant-owned, and are intentionally
left without RLS policies (per the explicit instruction to not blindly
apply the same policy to global tables). Access to them is mediated by
application logic and the `Membership` table — e.g. a user can only ever
be resolved to a `Tenant` through a verified `Membership` row.

### The membership bootstrapping problem

A user must be able to discover **which tenants they belong to** before
any tenant context has been established — a plain `tenant_id = ...`
policy would make that impossible (chicken-and-egg: you need a tenant id
to query, but you're querying `memberships` to find out which tenant id
to use). The `memberships` policy therefore also allows
`user_id = current_setting('app.current_user_id')`, so:

- `get_tenant_context` sets `app.current_user_id` **before** querying
  `Membership` (so the user can see their own membership rows regardless
  of tenant), then sets `app.current_tenant_id` once a tenant is resolved.
- Other users' memberships within the *same* tenant still require the
  correct `app.current_tenant_id` to be visible.

### Transaction-scoped context, not connection-scoped

Tenant/user context is set via:

```sql
SELECT set_config('app.current_tenant_id', '<uuid>', true);
SELECT set_config('app.current_user_id', '<uuid>', true);
```

The third argument (`is_local = true`) is the Postgres equivalent of `SET
LOCAL`: the setting is scoped to the **current transaction** and is
automatically cleared when that transaction commits or rolls back. This
is what guarantees pooled connections never retain tenant context across
requests — when a request's `AsyncSession` closes (committing or rolling
back its transaction), the connection returns to the pool with no tenant
context at all; the next request (possibly a different tenant, reusing
the same physical connection) starts from a blank slate and must
re-establish its own context.

**Gotcha this implies:** because context is transaction-scoped, a request
handler that calls `db.commit()` and then issues another RLS-protected
query in the *same request* will find that query sees no rows — the
commit already cleared the context. AgentSphere's handlers avoid this by
only committing once, as the final step, using `flush()` + `refresh()`
(same transaction) for any reads needed before that commit — see
`app/api/v1/workflows.py`.

### Who connects as what

| Role | Used by | Superuser? | `BYPASSRLS`? |
| --- | --- | --- | --- |
| `agentsphere` | Alembic migrations, `app/db/seed.py` | Yes (Postgres image's bootstrap user) | Yes (implied by superuser) |
| `agentsphere_app` | FastAPI runtime (`app.core.database.engine`) | **No** | **No** |

`agentsphere_app` is created by migration
`9739ccbae3f5_row_level_security_and_app_role.py` with
`NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS`, and
granted `SELECT, INSERT, UPDATE, DELETE` on all tables (plus default
privileges for future tables created by the same migration owner). Its
password is controlled by `APP_DB_PASSWORD` (never hardcoded in SQL).

## How RLS interacts with SQLAlchemy sessions and transactions

- `app.core.database.get_db()` yields one `AsyncSession` per request. A
  SQLAlchemy async session auto-begins a transaction on first use; that
  single transaction spans the whole request unless a handler explicitly
  commits earlier.
- `get_tenant_context` is a FastAPI dependency that also depends on
  `get_db` — FastAPI caches dependency results per request, so it reuses
  the *same* `AsyncSession`/transaction that the route handler itself
  uses. The `set_config(..., true)` calls therefore apply for the rest of
  that request's queries.
- Because the setting is transaction-local, **do not** call
  `session.commit()` and then run further RLS-protected reads in the same
  request without re-establishing context (see gotcha above).
- Tests replay the real Alembic migrations (including RLS + role
  creation) against a disposable `agentsphere_test` database rather than
  using `Base.metadata.create_all()`, so RLS behavior is exercised
  end-to-end, not mocked. `tests/test_rls_isolation.py` connects as the
  actual `agentsphere_app` role.

## Manually verifying RLS

```bash
# 1. Insert two tenants' worth of data as the admin/superuser role.
podman exec -it agentsphere-postgres psql -U agentsphere -d agentsphere -c "
INSERT INTO tenants (id, name, slug, status) VALUES ('11111111-1111-1111-1111-111111111111','Tenant One','tenant-one','active');
INSERT INTO tenants (id, name, slug, status) VALUES ('22222222-2222-2222-2222-222222222222','Tenant Two','tenant-two','active');
"

# 2. Connect as the RESTRICTED application role (not the superuser).
podman exec -it agentsphere-postgres psql -U agentsphere_app -d agentsphere

# 3. Without any tenant context set, you should see zero rows:
SELECT count(*) FROM workflows;

# 4. Set tenant context and confirm you only see that tenant's rows:
SELECT set_config('app.current_tenant_id', '11111111-1111-1111-1111-111111111111', false);
SELECT * FROM workflows;  -- only Tenant One's rows

# 5. In a NEW psql connection/session (simulating a new pooled
#    connection), confirm no leftover context from step 4:
SELECT count(*) FROM workflows;  -- 0, not Tenant One's rows again
```

(Step 2 uses `false` for `set_config`'s third argument instead of `true`
to make the demonstration visible across statements in one interactive
`psql` session, which runs each statement in its own implicit
transaction; the application itself always uses `true`/transaction-local
scoping as described above.)

## Authentication (Milestone 4)

See [docs/authentication.md](authentication.md) for the full flow,
token lifecycle, and API examples. Summary of the security-relevant
decisions:

- **Password hashing**: Argon2 (`passlib`'s `argon2` scheme) — OWASP's
  current recommended default, memory-hard and GPU/ASIC-resistant.
- **Access tokens**: short-lived (15 min default) signed JWTs, carrying
  only `sub` (user id) and `email` — never a tenant id or role (tenant
  context is always re-derived from `Membership`, see above).
- **Refresh tokens**: opaque, high-entropy random strings
  (`secrets.token_urlsafe(48)`). Only a SHA-256 hash is ever persisted
  (`refresh_tokens.token_hash`) — a stolen database dump doesn't yield
  usable tokens. A fast hash (not a slow KDF like Argon2) is used
  deliberately here, since the input is already high-entropy, unlike a
  user-chosen password.
- **Refresh token rotation + reuse detection**: every `/auth/refresh`
  call revokes the presented token and issues a new one in the same
  `family_id`. If an already-revoked token is ever presented again (a
  replay/reuse signal — e.g. a stolen token used after the legitimate
  client already rotated it), the **entire family** is revoked,
  effectively logging out that whole session chain.
- **Generic login errors**: `/auth/login` returns the identical `401
  "Invalid email or password"` whether the email doesn't exist, the
  password is wrong, or the account is inactive — and performs a dummy
  Argon2 verification even on the "unknown email" path to reduce timing
  differences between the two failure modes (mitigates user enumeration).
- **Rate limiting**: in-process sliding-window limiter
  (`app/core/rate_limit.py`) on `/auth/login` (per email, 5 attempts /
  5 min by default) and `/auth/register` (per email, 3 / hour) to slow
  down brute-force and registration-spam attempts. Documented as a
  single-process mitigation — see that module's docstring for the
  Redis-backed upgrade path.
- **Refresh token cookie**: `/auth/login` and `/auth/refresh` also set an
  `HttpOnly`, `SameSite=Lax` cookie scoped to `path=/api/v1/auth`
  (`Secure` outside of `environment=development`) as a convenience for
  browser clients; the JSON response body also returns the raw token for
  clients that prefer to manage it themselves (e.g. mobile apps).

## Authorization / RBAC (Milestone 4)

`app/core/authorization.py` provides two FastAPI dependency factories,
both built on top of the already-verified `TenantContext`:

- `require_permission("workflow:create")` — 403s unless the caller's
  membership role is granted that permission (checked via the
  `role_permissions` join table).
- `require_role("owner", "admin")` — 403s unless the caller's membership
  role name is one of the given names.

Every workflow and execution-history route in `app/api/v1/workflows.py`
and `app/api/v1/executions.py` now depends on `require_permission(...)`
instead of the raw `get_tenant_context` — see
[docs/authentication.md](authentication.md) for the full
role-to-permission matrix (owner/admin/member/viewer). Because
`require_permission` itself depends on `get_tenant_context`, the
permission check always runs *after* a valid, active membership has
already been established — a caller with no membership at all still gets
`403`/`404` from the tenant-context layer first, never a confusing
permission-specific error.

Organization creation/listing (`app/api/v1/organizations.py`) uses the
lighter-weight `get_user_db_context` dependency instead, since those
endpoints operate before any single tenant has been resolved (e.g.
creating a brand-new organization, or listing every organization a user
belongs to).

## Security considerations / known gaps (tracked for later milestones)

- **No invite-acceptance flow yet.** `Invitation` rows can be created at
  the data layer, but there's no `/invitations/{token}/accept` endpoint
  yet — adding members to an existing tenant beyond the creating owner is
  deferred to a later milestone.
- **Rate limiting is single-process/in-memory.** Fine for a single
  instance; a multi-instance deployment would need the Redis-backed
  limiter described in `app/core/rate_limit.py`'s docstring.
- **No email verification.** `User.is_verified` exists and defaults to
  `False` on registration, but nothing currently flips it to `True` or
  gates any behavior on it — reserved for a future milestone alongside
  the invite-acceptance flow.
