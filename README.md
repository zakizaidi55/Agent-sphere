# AgentSphere — Visual Workflow Builder

A visual, drag-and-drop workflow builder for orchestrating AI agents, API
calls, conditional logic, and human approvals — built on React Flow,
FastAPI, and LangGraph.

See [docs/architecture.md](docs/architecture.md) for the full system design
and milestone plan.

## Status: Milestone 15 — Complete frontend experience

**Milestone 15** (done, local): a consistent SaaS application shell (permission-aware sidebar, breadcrumbs, workspace switcher,
notifications, account menu, mobile drawer), real login/registration/onboarding with session refresh and route protection, a dashboard
built from live backend data, toasts/skeletons/empty states everywhere, and complete agent, workflow, execution and workspace-admin
management — see [docs/frontend.md](docs/frontend.md). Production deployment remains **pending**.

**Milestone 14** (done, local): workspaces, plans and usage/quota enforcement (below).

**Milestone 14** (done, local): workspace settings/lifecycle/ownership transfer on top of the existing organizations and memberships,
configurable plans (Free/Starter/Professional/Enterprise) and subscriptions, an idempotent usage ledger with daily/monthly rollups,
centralised concurrency-safe quota enforcement (reservations, leases, worker slots), audit logging and a Workspace/Usage/Plans UI —
see [docs/workspace-usage.md](docs/workspace-usage.md). **No payment processing exists** (no fake billing). Production deployment remains **pending**.

**Milestone 13** (done, local): knowledge bases & RAG (see below).

**Milestone 13** (done, local): organization knowledge bases with PDF/DOCX/TXT/Markdown/CSV ingestion in the ARQ
worker, configurable chunking, pluggable embeddings (OpenAI-compatible: OpenAI or local Ollama), pgvector storage with
an HNSW index, tenant-isolated retrieval (isolation inside the SQL), agent assignment, grounded answers with verified
citations, and a management UI — see [docs/knowledge-base-rag.md](docs/knowledge-base-rag.md). The local Postgres image
now includes pgvector (`infra/postgres/Containerfile`). Production deployment remains **pending**.

**Milestone 12** (implemented locally; live provider verification outstanding): tools & integrations.

**Milestone 12** (done, local): a central tool registry (HTTP/REST, GitHub, Slack, email/SMTP, Google Drive, web
search), encrypted integration connections (API key / OAuth, rotation, revocation), an LLM tool-calling loop
wired into agent execution (arguments validated, permissions re-checked server-side, SSRF-safe egress, tool
execution history, configurable human approval bound to the exact arguments), and a Tools & integrations UI —
see [docs/tools-and-integrations.md](docs/tools-and-integrations.md), including **which integrations were
exercised live and which still need your credentials**. Production deployment remains **pending**.


**Milestone 11** (done, local): Human Approval nodes pause a workflow at a persisted LangGraph checkpoint
(PostgreSQL, tenant RLS), create approval requests with assignment/RBAC, multi-approver and expiry, resume the
same execution on decision, plus an approval inbox UI, in-app notifications and audit history — see
[docs/human-approval.md](docs/human-approval.md). Production deployment remains **pending**.

**Milestone 10** (done, local): schedule (one-time / interval / cron, timezone + DST aware),
webhook (HMAC-signed, replay-protected, rate-limited) and internal-event triggers that start published
workflows through the existing queue, an Automation UI, and trigger nodes in the builder — see
[docs/triggers-and-automation.md](docs/triggers-and-automation.md). Production deployment remains **pending**.

**Milestone 1** (done): drag-and-drop workflow editor, 6 node types,
versioned workflow JSON format, workflow CRUD + draft autosave API.

**Milestone 2** (done): proper multi-tenant database foundation —

- SQLAlchemy models for `User`, `Tenant`, `Membership`, `Role`,
  `Permission`, `RolePermission`, `Invitation`, `RefreshToken`, `AuditLog`
  ([app/models/identity.py](backend/app/models/identity.py)). See
  [docs/database-design.md](docs/database-design.md) for the full schema.
