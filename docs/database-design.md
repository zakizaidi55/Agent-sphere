# Database Design

This document describes the multi-tenant identity/authorization schema
introduced in Milestone 2, alongside the Milestone 1 workflow tables it
connects to. For the security model (RLS, roles, tenant context), see
[docs/security.md](security.md).

## ER diagram

```mermaid
erDiagram
  TENANTS ||--o{ MEMBERSHIPS : "has"
  USERS ||--o{ MEMBERSHIPS : "has"
  ROLES ||--o{ MEMBERSHIPS : "grants"
  ROLES ||--o{ ROLE_PERMISSIONS : "has"
  PERMISSIONS ||--o{ ROLE_PERMISSIONS : "has"
  TENANTS ||--o{ ROLES : "scopes (nullable = platform)"
  TENANTS ||--o{ INVITATIONS : "has"
  ROLES ||--o{ INVITATIONS : "grants"
  USERS ||--o{ INVITATIONS : "invited_by"
  USERS ||--o{ REFRESH_TOKENS : "has"
  TENANTS ||--o{ WORKFLOWS : "owns"
  USERS ||--o{ WORKFLOWS : "created_by"
  WORKFLOWS ||--o{ WORKFLOW_VERSIONS : "has"
  TENANTS ||--o{ AUDIT_LOGS : "scopes (nullable = platform)"
  USERS ||--o{ AUDIT_LOGS : "performs"
  WORKFLOWS ||--o{ WORKFLOW_EXECUTIONS : "has runs"
  WORKFLOW_VERSIONS ||--o{ WORKFLOW_EXECUTIONS : "runs exactly one published version"
  WORKFLOW_EXECUTIONS ||--o{ NODE_EXECUTIONS : "has"

  TENANTS {
    uuid id PK
    string name
    string slug UK
    string description
    enum status
    timestamp created_at
    timestamp updated_at
  }
  USERS {
    uuid id PK
    string email UK
    string password_hash
    string first_name
    string last_name
    bool is_active
    bool is_verified
    timestamp created_at
    timestamp updated_at
  }
  MEMBERSHIPS {
    uuid id PK
    uuid tenant_id FK
    uuid user_id FK
    uuid role_id FK
    enum status
    timestamp joined_at
    timestamp created_at
    timestamp updated_at
  }
  ROLES {
    uuid id PK
    uuid tenant_id FK "nullable = platform-scoped"
    string name
    string description
    bool is_system
    timestamp created_at
  }
  PERMISSIONS {
    uuid id PK
    string name UK
    string description
    string resource
    string action
  }
  ROLE_PERMISSIONS {
    uuid id PK
    uuid role_id FK
    uuid permission_id FK
  }
  INVITATIONS {
    uuid id PK
    uuid tenant_id FK
    string email
    uuid role_id FK
    string token_hash
    uuid invited_by FK
    timestamp expires_at
    timestamp accepted_at
    enum status
    timestamp created_at
  }
  REFRESH_TOKENS {
    uuid id PK
    uuid user_id FK
    uuid family_id
    string token_hash
    timestamp expires_at
    timestamp revoked_at
    timestamp created_at
  }
  AUDIT_LOGS {
    uuid id PK
    uuid tenant_id FK "nullable = platform event"
    uuid user_id FK
    string action
    string resource_type
    string resource_id
    jsonb metadata
    inet ip_address
    timestamp created_at
  }
  WORKFLOWS {
    uuid id PK
    uuid tenant_id FK
    uuid created_by FK
    string name
    string description
    enum status
    int published_version_number
    timestamp created_at
    timestamp updated_at
  }
  WORKFLOW_VERSIONS {
    uuid id PK
    uuid workflow_id FK
    uuid tenant_id FK "denormalized"
    uuid created_by FK
    int version
    enum status
    jsonb definition
    timestamp created_at
    timestamp published_at
  }
  WORKFLOW_EXECUTIONS {
    uuid id PK
    uuid tenant_id FK
    uuid workflow_id FK
    uuid workflow_version_id FK
    enum status
    jsonb input_data
    jsonb output_data
    string error_message
    timestamp started_at
    timestamp completed_at
    uuid created_by FK
    timestamp created_at
  }
  NODE_EXECUTIONS {
    uuid id PK
    uuid tenant_id FK
    uuid execution_id FK
    string node_id "not a FK -- id from the definition JSON"
    string node_type
    enum status
    jsonb input_data
    jsonb output_data
    string error_message
    timestamp started_at
    timestamp completed_at
    timestamp created_at
  }
```

## Tables

### `users`
Global accounts — one row per person, **never** duplicated per tenant.
`email` is globally unique. `password_hash` exists for a future
password-auth milestone; no login endpoint uses it yet.

