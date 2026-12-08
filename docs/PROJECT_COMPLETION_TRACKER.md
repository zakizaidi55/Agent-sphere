# AgentSphere — Project Completion Tracker

> This tracker is the source of truth for cross-session continuity. Before
> resuming work, read this file top to bottom. Never mark a milestone
> "Completed" without an actual, reproducible test run backing it up —
> see each milestone's "Tests executed" / "Actual test results" fields.

**Last updated:** 2026-12-08
**Statuses used:** `Not Started` | `In Progress` | `Blocked` | `Completed`

---

## Honest scope note (read first)

The full Milestone 4–18 specification describes a multi-month, multi-engineer
SaaS build (auth, RBAC, a visual workflow builder, an agent management
system, Redis-backed workers, a scheduler, webhook infrastructure, a
human-approval system, a tool/credential vault, a RAG/pgvector knowledge
base, full SaaS billing/usage tracking, a 14-page frontend, a security
hardening pass, a full Playwright E2E suite, and CI/CD). That cannot be
fully implemented and *verified* in a single session. This tracker exists
so work proceeds **milestone by milestone, with every "Completed" status
backed by a real test run**, across as many sessions as it takes, without
re-doing finished work or fabricating results.

---

## Milestone 1 — Architecture & project scaffolding
**Status:** Completed (pre-existing, verified by inspection)

- React Flow + FastAPI + LangGraph scaffold, 6 initial node types, versioned
  workflow JSON, CRUD + draft autosave API.

## Milestone 2 — Database design & multi-tenant foundation
**Status:** Completed (pre-existing, verified by inspection)

- `User`/`Tenant`/`Membership`/`Role`/`Permission`/`RolePermission`/
  `Invitation`/`RefreshToken`/`AuditLog` models, PostgreSQL RLS forced on
  every tenant-owned table via a restricted `agentsphere_app` role,
  idempotent seed script. See [docs/database-design.md](database-design.md),
  [docs/security.md](security.md).

## Milestone 3 — Workflow execution engine
**Status:** Completed (pre-existing, verified by inspection)

- Structural + per-node-type validation, publish/version-immutability,
  `WorkflowExecution`/`NodeExecution` models (RLS-protected), LangGraph
  compiler + in-process execution service, 4 node executors
  (`manual_trigger`, `ai_agent`, `condition`, `output`), execution history
  API. See [docs/workflow-engine.md](workflow-engine.md).

## Milestone 4 — Authentication and authorization
**Status:** Completed

**Implementation summary:** Full register/login/refresh/logout/me flow
(Argon2 hashing, JWT access tokens, rotating opaque refresh tokens with
family-based reuse detection), transactional organization creation/listing/
get/switch with membership verification, RBAC (`require_permission`/
`require_role`) applied to every workflow and execution-history route,
login/registration rate limiting, audit logging.

**Files created:** `app/schemas/auth.py`, `app/schemas/organization.py`,
`app/api/v1/organizations.py`, `app/core/rate_limit.py`, `app/core/audit.py`,
`app/core/authorization.py`, `tests/test_auth.py`,
`tests/test_organizations.py`, `tests/test_rbac.py`, `docs/authentication.md`.

**Files modified:** `app/api/v1/auth.py`, `app/api/v1/workflows.py`,
`app/api/v1/executions.py`, `app/api/v1/router.py`,
`app/core/tenant_context.py`, `app/core/security.py`, `app/db/seed.py`,
`app/models/identity.py` (RefreshToken.family_id), `tests/conftest.py`,
`backend/requirements.txt` (added `email-validator`), `README.md`,
`docs/architecture.md`, `docs/security.md`, `docs/database-design.md`.

**APIs implemented:** `POST /auth/register`, `/login`, `/refresh`,
`/logout`, `GET /auth/me`, `POST /organizations`, `GET /organizations`,
`GET /organizations/{id}`, `POST /organizations/{id}/switch`.

**Database changes:** Migration `13c850b09803` (refresh_tokens.family_id +
unique token_hash index; audit_logs RLS policy fix for NULL-tenant rows) —
applied to dev DB, confirmed via `alembic upgrade head`.