- `workflows`/`workflow_versions` now reference real `tenants.id` /
  `users.id` UUID foreign keys (previously free-form strings).
- A `TenantContext` dependency
  ([app/core/tenant_context.py](backend/app/core/tenant_context.py))
  resolves the active tenant from a verified `Membership` row on every
  request — never from a client-supplied id.
- PostgreSQL row-level security (RLS), **forced** on every tenant-owned
  table, enforced for a dedicated non-superuser `agentsphere_app` role
  used for all runtime traffic. See [docs/security.md](docs/security.md).
- An idempotent seed script for the permission/role catalog and dev data.

**Milestone 3** (done): a functional workflow execution engine on
FastAPI + LangGraph —

- Structural + per-node-type workflow validation
  ([app/engine/validation.py](backend/app/engine/validation.py)) —
  unique node ids, valid edges, exactly one trigger, at least one
  output, no cycles, no unreachable nodes, required config per node type.
- Publish/version-immutability: publishing snapshots the draft into a new
  immutable `WorkflowVersion` and opens a fresh draft for continued
  editing.
- `WorkflowExecution` / `NodeExecution` models, RLS-protected like every
  other tenant-owned table.
- A node executor registry with 4 built-in executors — Manual Trigger, AI
  Agent (OpenAI via LangChain), If/Else Condition (safe operators, never
  `eval()`), Output — plus a LangGraph compiler and in-process execution
  service. See [docs/workflow-engine.md](docs/workflow-engine.md) and
  [docs/workflow-definition-schema.md](docs/workflow-definition-schema.md).
- Execution history API (`GET /executions`, `GET /executions/{id}`,
  `GET /executions/{id}/nodes`).

**Milestone 4** (done): real authentication and role-based authorization —

- `POST /auth/register`, `/login`, `/refresh`, `/logout`, `GET /auth/me`
  ([app/api/v1/auth.py](backend/app/api/v1/auth.py)) — Argon2 password
  hashing, short-lived JWT access tokens, rotating opaque refresh tokens
  with reuse/replay detection (an already-rotated token being replayed
  revokes its entire token family).
- `POST /organizations`, `GET /organizations`,
  `GET /organizations/{id}`, `POST /organizations/{id}/switch`
  ([app/api/v1/organizations.py](backend/app/api/v1/organizations.py)) —
  transactional organization creation (grants the creator `owner`), and
  membership-verified lookups (404, never 403, for non-members).
- RBAC: `require_permission(...)` / `require_role(...)` dependencies
  ([app/core/authorization.py](backend/app/core/authorization.py)),
  applied to every workflow/execution route, enforcing the seeded
  owner/admin/member/viewer permission matrix.
- In-process rate limiting on login/registration
  ([app/core/rate_limit.py](backend/app/core/rate_limit.py)) and an
  audit-log helper ([app/core/audit.py](backend/app/core/audit.py)) wired
  into every auth/organization mutation.
- See [docs/authentication.md](docs/authentication.md) for the full flow,
  token lifecycle, role/permission matrix, and API examples.