### `tenants`
The organization/customer directory. Not itself tenant-owned data, so it
is intentionally **excluded** from row-level security (see
[docs/security.md](security.md#tables-without-rls)). `slug` is the
human-readable, URL-safe unique identifier (e.g. used by the dev-token
endpoint and intended for subdomain/URL routing later).

### `memberships`
The *only* link between a `User` and a `Tenant`. `unique(user_id, tenant_id)`
means a user has at most one membership (and therefore one role) per
tenant. `status` distinguishes `active` / `invited` / `suspended` members.

### `roles`
Either **platform-scoped** (`tenant_id IS NULL`, e.g. `platform_admin`) or
tenant-scoped. Milestone 2 seeds the default tenant roles
(`owner`/`admin`/`member`/`viewer`) as shared `tenant_id IS NULL,
is_system=True` templates rather than per-tenant rows — per-tenant role
customization (cloning/renaming a tenant's own copy of a role) is left for
a future milestone. Two **partial unique indexes** enforce name
uniqueness within each domain, since a single `UniqueConstraint` can't
treat `NULL` tenant ids as a shared uniqueness domain:

```sql
CREATE UNIQUE INDEX uq_roles_platform_name ON roles (name) WHERE tenant_id IS NULL;
CREATE UNIQUE INDEX uq_roles_tenant_name ON roles (tenant_id, name) WHERE tenant_id IS NOT NULL;
```

### `permissions` / `role_permissions`
A simple resource/action permission catalog (`workflow:create`,
`tenant:manage_members`, etc. — see `app/db/seed.py` for the full list),
joined to roles via `role_permissions` (`unique(role_id, permission_id)`).
As of Milestone 4, every workflow and execution-history route enforces
these via `require_permission(...)`
(`app/core/authorization.py`) — see
[docs/authentication.md](authentication.md#role--permission-matrix) for
the full owner/admin/member/viewer matrix.

### `invitations`
Tenant-scoped pending invites (`token_hash`, never the raw token, is
stored). No accept-invitation endpoint exists yet — deferred past
Milestone 4.

### `refresh_tokens`
Per-user refresh token hashes, issued/rotated/revoked by
`/api/v1/auth/login`, `/refresh`, and `/logout` (Milestone 4). Tokens
rotate on every refresh; `family_id` groups every token descended from a
single login so that replaying an already-rotated (revoked) token can
revoke the whole family at once — see
[docs/authentication.md](authentication.md#token-lifecycle).

### `audit_logs`
`tenant_id` is nullable to allow platform-level events not scoped to a
single tenant. `metadata` is stored as `JSONB` (mapped to the Python
attribute `audit_metadata`, since `metadata` is reserved on SQLAlchemy's
`DeclarativeBase`).

### `workflows` / `workflow_versions` (Milestone 1, updated)
`tenant_id` changed from a free-form `VARCHAR` to a real `UUID` foreign
key into `tenants.id` (`ON DELETE CASCADE`), and `created_by` from a
free-form string to a `UUID` foreign key into `users.id`
(`ON DELETE SET NULL`, so deleting a user doesn't delete their workflows).
`workflow_versions.tenant_id` is denormalized from the parent workflow for
defense-in-depth tenant filtering directly on that table too.

> **Migration note:** converting `tenant_id`/`created_by` from strings to
> UUID foreign keys required truncating any pre-existing
> `workflows`/`workflow_versions` rows (they used placeholder string
> tenant ids like `"dev-tenant"` that cannot be cast to a tenant UUID).
> This is a one-time reset of local/dev data — see migration
> `7c532cb5309f`.

### `workflow_executions` / `node_executions` (Milestone 3)
Added for the workflow execution engine (see
[docs/workflow-engine.md](workflow-engine.md)).

- `workflow_executions` — one row per run of a *published*
  `workflow_versions` row (`workflow_version_id` FK; `ON DELETE CASCADE`
  from either the workflow or the version). `status` tracks
  `pending -> running -> completed|failed|cancelled`.
  `input_data`/`output_data` are JSONB; `error_message` is only set on
  failure.
- `node_executions` — one row per node actually touched by a given
  execution (`execution_id` FK, `ON DELETE CASCADE`). `node_id` is
  **not** a foreign key — it's the node's id from the workflow
  definition JSON, not a database row. `unique(execution_id, node_id)`
  prevents duplicate rows for the same node within one execution. Nodes
  on an untaken branch (e.g. the other side of an If/Else) get a row with
  `status=skipped` rather than being omitted, so the full node list is
  always visible for a given execution.
- Both tables are tenant-owned, with `tenant_id` denormalized onto
  `node_executions` (not derivable there without a join) for the same
  defense-in-depth reason as `workflow_versions.tenant_id`.

## Indexes

- Every FK column that's filtered on a hot path has a plain index:
  `ix_workflows_tenant_id`, `ix_workflow_versions_tenant_id`,
  `ix_memberships_tenant_id`, `ix_roles_tenant_id`,
  `ix_invitations_tenant_id`, `ix_audit_logs_tenant_id`,
  `ix_workflow_executions_tenant_id`, `ix_workflow_executions_workflow_id`,
  `ix_node_executions_tenant_id`, `ix_node_executions_execution_id`.
- Partial unique indexes on `roles` (see above).
- Natural unique constraints: `tenants.slug`, `users.email`,
  `permissions.name`, `memberships(user_id, tenant_id)`,
  `role_permissions(role_id, permission_id)`,
  `workflow_versions(workflow_id, version)`,
  `node_executions(execution_id, node_id)`.

## Deletion policies

| Relationship | On delete |
| --- | --- |
| `Tenant` → `Membership`/`Role`/`Invitation`/`Workflow`/`AuditLog`/`WorkflowExecution`/`NodeExecution` | `CASCADE` (deleting a tenant removes its data) |
| `User` → `Membership`/`RefreshToken` | `CASCADE` |
| `User` → `Workflow.created_by` / `WorkflowVersion.created_by` / `WorkflowExecution.created_by` / `AuditLog.user_id` / `Invitation.invited_by` | `SET NULL` (preserve the record, drop attribution) |
| `Role` → `Membership.role_id` / `Invitation.role_id` | `RESTRICT` (can't delete a role still in use) |
| `Workflow` → `WorkflowVersion`/`WorkflowExecution` | `CASCADE` |
| `WorkflowVersion` → `WorkflowExecution` | `CASCADE` |
| `WorkflowExecution` → `NodeExecution` | `CASCADE` |