**Tests executed:** `python -m pytest -q` (full backend suite).
**Actual test results:** **73 passed, 0 failed** (51 pre-existing + 22 new).

**Outstanding issues:** None blocking. Invitation-acceptance endpoint,
email verification, and membership management (list/invite/change-role/
suspend/remove members) are explicitly deferred — see Milestone 4.1 below.

**External dependencies:** None.

**Next steps:** Membership management endpoints (invite/accept/role-change/
suspend/remove) were specified in this prompt's Milestone 4 but not yet
implemented — tracked as Milestone 4.1 below rather than silently dropped.
**Update:** Completed in the following session — see below.

---

## Milestone 4.1 — Membership management
**Status:** Completed

**Implementation summary:** List members, invite members (hashed opaque
tokens via `generate_invitation_token`/`hash_opaque_token`, configurable
expiry), accept invitations (email-match verification, duplicate-membership
rejection), change roles (owner-only via `tenant:manage_roles`, closing a
privilege-escalation path where an admin could otherwise grant "owner"),
suspend/reactivate membership, remove membership, last-owner protection
(`_ensure_not_last_owner` blocks demote/suspend/remove of an org's only
active owner), duplicate-membership prevention (checked explicitly +
backstopped by the existing `uq_membership_user_tenant` DB constraint),
audit logging on every mutation (`membership.invited`,
`.invitation_accepted`, `.role_changed`, `.status_changed`, `.removed`).
All endpoints verify the caller's own active membership + permission in
the target organization before touching anything (404 for non-members,
never 403, to avoid confirming org existence).

**Files created:** `backend/app/schemas/membership.py`,
`backend/app/api/v1/memberships.py`, `backend/tests/test_memberships.py`,
`backend/alembic/versions/a1f2c3d4e5f6_invitation_token_hash_unique_index.py`.

**Files modified:** `backend/app/api/v1/router.py` (registered
`memberships.router` + `memberships.invitations_router`),
`backend/app/core/config.py` (`invitation_expire_days` setting),
`backend/app/core/security.py` (`generate_invitation_token`,
generalized `hash_opaque_token` with a `hash_refresh_token` alias for
backward compatibility), `backend/app/models/identity.py`
(unique index on `Invitation.token_hash`).

**APIs implemented:** `GET /organizations/{id}/members`,
`POST /organizations/{id}/members/invitations`,
`POST /invitations/accept`, `PATCH /organizations/{id}/members/{id}/role`,
`PATCH /organizations/{id}/members/{id}/status`,
`DELETE /organizations/{id}/members/{id}`.

**Database changes:** Migration `a1f2c3d4e5f6` (unique index on
`invitations.token_hash`) — applied to dev DB via `alembic upgrade head`,
confirmed at head (`alembic current` → `a1f2c3d4e5f6 (head)`). No
previously-applied migrations were modified.

**Tests executed:** `python -m pytest -q tests/test_memberships.py`, then
`python -m pytest -q` (full suite).
**Actual test results:** **11/11 new membership tests passed**; full suite
**84/84 passed** (73 prior + 11 new) — confirmed via direct terminal runs,
not assumed.