Not yet implemented (planned for later milestones — see
[docs/architecture.md](docs/architecture.md#milestone-plan)):

- Human-in-the-loop approvals via LangGraph interrupts, automatic
  triggers, webhooks, and scheduling.
- `api_request` and `human_approval` node executors (the node types exist
  in the schema; executing a workflow that uses one is rejected clearly).
- Invitation acceptance flow and email verification (the `Invitation`
  data model exists; there's no `/invitations/{token}/accept` endpoint
  yet).

## Project layout

```
frontend/   React + TypeScript + @xyflow/react + Tailwind + shadcn/ui
backend/    FastAPI + SQLAlchemy 2.0 + Alembic + PostgreSQL
podman-compose.yml   Local dev Postgres + Redis
```

## Running locally

### 1. Start Postgres and Redis

```bash
podman-compose -f podman-compose.yml up -d
```

### 2. Backend

```bash
cd backend
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env   # adjust if needed
alembic upgrade head        # creates tables, RLS policies, and the agentsphere_app role
python -m app.db.seed       # idempotent: permission catalog, default roles, dev tenant/user
uvicorn app.main:app --reload --port 8000

# separate terminal: async execution worker (also runs the schedule tick)
arq app.worker.WorkerSettings
```

API docs: http://localhost:8000/docs

Two Postgres roles are involved (see [docs/security.md](docs/security.md)):
`agentsphere` (the Postgres superuser created by the container; used only
for Alembic migrations and seeding) and `agentsphere_app` (a restricted,
RLS-enforced role — created by the `9739ccbae3f5` migration — used for
all FastAPI runtime connections via `APP_DATABASE_URL`).

The backend trusts tenant identity only from a verified JWT + a validated
`Membership` row (see `app/core/security.py` and
`app/core/tenant_context.py`). In development, mint a test token for the
seeded dev user/tenant:

```bash
curl -X POST http://localhost:8000/api/v1/auth/dev-token \
  -H 'Content-Type: application/json' -d '{}'
```

This endpoint is automatically disabled outside `ENVIRONMENT=development`.

### 3. Workflow execution engine (optional: AI Agent nodes)

Set `OPENAI_API_KEY` in `backend/.env` if you want to execute workflows
that use an `ai_agent` node (Manual Trigger / If-Else / Output nodes work
without it). See [docs/workflow-engine.md](docs/workflow-engine.md) for
the full architecture and a curl walkthrough of create → validate →
publish → execute. Async worker behavior, retry/cancellation semantics,
and queue settings are documented in
[docs/background-workers.md](docs/background-workers.md).

### 4. Frontend

```bash
cd frontend
npm install
npm run dev
```

App: http://localhost:5173 (requests to `/api/*` are proxied to the backend
at `http://localhost:8000`).

## Database & multi-tenancy

Full design in [docs/database-design.md](docs/database-design.md) (ER
diagram, tables, constraints, indexes) and
[docs/security.md](docs/security.md) (tenant isolation, RLS, roles,
transaction boundaries). Summary:

- **Shared database, shared schema** multi-tenancy. Every tenant-owned
  table carries `tenant_id`; global `User` accounts are never duplicated
  per tenant — the only link is `Membership` (`unique(user_id, tenant_id)`).
- **Tenant identity is never trusted from the client.** A `TenantContext`
  dependency re-derives the active tenant from a real, active `Membership`
  row on every request.
- **Row-level security is enforced in Postgres itself**, not just in
  application code: RLS is enabled and **forced** on `workflows`,
  `workflow_versions`, `workflow_executions`, `node_executions`,
  `memberships`, `roles`, `invitations`, and `audit_logs`, using a
  transaction-local `app.current_tenant_id` setting. Runtime traffic
  connects as a dedicated, non-superuser `agentsphere_app` role so these
  policies can never be bypassed.

Common Alembic commands (run from `backend/`, with `.venv` activated):

```bash
alembic upgrade head              # apply all migrations
alembic downgrade -1              # roll back the last migration
alembic revision --autogenerate -m "description"   # new migration from model changes
alembic current                   # show applied revision
python -m app.db.seed             # re-run the idempotent seed script
```

Manually verifying RLS (see [docs/security.md](docs/security.md#manually-verifying-rls)
for the full walkthrough):

```bash
# Connect as the restricted role and confirm it cannot see another
# tenant's rows without the matching app.current_tenant_id context set.
podman exec -it agentsphere-postgres psql -U agentsphere_app -d agentsphere
```

## Testing

```bash
# Backend (requires Postgres running; creates a disposable agentsphere_test DB
# and replays the real Alembic migrations against it on every test run, so
# RLS policies and the agentsphere_app role are exercised, not just mocked)
cd backend && source .venv/bin/activate && pytest

# Frontend
cd frontend && npm test
```
