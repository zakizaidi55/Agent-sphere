# AgentSphere — Visual Workflow Builder Architecture

## Overview

AgentSphere's Visual Workflow Builder lets users compose agentic workflows
(trigger → agent → condition → approval → output) on a visual canvas and
run them server-side with checkpointed, resumable execution.

```mermaid
graph LR
  subgraph Frontend [React + @xyflow/react]
    Editor[Workflow Editor]
    Dashboard[Execution Dashboard]
  end

  subgraph Backend [FastAPI]
    API[Workflows API]
    Engine[Workflow Engine\n(compiler + executors)]
  end

  subgraph Workers [ARQ Workers]
    Runner[LangGraph Runner]
  end

  DB[(PostgreSQL)]
  Redis[(Redis)]

  Editor -- REST --> API
  Dashboard -- SSE --> API
  API -- persists --> DB
  API -- enqueue job --> Redis
  Redis -- dequeue --> Runner
  Runner -- loads published version --> DB
  Runner -- checkpoints --> DB
  Runner -- publishes status --> Redis
  API -- streams status --> Dashboard
```

## Core concepts

### AI agent management (milestone 7)

Milestone 7 adds a tenant-scoped Agent Management domain used by both
direct API testing and workflow runtime execution.

- `Agent` stores metadata/lifecycle (`draft`/`published`/`archived`)
  and tracks the currently published version number.
- `AgentVersion` stores immutable publishable configuration snapshots
  (model provider/name, prompts, IO schema, limits, and extension
  configuration).
- `AgentExecution` stores test/runtime execution records, output/error,
  token usage, and duration.

The workflow `ai_agent` node now supports two modes:

- Direct prompt mode (`system_prompt` + `user_prompt`) for simple
  draft-time experimentation.
- Managed agent mode (`agent_id` + optional `agent_version_number`),
  which resolves and executes an AgentVersion through the shared Agent
  execution service. This avoids duplicate LLM invocation logic and keeps
  RBAC, validation, token accounting, and auditing consistent.

### Versioned workflow definition

The persisted workflow format (`WorkflowDefinition`) is independent of
React Flow's runtime node/edge shape. This lets the editor library change
without migrating stored data, and lets the backend/execution engine
consume a stable contract.

- Frontend type: [frontend/src/types/workflow.ts](../frontend/src/types/workflow.ts)
- Backend schema: [backend/app/schemas/workflow.py](../backend/app/schemas/workflow.py)
- Adapter between the two representations:
  [frontend/src/features/workflows/rf-adapter.ts](../frontend/src/features/workflows/rf-adapter.ts)

A `WorkflowDefinition` contains:

- `nodes[]` — id, type, name, canvas position, type-specific `config`, and
  an `inputMapping` describing where each input comes from (a reference to
  another node's output, or a literal value).
- `edges[]` — source/target node ids, optional handle ids (used for
  branching nodes like `condition` and `human_approval`), and an optional
  label.
- `variables` — workflow-level variables available to all nodes.

### Node types (milestone 1)

| Type | Purpose | Outputs |
| --- | --- | --- |
| `manual_trigger` | Starts a workflow run | `triggeredAt` |
| `ai_agent` | Calls an LLM-backed agent | `response`, `tokenUsage` |
| `api_request` | Calls an external HTTP API | `status`, `body` |
| `condition` | If/Else branching | `true`, `false` |
| `human_approval` | Pauses for human decision | `approved`, `rejected` |
| `output` | Terminal node, produces the workflow result | — |

Each node type has its own config schema (enforced today at the UI layer
via TypeScript types; stricter server-side validation lands in milestone 2).

### Workflows & versions (backend)

- `Workflow` — tenant-scoped row holding `name`, `description`, `status`,
  and which version (if any) is currently published.
- `WorkflowVersion` — an immutable-once-published snapshot of a
  `WorkflowDefinition` (JSONB). Milestone 1 keeps a single mutable
  `draft` version per workflow; publishing (milestone 2/3) will snapshot
  the draft into a new, immutable published version.

### Multi-tenant security

- Every table that stores workflow data carries a `tenant_id` column
  (a real `UUID` foreign key into `tenants.id`, as of Milestone 2).
- `tenant_id` is **only** ever derived from a verified `Membership` row —
  never from a path, query, or body parameter supplied by the client. See
  [docs/security.md](security.md) for the full design, including
  PostgreSQL row-level security (RLS), which is **forced** on every
  tenant-owned table as a database-level backstop independent of
  application code.
- All queries additionally filter by the authenticated tenant id in
  application code too (`app/api/v1/workflows.py::_get_owned_workflow`),
  and return `404` (not `403`) for cross-tenant access attempts to avoid
  confirming a resource's existence to an unauthorized caller.
- The same rule applies to the execution engine (Milestone 3): executions
  and node executions are tenant-owned, RLS-protected rows, and the
  execution service re-verifies workflow ownership before running
  anything. The same rule will apply to ARQ workers once background
  execution is implemented (milestone 5): workers re-derive and re-check
  tenant ownership from the execution record, never trusting a tenant id
  passed in the job payload alone.

## Milestone plan

1. **Visual editor & workflow persistence** *(done)* — editor, custom
   nodes, config panel, versioned JSON format, CRUD + draft autosave API.
2. **Database design & multi-tenant foundation** *(done)* — `User`,
   `Tenant`, `Membership`, `Role`, `Permission`, `Invitation`,
   `RefreshToken`, `AuditLog` models; `workflows`/`workflow_versions`
   repointed to real tenant/user foreign keys; `TenantContext` dependency;
   PostgreSQL row-level security enforced via a dedicated, restricted
   `agentsphere_app` database role; idempotent seed script. See
   [docs/database-design.md](database-design.md) and
   [docs/security.md](security.md).
3. **Workflow execution engine** *(done)* — structural + per-node-type
   validation; publish/version-immutability; `WorkflowExecution` /
   `NodeExecution` models (RLS-protected); node executor registry
   (`manual_trigger`, `ai_agent`, `condition`, `output`); a LangGraph
  compiler + execution service primitives; execution history API. See
   [docs/workflow-engine.md](workflow-engine.md) and
   [docs/workflow-definition-schema.md](workflow-definition-schema.md).
4. **Authentication and authorization** *(done)* — registration/login/
   refresh/logout/`me` endpoints (Argon2 password hashing, short-lived
   JWT access tokens, rotating refresh tokens with reuse/replay
   detection); organization (tenant) creation/listing/switching with
   membership verification; RBAC (`require_permission`/`require_role`)
   applied to every workflow/execution route against the seeded
   owner/admin/member/viewer permission matrix; login/registration rate
   limiting; audit logging. See
   [docs/authentication.md](authentication.md).
5. **Background workers** *(done)* — Redis/ARQ job queue; FastAPI creates execution
   records and enqueues jobs; workers load the exact published version and
  run it via LangGraph; execution/node statuses persisted with retries,
  backoff, timeout, cancellation, and recovery safeguards.
6. **Triggers, approvals, monitoring** — automatic triggers, human-in-the
   loop approval via LangGraph interrupts + checkpoints, SSE-driven
   execution dashboard (status, current node, duration, token usage/cost,
   error details).
7. **AI agent management** *(implemented; live-provider credential
  verification pending)* — agent CRUD, immutable version publishing,
  provider abstraction (`openai` initial implementation), test
  executions with persisted usage/duration, and workflow-node managed
  agent integration.

Each milestone adds its own tests (unit, integration, e2e) and updates
this document + the root README before moving to the next.