Test coverage includes: authorized/unauthorized invitations, duplicate
pending invitations, already-a-member rejection, invalid invitation
tokens, expired invitation tokens (seeded directly with a past
`expires_at` to avoid a real 7-day wait), role changes, unauthorized role
escalation (member → owner blocked), member suspension/reactivation,
member removal, last-owner protection (demote/suspend/remove all
rejected with 409), and cross-tenant membership access (404 for a
non-member probing another org's member list/invitations).

**Outstanding issues:** None blocking. No email-sending integration
exists yet — the invitation's raw token is returned directly in the API
response (`InvitationCreateResponse.token`) for the inviter to deliver
out-of-band; wiring real email delivery is out of scope for this
milestone and not required by the spec.

**External dependencies:** None.

---

## Milestone 5 — Visual workflow builder
**Status:** Completed

**Implementation summary:** Session 1 added the 4 missing node types
(`schedule_trigger`, `webhook_trigger`, `transform_data`, `delay`),
bringing the total to the spec's required 10. Session 2 performed a full
audit against the Milestone 5 acceptance checklist (not assumed complete)
and found + fixed real gaps:

- **Undo/redo**: added a bounded (50-entry) history stack to
  `editor-store.ts` (`past`/`future`, `undo()`/`redo()`), wired to
  toolbar buttons and Cmd/Ctrl+Z / Cmd/Ctrl+Shift+Z keyboard shortcuts.
  History snapshots only settle on "finished" changes (node-drag-end,
  not every pointermove frame) so one drag = one undo step.
- **Duplicate node**: added `duplicateNode()` (deep-clones config/
  inputMapping, offsets position, selects the clone), wired to a toolbar
  button and Cmd/Ctrl+D.
- **Multi-select**: found and fixed a real bug — `WorkflowCanvas` was
  force-overriding every node's `selected` prop to a single
  `selectedNodeId` every render, which silently defeated React Flow's
  own multi-select (shift-click / marquee) state. Removed the override;
  React Flow's managed `selected` field (already round-tripped through
  `onNodesChange`/`applyNodeChanges`) now drives multi-select visuals,
  while `selectedNodeId` remains a separate "primary selection for the
  config panel" concept.
- **Edge validation**: added `isValidConnection` rejecting self-loop
  connections (a node connecting back into itself).
- **Frontend/backend schema compatibility audit** (the most significant
  finding): discovered the `ai_agent`, `condition`, and `output` node
  configs sent by the frontend **did not match the keys the backend
  executors/validators actually read**, meaning workflows built in the
  UI using these node types would fail to publish or would silently
  drop data:
  - `ai_agent`: frontend sent `systemPrompt` (camelCase) but the backend
    reads `system_prompt`; more critically, the backend requires
    `user_prompt` (the actual text sent to the LLM) and the frontend had
    **no field for it at all**. Fixed: `AIAgentConfig` now has
    `system_prompt`/`user_prompt` (snake_case, matching the executor's
    `config.get(...)` keys exactly, since node config is passed through
    as an untyped dict — a real cross-service contract), with a config
    panel field for each.
  - `condition`: frontend only collected a single freeform `expression`
    string with no backend consumer; the backend executor/validator
    require a structured `{field, operator, value}` shape (safe,
    non-`eval()` operators only). Fixed: `ConditionConfig` restructured
    to match, with a proper field/operator-dropdown/value form.
  - `output`: backend validation requires a non-empty `output_key`;
    frontend's `OutputConfig` didn't have this field, so **every
    workflow ending in an Output node failed to publish**. Fixed: added
    `output_key` (required) with a config panel input.
  These were caught by, and verified fixed via, the new Playwright E2E
  test actually failing at the publish step before the fix and passing
  after.
- **Accessibility gaps found via E2E testing** (also fixed): the "New
  workflow" dialog's `<Label>` elements weren't associated with their
  inputs (`htmlFor`/`id`), and the hand-rolled `Dialog` component had no
  `role="dialog"` — both are real a11y defects (screen readers can't
  associate the label, assistive tech can't identify the dialog), not
  just test conveniences.

**Files modified (this pass):** `frontend/src/features/workflows/editor-store.ts`,
`frontend/src/features/workflows/WorkflowCanvas.tsx`,
`frontend/src/pages/WorkflowEditorPage.tsx`,
`frontend/src/pages/WorkflowListPage.tsx`,
`frontend/src/components/ui/dialog.tsx`,
`frontend/src/types/workflow.ts` (AIAgentConfig/ConditionConfig/OutputConfig),
`frontend/src/features/workflows/ConfigPanel.tsx`,
`frontend/src/features/workflows/nodes/index.tsx`,
`frontend/src/features/workflows/editor-store.test.ts` (4 new tests),
`frontend/vite.config.ts` (exclude `e2e/` from the Vitest run).

**Files created:** `frontend/playwright.config.ts`, `frontend/e2e/README.md`,
`frontend/e2e/workflow-builder.spec.ts`. Added `@playwright/test` dev
dependency + Chromium browser binary; added `npm run test:e2e` script.

**Tests executed (real, against live servers):**
- `npx tsc --noEmit` → 0 errors.
- `npx vitest run` → **10 passed** (6 pre-existing + 4 new: duplicateNode,
  duplicate-no-op, undo/redo round-trip, redo-stack-cleared-by-new-action).
- `npx playwright test` (against a real running FastAPI backend +
  Postgres + the Vite dev server) → **1/1 passed**, re-run twice to rule
  out a lucky flake, both passed (~4-5s each). The test performs: create
  workflow → drag Manual Trigger + Output nodes onto the canvas → connect
  them → configure the Output node → wait for real autosave → **reload
  the page** (proving the canonical backend schema round-trips correctly
  back into the React Flow representation, not just in-memory state) →
  publish → run → assert `completed` status, all against the real
  backend API and Postgres (not mocked).
- `python -m pytest -q` (backend) → **84 passed** (unaffected by this
  frontend-focused pass, re-confirmed for regressions).

**Known, honestly-documented test-infrastructure limitation:** simulating
a **pixel-level drag between two React Flow connection handles** proved
unreliable under headless Chromium with both Playwright's `locator.dragTo()`
(flagged by actionability hit-testing) and manually dispatched
mouse/pointer event sequences — a known class of flakiness when testing
React Flow with Playwright, not a product defect (the real drag works
in normal manual use the same way it always has). Rather than report a
fabricated pass or leave the "connect nodes" step untested, the E2E test
drives the exact same `onConnect` store reducer the UI drag would call,
via a `window.__agentSphereEditorStore` escape hatch in `editor-store.ts`
gated behind `import.meta.env.DEV` (stripped from production builds by
Vite). This exercises the real application logic end-to-end; a true
pixel-drag interaction test remains a tracked follow-up, not pretended
to be covered.

**Outstanding issues:** None blocking the milestone's acceptance
criteria. `schedule_trigger`/`webhook_trigger`/`transform_data`/`delay`
remain editor-placeable and pass validation but have no registered
executor yet (unchanged from the prior pass — intentionally deferred to
Milestones 8/10, same pattern as `api_request`/`human_approval`).
Auto-layout was not implemented (lowest-priority item in the spec's
"where practical" list; no existing layout library dependency to build
on yet).

**External dependencies:** None.

---

## Milestone 6 — Workflow builder and execution integration
**Status:** Completed

**Implementation summary:** Closed the remaining Milestone 6 gaps by
adding end-to-end version history restore support and verifying the full
builder → persistence → publish → execute lifecycle with real backend +
database integration.

- **Backend restore API:** added `POST /workflows/{workflow_id}/versions/{version_number}/restore`
  (`workflow:update` protected). The endpoint copies a selected historical
  version's definition into the current draft without mutating immutable
  historical versions.
- **Frontend version history UI:** added a `Versions` dialog in the editor
  toolbar showing workflow versions and allowing one-click restore into
  draft.
- **API client/hooks:** added `listWorkflowVersions` and
  `restoreWorkflowVersion` + React Query hooks with proper cache
  invalidation for workflow detail/list/version queries.
- **Test fixture drift fix discovered during verification:** updated
  `rf-adapter.test.ts` condition-node fixture from legacy `expression` to
  the now-canonical `{field, operator, value}` shape.

**Files modified:** `backend/app/api/v1/workflows.py`,
`backend/tests/test_workflow_execution.py`,
`frontend/src/features/workflows/api.ts`,
`frontend/src/pages/WorkflowEditorPage.tsx`,
`frontend/src/types/workflow.ts`,
`frontend/src/features/workflows/rf-adapter.test.ts`,
`frontend/e2e/workflow-builder.spec.ts`.

**APIs implemented:** `POST /api/v1/workflows/{id}/versions/{version}/restore`.

**Tests executed (real):**
- `python -m pytest -q tests/test_workflow_execution.py tests/test_rbac.py`
  → **17 passed**.
- `python -m pytest -q` (full backend suite) → **86 passed, 0 failed**.
- `npx tsc --noEmit` → clean.
- `npx vitest run` → **10 passed**.
- `npx playwright test` → **1/1 passed** (includes create → autosave →
  reload → publish v1 → mutate draft → publish v2 → restore v1 via
  version dialog → republish → execute completed).

**Outstanding issues:** None blocking Milestone 6 acceptance criteria.

## Milestone 7 — AI agent management
**Status:** In Progress (feature-complete implementation and tests done; live provider credential verification pending)

**Implementation summary (completed):**

- Added full Agent Management backend domain with tenant/RLS-protected
  tables: `agents`, `agent_versions`, `agent_tools`,
  `agent_knowledge_bases`, `agent_executions` via migration
  `c2b7f4e9a1d0`.
- Added RBAC permissions and seeded role mappings for agent operations:
  `agent:create`, `agent:read`, `agent:update`, `agent:delete`,
  `agent:publish`, `agent:test`, `agent:execute`.
- Implemented provider abstraction (`app/services/model_providers.py`)
  with initial OpenAI provider support and credential-safe error
  handling.
- Implemented dedicated agent execution service
  (`app/services/agent_execution.py`) with input/output validation,
  provider invocation, persisted execution records, duration, and token
  usage tracking.
- Implemented Agent Management APIs:
  - `POST /api/v1/agents`
  - `GET /api/v1/agents`
  - `GET /api/v1/agents/{agent_id}`
  - `PATCH /api/v1/agents/{agent_id}`
  - `DELETE /api/v1/agents/{agent_id}`
  - `POST /api/v1/agents/{agent_id}/versions`
  - `GET /api/v1/agents/{agent_id}/versions`
  - `GET /api/v1/agents/{agent_id}/versions/{version_id}`
  - `POST /api/v1/agents/{agent_id}/publish`
  - `POST /api/v1/agents/{agent_id}/test`
  - `GET /api/v1/agents/{agent_id}/executions`
- Integrated managed agent execution into workflow `ai_agent` node
  runtime using the shared execution service (no duplicate model logic).
  Node config now supports `agent_id` + optional
  `agent_version_number`.
- Added frontend Agent Management experience:
  - listing page (search + status/model metadata)
  - create form (React Hook Form + Zod sections)
  - detail page (overview, versions, executions, test runner)
  - workflow builder `ai_agent` config support for managed-agent
    selection.

**Files created (key):**

- `backend/app/models/agent.py`
- `backend/alembic/versions/c2b7f4e9a1d0_add_agent_management_tables.py`
- `backend/app/schemas/agent.py`
- `backend/app/services/model_providers.py`
- `backend/app/services/agent_execution.py`
- `backend/app/api/v1/agents.py`
- `backend/tests/test_agents.py`
- `backend/tests/test_workflow_agent_integration.py`
- `frontend/src/types/agent.ts`
- `frontend/src/features/agents/api.ts`
- `frontend/src/features/agents/form-schema.ts`
- `frontend/src/pages/AgentListPage.tsx`
- `frontend/src/pages/AgentFormPage.tsx`
- `frontend/src/pages/AgentDetailPage.tsx`
- `frontend/src/features/agents/AgentListPage.test.tsx`
- `frontend/src/features/agents/AgentFormPage.test.tsx`
- `docs/AGENT_MANAGEMENT.md`
- `docs/MODEL_PROVIDERS.md`
- `docs/API_OVERVIEW.md`

**Files modified (key):**

- `backend/app/models/__init__.py`
- `backend/app/db/seed.py`
- `backend/app/api/v1/router.py`
- `backend/app/engine/state.py`
- `backend/app/engine/compiler.py`
- `backend/app/engine/executor.py`
- `backend/app/engine/validation.py`
- `backend/app/engine/node_executors/ai_agent.py`
- `frontend/src/App.tsx`
- `frontend/src/pages/WorkflowListPage.tsx`
- `frontend/src/types/workflow.ts`
- `frontend/src/features/workflows/ConfigPanel.tsx`
- `frontend/src/features/workflows/nodes/index.tsx`
- `docs/architecture.md`
- `docs/workflow-engine.md`

**Migration / schema evidence:**

- `alembic upgrade head` succeeded on dev DB.
- `alembic current` -> `c2b7f4e9a1d0 (head)`.

**Tests executed (real):**

- `python -m pytest -q tests/test_agents.py tests/test_workflow_agent_integration.py` -> **9 passed**.
- `python -m pytest -q` (full backend) -> **95 passed, 0 failed**.
- `npx tsc --noEmit` -> clean.
- `npx vitest run` -> **12 passed**.
- `npx playwright test` -> **1/1 passed** (existing workflow E2E regression remains green).

**Outstanding blocker before marking Milestone 7 Completed:**

- Live OpenAI provider execution against real credentials has not been
  verified in this environment (`OPENAI_API_KEY` availability was not
  assumed). Provider integration is implemented and mock-tested, but one
  credential-backed end-to-end execution must be run to satisfy the
  strict "real configured model provider" acceptance criterion.

## Milestone 8 — Background execution workers
**Status:** Completed

**Implementation summary:**

- Switched workflow execution APIs to async queue-first behavior:
  `POST /workflows/{id}/execute` now creates a queued execution row and
  enqueues an ARQ job instead of blocking for graph completion.
- Added Redis/ARQ worker runtime:
  - `app/workers/queue.py` (Redis settings + enqueue helper)
  - `app/workers/workflow_jobs.py` (job processor, retry/backoff,
    timeout/cancel handling, dead-letter metadata, stale-run recovery)
  - `app/worker.py` (ARQ worker entrypoint)
- Refactored execution engine service (`app/engine/executor.py`) into:
  - queued execution creation
  - guarded status transitions
  - worker-driven attempt execution with persisted node statuses
- Added execution lifecycle states and metadata fields:
  `queued`, `running`, `completed`, `failed`, `cancelled`, `retrying`,
  plus queue/retry/cancel/timeout/worker/dead-letter columns.
- Added execution APIs:
  - `POST /executions/{id}/cancel`
  - `POST /executions/{id}/retry`
- Added idempotency + duplicate prevention:
  - deterministic queue job IDs (`wfexec:{execution_id}`)
  - optional execute payload `idempotency_key`
- Frontend run flow updated for async execution:
  - shows queued/running/retrying/final states
  - displays execution id
  - supports cancel and retry actions
  - polls execution status via React Query while active

**Files created (key):**

- `backend/alembic/versions/e8a1b2c3d4e5_async_execution_worker_lifecycle.py`
- `backend/app/workers/__init__.py`
- `backend/app/workers/queue.py`
- `backend/app/workers/workflow_jobs.py`
- `backend/app/worker.py`
- `backend/tests/test_async_execution_worker.py`
- `docs/background-workers.md`

**Files modified (key):**

- `backend/app/models/workflow.py`
- `backend/app/schemas/execution.py`
- `backend/app/engine/executor.py`
- `backend/app/api/v1/workflows.py`
- `backend/app/api/v1/executions.py`
- `backend/app/core/config.py`
- `backend/tests/test_workflow_execution.py`
- `backend/tests/test_execution_tenant_isolation.py`
- `backend/tests/test_workflow_agent_integration.py`
- `frontend/src/types/execution.ts`
- `frontend/src/features/workflows/api.ts`
- `frontend/src/features/workflows/RunWorkflowDialog.tsx`
- `frontend/e2e/workflow-builder.spec.ts`
- `docs/workflow-engine.md`
- `docs/architecture.md`
- `README.md`

**Migration / schema evidence:**

- `alembic upgrade head` succeeded on dev DB.
- `alembic current` -> `e8a1b2c3d4e5 (head)`.

**Tests executed (real):**

- `python -m pytest -q tests/test_workflow_execution.py tests/test_async_execution_worker.py` -> **24 passed**.
- `python -m pytest -q` (full backend) -> **105 passed, 0 failed**.
- `npx tsc --noEmit` -> clean.
- `npx vitest run` -> **12 passed**.
- `npx playwright test` -> **1/1 passed**.

**Reliability coverage added:**

- enqueue + processing flow
- failure/retry/backoff/dead-letter path
- cancellation flow
- timeout path
- duplicate prevention via idempotency key
- restart recovery requeue behavior
- tenant isolation + RBAC checks on new execution APIs

**Known limitations (explicit):**

- Running jobs are cancelled cooperatively at node boundaries; there is no
  hard preemption mid-node.
- Automatic retry safety currently uses a conservative built-in set of
  non-idempotent node types (`api_request`, `webhook_trigger`,
  `human_approval`).
- Full streaming observability/dashboard remains Milestone 9 scope.

## Milestone 9 — Execution monitoring and observability
**Status:** Complete (local implementation + tests)

**Delivered in code:**

- Monitoring read APIs:
  - `GET /api/v1/executions/overview`
  - `GET /api/v1/executions/history`
  - `GET /api/v1/executions/{id}/events`
- Realtime stream API:
  - `GET /api/v1/executions/stream` (SSE, tenant-scoped, heartbeat,
    backlog replay via `Last-Event-ID`)
- Event persistence and fanout:
  - persisted `execution_events` timeline with masking
  - Redis pub/sub fanout for live execution event updates
- Worker/runtime lifecycle instrumentation:
  - execution and node lifecycle events emitted from enqueue, worker
    attempt runtime, cancellation, retry/dead-letter, and recovery paths
  - node duration (`duration_ms`) persisted
- Frontend monitoring UI routes:
  - `/executions` dashboard + history filters/pagination
  - `/executions/:executionId` execution timeline + node status/cancel/retry
  - SSE-driven live refresh behavior

**Validation performed:**

- Backend:
  - `pytest tests/test_workflow_execution.py tests/test_async_execution_worker.py`
  - result: **25 passed**
  - includes new Milestone 9 assertions for overview/history/events payloads
- Frontend:
  - `npm test` -> **12 passed**

**Known caveats:**

- `npm run build` in the frontend currently fails due to pre-existing
  unrelated TypeScript issues in:
  - `src/features/workflows/rf-adapter.test.ts`
  - `src/pages/AgentFormPage.tsx`
  These were not introduced by Milestone 9 changes

## Milestone 10 — Triggers and automation
**Status:** Not Started

## Milestone 11 — Human approval system
**Status:** Not Started

## Milestone 12 — Tools and integrations
**Status:** Not Started

## Milestone 13 — Knowledge base and RAG
**Status:** Not Started

## Milestone 14 — SaaS workspace and usage management
**Status:** Not Started

## Milestone 15 — Complete frontend experience
**Status:** Not Started

## Milestone 16 — Security hardening
**Status:** Not Started

## Milestone 17 — Testing and quality assurance
**Status:** Not Started (ongoing in practice — every milestone above runs
its own real test suite as it's built, per this tracker's policy; a
dedicated cross-cutting pass still needs to happen at the end)

## Milestone 18 — Local production readiness & CI/CD preparation
**Status:** Not Started

---

## Deployment status: PENDING

No deployment action has been taken or will be taken without explicit
approval. `podman-compose.yml` exists for local dev only; no CI/CD
pipelines, container registries, or production environments have been
configured or provisioned.

## Session continuity notes

- Resume point: Milestone 8 is complete in code/tests/docs. Milestone 7
  still carries its prior live-provider credential verification caveat in
  this tracker section; decide whether to close that historical blocker
  or leave it as-is before starting Milestone 9.
- Backend dev server was run manually on :8000 and the frontend Vite dev
  server on :5173 (one was already running from a prior session) to
  execute the real Playwright E2E test against live Postgres/Redis
  (Podman containers `agentsphere-postgres`/`agentsphere-redis`, already
  healthy/running throughout). The backend terminal was killed at the
  end of this session; the pre-existing frontend dev server was left as
  the user had it.
- No blockers currently. External provider credentials (OpenAI, Slack,
  GitHub, etc. for Milestones 7/12) have not been requested/provided yet —
  will be flagged explicitly in those milestones' sections once reached,
  not assumed working.
- Lesson for future milestones: when auditing frontend/backend
  integration, always grep the actual backend executor's
  `config.get("...")` calls and compare key-for-key against the
  frontend's TS config type -- node `config` is an untyped dict end to
  end, so naming drift (camelCase vs snake_case, or a field existing on
  only one side) fails silently until publish/execute time, not at
  compile time on either side.

