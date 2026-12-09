# AgentSphere — Project Completion Tracker

> This tracker is the source of truth for cross-session continuity. Before
> resuming work, read this file top to bottom. Never mark a milestone
> "Completed" without an actual, reproducible test run backing it up —
> see each milestone's "Tests executed" / "Actual test results" fields.

**Last updated:** 2026-12-09 (Milestone 15 complete locally; M12 live provider verification outstanding)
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
**Status:** Completed (local implementation, tests and docs; **production deployment pending** — nothing deployed)

Full design, security model, config reference and Podman instructions:
`docs/triggers-and-automation.md`.

**Delivered:**

- **Schedules** (one-time / interval / cron, IANA timezone, DST-aware, start/end
  dates, enable/disable/pause/resume, next/last run + status). Durable in
  `workflow_triggers.next_run_at`; hosted as an ARQ cron tick inside the existing
  worker (and optional `python -m app.scheduler`). `FOR UPDATE SKIP LOCKED` claim +
  unique `trigger_runs(trigger_id, idempotency_key)` => no duplicate firing across
  instances; commit-then-enqueue with stranded-execution sweep for crash recovery;
  misfire coalescing/grace; auto-pause after repeated failures.
- **Webhooks** (`/api/v1/hooks/{public_id}`): per-trigger endpoint, methods, HMAC
  signature (timestamp tolerance + replay protection) or shared-secret auth, secrets
  encrypted at rest and shown once, rotation with grace window, JSON-Schema payload
  validation, body-size limit, Redis-backed rate limiting, `Idempotency-Key`, delivery
  log, tenant resolved only via a SECURITY DEFINER lookup.
- **Events**: extensible registry + dispatcher (workflow completed/failed, agent
  completed wired to real emitters; approval/KB event types registered, emitters arrive
  with M11/M13), payload validation, tenant from emitting row, idempotent, recursion
  guard (chain + depth cap).
- **Builder**: `schedule_trigger`/`webhook_trigger` nodes are trigger *declarations*
  (compiled out of the graph, no edges), validated at publish and synced to triggers.
  New config forms; canvas summaries.
- **Automation UI** (`/automation`, `/automation/:id`): real backend data; create/edit,
  pause/resume/enable/disable, schedule preview, webhook endpoint details, one-time secret
  reveal, rotate secret, execution history, webhook deliveries, delete (API-created).
- RBAC (`trigger:read|create|update|delete|rotate_secret`), RLS on all new tables,
  tenant isolation (404 cross-tenant), audit logging (`trigger.*`, no secrets).

**Files created:**

- Backend: `alembic/versions/a3c4d5e6f7a8_triggers_and_automation.py`,
  `app/models/trigger.py`, `app/schemas/trigger.py`, `app/api/v1/triggers.py`,
  `app/api/v1/webhooks.py`, `app/core/webhook_rate_limit.py`,
  `app/services/{schedule_calc,trigger_config,trigger_dispatch,trigger_scheduler,trigger_service,event_registry,event_dispatch,webhook_security}.py`,
  `app/workers/scheduler_jobs.py`, `app/scheduler.py`,
  tests `tests/{trigger_helpers,test_schedule_calc,test_trigger_scheduler,test_webhook_triggers,test_triggers_api,test_event_triggers}.py`
- Frontend: `src/types/trigger.ts`, `src/features/automation/*` (api, ConfigFields, schedule-form (+test),
  SecretRevealDialog, TriggerFormDialog, TriggerBadges), `src/pages/AutomationPage.tsx` (+test),
  `src/pages/AutomationDetailPage.tsx`, `e2e/automation.spec.ts`
- Docs: `docs/triggers-and-automation.md`

**Files modified:** `backend/app/{worker.py,api/v1/router.py,core/config.py,db/seed.py,engine/{compiler,executor,validation}.py,models/__init__.py,services/agent_execution.py,workers/workflow_jobs.py,api/v1/workflows.py}`,
`backend/{requirements.txt,requirements-lock.txt,.env.example}`, `backend/tests/conftest.py`,
`frontend/src/{App.tsx,types/workflow.ts,features/workflows/{ConfigPanel.tsx,nodes/index.tsx},pages/WorkflowListPage.tsx}`,
docs (`README.md`, `API_OVERVIEW.md`, `background-workers.md`, `security.md`, `workflow-definition-schema.md`).

**Migration:** `a3c4d5e6f7a8` (head). `alembic upgrade head` run on the dev DB (which was
at `e8a1b2c3d4e5`, so it also applied the M9 migration `f9b1c2d3e4f5`); downgrade -1 /
upgrade head round-trip verified; `python -m app.db.seed` re-run for the new permissions.

**Tests executed (real, 2026-12-08):**

- Backend full suite: `python -m pytest -q` -> **164 passed, 0 failed** (106 pre-existing M1–M9 all still
  passing + 58 new: schedule calc 13, scheduler 11, webhooks 17, trigger API/RBAC/isolation/publish 8,
  events 9). Covers one-time/recurring/cron, timezone, DST (spring-forward gap, fall-back overlap,
  hourly), multi-instance concurrent ticks, restart/misfire/crash-recovery, duplicate prevention,
  webhook auth/signatures/invalid payloads/rotation (grace + hard cutover)/rate limit/replay/idempotency/
  size limits/method restrictions, secret non-exposure, event matching/filters/idempotency/loops/depth,
  tenant isolation, RBAC, RLS lookup under the restricted app role.
- Frontend: `npx vitest run` -> **22 passed** (6 files); `npx tsc -b` -> clean;
  `npm run build` -> **succeeds** (it was failing before this milestone on two pre-existing TS errors, now fixed);
  `npm run lint` -> 0 errors (warnings only); `npx playwright test` -> **2 passed** (existing
  workflow-builder journey + new Automation journey against the live backend).
- Live smoke (real Redis + Postgres + ARQ worker + running dev API, app role/RLS): scheduled trigger fired
  by the cron tick and executed to `completed`; published workflow with webhook+schedule nodes synced
  triggers, signed webhook -> 202 -> execution `completed`; replay -> 409, bad schema -> 422, unauthenticated -> 401.

**Fixed along the way (pre-existing, outside M10 scope):**

- `arq app.worker.WorkerSettings` registered no functions (ARQ reads the class's own `__dict__`, ignoring the
  inherited settings), so the CLI worker could not start. `app/worker.py` now declares settings explicitly.
- Frontend `npm run build` TS errors in `rf-adapter.test.ts` and `AgentFormPage.tsx` (the M9 "known caveat").

**Known limitations / follow-ups:**

- Approval (M11) and KB (M13) events are registered/dispatchable but not emitted yet.
- Webhook secret is returned once in the create/rotate response (deliberate reading of "never expose
  secrets"); builder-node webhooks need **Rotate secret** to reveal the first secret.
- No retention job for `webhook_deliveries` / `trigger_runs`; rate-limited/unknown-id requests aren't persisted.
- Webhook ingress + scheduler assume the migration/owner DB role bypasses RLS (superuser in the Podman setup).
- Event triggers have no builder node (API/Automation only); webhook bodies must be JSON.
- Pre-existing M8 bug, **not fixed**: deleting a workflow that already has executions returns 500
  (`WorkflowVersion.executions` ORM cascade nulls `workflow_version_id`). Recommend `passive_deletes=True`.
- Existing deployments must re-run `python -m app.db.seed` to grant the new `trigger:*` permissions.
- `ARQ cron` granularity means schedules fire within ~`SCHEDULER_POLL_INTERVAL_SECONDS` of the due time.

## Milestone 11 — Human approval system (HITL)
**Status:** Completed (local implementation, tests and docs; **production deployment pending** — nothing deployed)

Design, pause/resume mechanics, API, RBAC, notifications and Podman instructions: `docs/human-approval.md`.

**Delivered:**

- `human_approval` node is executable: pauses via LangGraph `interrupt()` at a **persistent PostgreSQL checkpoint**
  (`PostgresCheckpointSaver`, tenant-scoped RLS tables; attached only to workflows containing an approval node),
  resumes the **same execution** through the existing worker/queue (`waiting_approval` status, resume job
  `wfresume:{approval_id}`), routes along `approved` / `rejected` (expired follows rejected or fails the run).
- Approval lifecycle (pending/approved/rejected/cancelled/expired) with assignment to users and/or roles,
  open assignment, optional self-approval ban, multi-approver quorum (any rejection vetoes), durable expiry
  (ARQ cron), cancellation, comments, append-only history, audit log, masked + size-limited approver context.
- Atomic decisions (`SELECT … FOR UPDATE` + one-vote-per-user unique index); duplicate/late decisions -> 409;
  no duplicate request or duplicate resume; no side-effect replay (earlier nodes not re-run, approval node row reused);
  no transaction/worker held while waiting; survives worker restarts.
- Notifications: transactional outbox -> cron fan-out -> in-app notifications, pluggable channel registry
  (no fake email). `approval.completed` event (M10 registry) now really emitted.
- APIs `/approvals`, `/notifications`; RBAC `approval:read|decide|manage`; execution-cancel handles `waiting_approval`.
- Frontend: approval inbox (5 tabs, filters, pagination, notification bell), approval detail (context, history,
  comments, confirmed approve/reject/cancel), builder config form, run-dialog "waiting" banner, execution status types.

**Files created:** backend — `alembic/versions/b4d5e6f7a8b9_human_approval.py`, `app/models/approval.py`,
`app/engine/{checkpointer,approval_config}.py`, `app/engine/node_executors/human_approval.py`,
`app/services/{approval_service,notifications}.py`, `app/schemas/approval.py`, `app/api/v1/approvals.py`,
`app/workers/approval_jobs.py`, `tests/{approval_helpers,test_approvals,test_approval_notifications}.py`;
frontend — `src/types/approval.ts`, `src/features/approvals/{api,helpers,NotificationBell}.*`
(+`helpers.test.ts`), `src/pages/{ApprovalInboxPage,ApprovalDetailPage}.tsx`, `src/pages/ApprovalPages.test.tsx`,
`e2e/approvals.spec.ts`; docs — `docs/human-approval.md`.

**Files modified:** backend — `app/engine/{compiler,executor,validation,state}.py`, `app/engine/node_executors/__init__.py`,
`app/models/{workflow,__init__}.py`, `app/core/config.py`, `app/db/seed.py`, `app/api/v1/{router,executions}.py`,
`app/workers/workflow_jobs.py`, `app/services/trigger_scheduler.py`, `.env.example`, `tests/conftest.py`;
frontend — `App.tsx`, `types/{workflow,execution}.ts`, `features/workflows/{ConfigPanel,RunWorkflowDialog,api}.*`,
`features/workflows/nodes/{index,BaseNode}.tsx`, `pages/WorkflowListPage.tsx`; docs — README, API_OVERVIEW,
background-workers, security, workflow-definition-schema.

**Migration:** `b4d5e6f7a8b9` (head) — applied to the dev DB; `python -m app.db.seed` re-run for `approval:*` permissions.

**Tests executed (real, 2026-12-08):**

- Backend full suite `python -m pytest -q` -> **194 passed, 0 failed** (164 M1–M10 tests still passing + 30 new:
  22 in `test_approvals.py`, 8 in `test_approval_notifications.py`). Covers: pause persists request + checkpoint;
  approve/reject resume along the right path; no earlier-node re-run / no duplicate request; duplicate job no-op;
  duplicate + late decisions; **concurrent decisions (exactly one wins)**; **worker restart while pending** (+ crash
  between decision and enqueue); assignment RBAC (user/role/open), viewer denied, **cross-tenant 404** on every
  action; self-approval ban; multi-approver quorum + veto; invalid input; comments/history/audit log; cancellation
  (requester, manager rules, execution cancel); **expiry** (reject path, fail mode, post-due decision refused);
  publish-time config validation; **RLS on all new tables**; **full flow under the restricted `agentsphere_app` role**;
  notifications (role/open/requester fan-out, idempotency, read state, tenant isolation, expiring-soon, failing channel
  retry/give-up); `approval.completed` triggers a workflow.
- Frontend: `npx vitest run` -> **33 passed** (8 files); `npx tsc -b` clean; `npm run build` succeeds; `npm run lint`
  0 errors (warnings only); `npx playwright test` -> **3 passed** (workflow builder, automation, and new approval
  journey: pause -> inbox -> confirm approve in UI -> workflow completes; run with the ARQ worker up).
- Live smoke (real API + Redis + Postgres + ARQ worker, restricted app role): execution paused at the approval,
  worker **hard-killed (`kill -9`) and restarted** while pending, request still in the inbox with masked context,
  approve -> 200, duplicate approve -> 409, resume job `wfresume:…` ran, execution `completed` via the approved
  path, notification outbox processed by the cron job.

**Bugs found and fixed (pre-existing, Milestone 8 — they blocked real operation):**

- `POST /workflows/{id}/execute` (and retry, cancel, early worker cancel) returned **500 under the real RLS app role**:
  `commit()` clears the transaction-local tenant context, so the following `refresh()` could not see the row. Tests used
  the RLS-bypassing admin role so this was invisible. Fixed by restoring the tenant context after commit; guarded by a
  regression test that runs execute/worker/decision/cancel as `agentsphere_app`.

**Known limitations:**

- In-app notifications only; no email/external channel (none exists in the codebase; none faked).
- Approvers can't be re-assigned after creation; the approver sees only author-listed, masked context.
- Parallel approval nodes in one graph are untested (single shared DB session, checkpoint writes are lock-serialized).
- Existing databases must re-run `python -m app.db.seed` for `approval:*` permissions.
- **Still open (pre-existing M8):** deleting a workflow that already has executions returns 500
  (`WorkflowVersion.executions` ORM cascade); recommend `passive_deletes=True`.
- Production deployment: **PENDING** (not performed).

## Milestone 12 — Tools and integrations
**Status:** In Progress — implementation, tests and docs are complete locally, but one acceptance criterion
("implemented integrations have genuine provider-backed execution") is only partly verified: GitHub, Slack, Google Drive,
Brave Search and the OAuth flows need real credentials to be checked live (SMTP and HTTP were exercised for real).
**Production deployment pending — nothing deployed.**
Design, security model, developer guide, OAuth setup and Podman instructions: `docs/tools-and-integrations.md`.

**Delivered**
- Central registry (`app/tools`): `ToolSpec` (id, name, description, category, version, input/output JSON schema,
  risk, required permissions, timeout, retry policy, availability, per-agent settings schema, approval policy);
  registration/discovery/validation/execution; adding a tool needs no change to the agent engine.
- Integrations: HTTP/REST (GET/POST/PUT/PATCH/DELETE, headers, query, JSON body, bearer/basic/API-key auth),
  GitHub (list repos, get repo, list/create issue, list/get pull request), Slack (post message, list/get channels,
  channel allow-list), email over SMTP (recipient/domain restrictions, header-injection checks), Google Drive
  (list, metadata, read Docs/Sheets/Slides/text, folder allow-list), web search (Brave).
- Connections: `integration_connections` (forced RLS), Fernet `MultiFernet` encryption with keys from env,
  binding to tenant+connection, rotation, revocation (ciphertext destroyed), health checks, tenant vs user-scoped,
  OAuth2 (GitHub/Slack/Google) with signed, expiring, user-bound state and Google token refresh.
- Agent integration: LLM tool-calling loop inside `execute_agent`; transcript persisted per step; idempotent
  `tool_executions` ledger; every call re-authorised server-side (tool enabled on version, schema, invoking user
  permissions, read-only vs read/write, connection ownership, limits, rate limit, approval).
- Human approval (M11 reuse): configurable per tool (`never|always|policy`), bound to `hash(tool,args,connection)`,
  worker released while waiting, LLM not re-asked on resume, `arguments_changed` refusal, reject/expire never executes.
- Monitoring: `tool_executions` (id, tool+version, agent/workflow execution ids, tenant, timestamps, status,
  duration, sanitised input/output metadata, error, attempts, approval id) + M9 events `tool_call_*`.
- Security: SSRF protections (see doc), prompt-injection hygiene, no shell/Python/filesystem tools.
- Frontend: Tools & integrations page (catalog + details, connections with masked forms/health/rotate/disconnect,
  OAuth-not-configured state, execution history), OAuth callback page, agent form tool editor (enable, connection,
  read/write, allow-lists, approval policy, limits), agent detail tools, builder shows the agent's tools.
- Migration `c5e6f7a8b9c0`; seed adds `tool:read|execute|manage`, `integration:read|manage` (re-run `python -m app.db.seed`).

**Files (created)** backend: `core/crypto.py`; `models/integration.py`; `tools/{base,registry,net}.py`;
`tools/providers/{_common,http_tool,github,slack,email_tool,gdrive,web_search,__init__}.py`;
`services/{connections,oauth,tool_runtime,agent_tool_loop,agent_tools}.py`; `api/v1/{tools,integrations}.py`;
migration `c5e6f7a8b9c0_tools_and_integrations.py`; tests `tool_helpers`, `test_tool_registry`, `test_ssrf`,
`test_integrations_api`, `test_tool_providers`, `test_agent_tools`. Frontend: `types/tools.ts`,
`features/tools/{api,helpers,ConnectDialog,AgentToolsEditor}.ts(x)` (+2 test files), `pages/ToolsPage.tsx` (+test),
`pages/OAuthCallbackPage.tsx`, `e2e/tools.spec.ts`. Docs: `docs/tools-and-integrations.md`.
**Modified** `core/config.py`, `models/{agent,__init__}.py`, `schemas/agent.py`, `api/v1/{agents,router}.py`,
`services/{agent_execution,model_providers,approval_service}.py`, `engine/executor.py`,
`engine/node_executors/ai_agent.py`, `db/seed.py`, `.env.example`, README, API_OVERVIEW, security docs;
frontend `App.tsx`, `AgentFormPage`, `AgentDetailPage`, `WorkflowListPage`, `ConfigPanel`, `types/agent.ts`.

**Tests executed (actual results)**
- Backend `pytest`: **306 passed, 0 failed** (194 pre-existing + 112 new).
  New coverage: registry/discovery/schema validation, encryption/binding/key rotation, credential rotation &
  revocation, tenant isolation, RBAC, OAuth (start/callback/state tamper/expiry/refresh, mocked provider), SSRF
  (private/loopback/metadata/IPv6/mapped/obfuscated IPs, rebinding, redirects, header injection, size/timeouts),
  provider request shaping + error mapping, a REAL SMTP conversation against a local server, agent tool loop,
  multiple calls, unauthorised tool, invalid args, limits, prompt-injection data handling, history masking,
  approval pause/approve/reject/argument-binding/policy/two-gates, runtime timeout/crash/permission/connection checks.
- Frontend: vitest **50 passed**; `tsc -b` clean; `npm run build` OK; lint 0 errors (warnings only).
- Playwright: 4 passed (builder, automation, approvals, tools) against the real API + Vite (+ worker).
- **Live local verification (real stack, restricted RLS role):** real LLM (`qwen2.5:7b` via local Ollama) called
  `http.request` against a local HTTP server — stored credential injected server-side, history recorded, injected
  instructions in the result ignored; approval-gated POST: execution paused with nothing sent, approve → exactly one
  POST with the approved body, reject → nothing sent; live SSRF probes (metadata IP, loopback, `file://`) blocked.
  Temporary data was removed afterwards. `TOOL_HTTP_ALLOW_PRIVATE_NETWORKS` was enabled only on the throw-away
  verification API instance.

**Genuine vs needs credentials**
- Exercised for real here: SMTP delivery (local server), HTTP tool + approval + LLM tool calling (local server + local Ollama).
- **Implemented, mocked-transport tested only, NOT verified live:** GitHub, Slack, Google Drive, Brave Search, and the
  GitHub/Slack/Google OAuth flows (no credentials available). OpenAI's hosted tool-calling was also not run.

**Bugs found and fixed along the way**
- Pre-existing, visible only under the RLS app role: `POST /agents/{id}/publish` returned 500 (confirmed live);
  same commit-then-read pattern fixed in the other agent endpoints and `execute_agent`.
- Checkpoint background writes could overlap node use of the shared DB session ("another operation is in progress")
  once more node types used the checkpointer → `durability="sync"`.
- Argument validation messages echoed offending values (found by a test) → messages now built from the schema only.
- Header-name regex used `match` with `$` (accepted a trailing newline, found by a test) → `fullmatch` everywhere.
- IP-literal hosts are now checked directly instead of trusting the resolver.

**Known limitations / security limitations**
- See "Genuine vs needs credentials". Revocation is local only (provider token stays valid until revoked there).
- GitHub OAuth apps cannot grant read-only private-repo access (use a fine-grained PAT); Drive folder restriction is
  direct-parent only; SMTP is the only mail transport; tool calls within one model turn run sequentially.
- A paused agent's transcript remains (inert) if the workflow is cancelled while waiting.
- Prompt-injection defence is mitigation (untrusted wrapping + capability limits), not a guarantee.
- Per-tenant tool rate limit falls back to a per-process counter if Redis is unavailable.
- Agent `model_provider` is still `openai`-only in the schema; the tool loop honours server-level `LLM_PROVIDER=ollama`.
- Still open (pre-existing M8): deleting a workflow that already has executions returns 500.
- Existing databases must re-run `python -m app.db.seed`; production needs `INTEGRATION_ENCRYPTION_KEYS` set.
- Production deployment: **PENDING** (not performed).

## Milestone 13 — Knowledge base and RAG
**Status:** Completed locally (implementation, tests, live local verification, docs). **Production deployment pending — nothing deployed.**
Note: Milestone 12 remains *In Progress* (live GitHub/Slack/Drive/Brave/OAuth verification outstanding); M13 does not depend on it.
Architecture, ingestion, chunking, embeddings, pgvector, retrieval, citations, security, Podman: `docs/knowledge-base-rag.md`.

**Delivered**
- pgvector: local image `infra/postgres/Containerfile` (pgvector v0.8.1 on the same Alpine base; data volume preserved), migration `d6f7a8b9c0d1`
  (`vector(768)`, HNSW cosine index, forced RLS on 4 tables, FK from agent assignments).
- Knowledge bases (CRUD, enable/disable, retrieval settings, doc/chunk/storage stats, derived status); document upload
  (PDF, DOCX, TXT, MD, CSV) with extension+MIME+content validation, size/quota/duplicate checks; async ARQ processing, reprocess, delete,
  stranded-job sweeper; scanned PDFs fail with an explicit no-OCR error.
- Chunking strategies (recursive/fixed; sections, page-exact, stable ids); embedding provider abstraction (OpenAI-compatible: OpenAI / Ollama),
  batching, retries, dimension checks, embedding reuse; retrieval service with SQL-level tenant/KB isolation, threshold (no padding), filters, optional lexical rerank.
- Agents: KB assignment + retrieval config, `knowledge.search` tool with execution-time authorisation, deterministic auto-retrieval, grounding prompt, verified citations
  (`citations`, `unverifiedCitations`, `retrievedSources`, `grounded`), honest no-context behaviour, workflow node pass-through.
- Frontend: KB dashboard, detail (documents, status polling, errors, reprocess/delete with confirmation, chunk viewer, retrieval settings, test search, usage), agent KB selector, agent detail KBs + citations.
- Permissions `knowledge:read|write|delete` (re-run `python -m app.db.seed`).

**Tests executed (actual)**
- Backend `pytest`: **384 passed, 0 failed** (306 prior + 78 new: parsing/chunking 25, embeddings 11, knowledge base 26, agent/RAG 16).
- Frontend: vitest **67 passed**; `tsc -b` clean; `npm run build` OK; lint 0 errors (warnings only). Playwright **6 passed** (incl. 2 new knowledge specs against real API + worker + pgvector).
- Isolation evidence: SQL-text assertion (tenant, KB `= ANY`, threshold, ORDER BY/LIMIT inside the statement); identical content in two tenants; retrieval with authorisation deliberately bypassed still returns nothing; RLS under the `agentsphere_app` role (no context / other tenant ⇒ 0 rows, cross-tenant insert rejected); every API route 404s for another tenant; full ingest+retrieve under the app role.
- **Live local run (real worker, local Postgres+pgvector, Ollama `nomic-embed-text` 768-dim, real `qwen2.5:7b`)**: 6 mixed files processed in 2s (scanned PDF failed with OCR message; duplicate 409; `.exe` 415); correct top hit for 5/5 relevant queries (0.71–0.90), unrelated ≤ 0.44; grounded answers cited `refund_policy.pdf` p.1 and p.2 correctly; unanswerable question answered "the knowledge base does not contain…"; injected "ignore previous instructions" document was flagged and not followed; reprocess kept stable chunk ids; EXPLAIN uses `ix_kb_chunks_embedding_hnsw`; doc/KB deletion removed all chunks and blobs. Temporary data removed.

**Findings fixed during the milestone**: model skipped the search tool and wrongly claimed no answer ⇒ deterministic auto-retrieval; chunks crossed page boundaries (imprecise page citations) ⇒ page-bounded chunking; nomic needs task prefixes ⇒ configurable prefixes; post-commit refresh under RLS.

**Known limitations**: no OCR; blobs stored in Postgres (≲20 MB files); one embedding model/dimension per database (change = migration + re-embed); similarity thresholds are model-specific (default 0.3 suits OpenAI, ≈0.65 suited nomic) and need calibration; lexical rerank only; DOCX has no pages; citation validity is checked against retrieved sources but claim-to-passage support is not verified; prompt-injection resistance is mitigation (live evidence is a single model); API and worker must share embedding config; OpenAI embeddings were **not** run live (no key) — only mocked-HTTP tested; `docker.io` pgvector image not used, local image built from source.
- Production deployment: **PENDING** (not performed).

## Milestone 14 — SaaS workspace and usage management
**Status:** Completed locally (implementation, tests, live local verification, docs); **production deployment pending — nothing deployed**. All acceptance criteria verified locally except where stated under limitations; Milestone 12's live-provider gap remains open and is unrelated.
Architecture, metering rules, quota algorithm, API list, limitations: `docs/workspace-usage.md`. **No payment processing/billing provider exists and none is simulated.**

**Scope delivered**
- Workspace (= tenant) settings, deactivate/reactivate/soft-delete with name confirmation, tenant-status enforcement (423), ownership transfer, invitation list/revoke/extend/decline,
  member activity, audit-log API; member/role/suspend/remove reused from M4.1 (no second permission system; new permissions added to the existing catalog).
- Plans (Free/Starter/Professional/Enterprise) as central data, workspace subscriptions with history + reserved provider columns, safe upgrade/downgrade (downgrade refused while over limits),
  platform-admin plan/override management.
- Idempotent usage ledger + day/month rollups; provider-reported vs estimated vs measured; cost only with configured pricing.
- Centralised quota service: advisory-locked static checks, monthly consume/reserve/commit/release, concurrency leases, stale-reservation expiry (cron), structured 402/423 errors, warning thresholds.
- Frontend: Workspace page (details, switcher, members, invitations, activity, danger zone), Usage dashboard, Plans page, global quota banner.

**Database/migration** `e7a8b9c0d1e2`: `plans`, `workspace_subscriptions`, `usage_events`, `usage_rollups`, `quota_reservations`, `usage_warnings`; forced RLS on the five tenant tables; `plans` read-only and `audit_logs`
UPDATE/DELETE revoked for the app role; `invitation_status` += `declined`; seeds plans; grandfathers every existing workspace on Enterprise. Verified from a clean database (upgrade → downgrade → upgrade).

**Enforcement integration points**: agents, workflows, knowledge bases, document upload (count+storage), integrations (count + plan provider list, re-checked at tool run), member invitations/reactivation, workflow execution
creation (reserve) → worker start (commit + concurrency slot), agent executions, LLM tokens (reserve/reconcile + per-turn guard), tool calls, KB processing + embedding tokens (+ retrieval query embeddings), triggers.

**Tests executed (actual)**
- Backend `pytest` (full suite): **442 passed, 0 failed** (384 prior + 58 new).
  New: `test_billing_core` 22 (plan resolution, idempotency, rollups, aggregation, static/monthly quota, **concurrent races**, reserve/commit/release, expiry, leases, thresholds, inactive workspace, plan changes),
  `test_workspace_api` 13 (**real JWT auth**: switching, settings RBAC, lifecycle, ownership transfer, member limits, invitations, audit immutability under the app role, self-service plan change, platform-admin RBAC),
  `test_usage_quota_integration` 23 (API/agent/tool/KB/worker quotas, concurrency deferral, usage APIs + RBAC, tenant isolation, RLS forgery, trigger quota).
- Frontend: vitest **95 passed** (67 prior + 28 new); `tsc -b` clean; `npm run build` OK; lint 0 errors.
- Playwright: **9 passed** (6 prior + 3 new workspace/usage/plans specs) against the real API.
- Migration check: fresh DB `alembic upgrade head` → `downgrade -1` → `upgrade head` OK; plans seeded; 5 RLS policies present.
- **Live local verification** (real JWT, RLS app role, real worker, real Ollama LLM/embeddings; data removed afterwards): new workspace on Free; 4th agent and 2nd KB rejected with structured 402; token usage recorded as
  `provider` (Ollama-reported) and embedding usage as `provider`; with a 2-execution allowance the 3rd was rejected, executions completed, usage/reservations reconciled; 8 parallel agent creations with 3 slots left → exactly 3 succeeded;
  with concurrency 1 the second job was **deferred by the worker ("retrying job in 10.00s") and then completed — not failed**.

**Bugs found and fixed during the milestone**: missing import in the workflows API (caught by the regression suite); an infinite refetch loop in the Workspace error state (caught by a frontend test; switcher no longer reuses the failing query);
pre-existing: none new.

**Known limitations**: see `docs/workspace-usage.md` §11 (scheduled runs blocked by quota count as failed trigger runs; multi-turn agent runs can overshoot the token limit by their final turns; estimates are chars÷4; no admin UI for platform
plan management; soft-delete only; in-app warnings only, no email; real billing/payments intentionally absent). Not verified: behaviour with a real payment provider (none), multi-process/multi-host worker contention beyond the Postgres advisory-lock tests.
Production deployment: **PENDING** (not performed).

## Milestone 15 — Complete frontend experience
**Status:** Completed locally (implementation, tests, docs). **Production deployment pending — nothing deployed.** Details: `docs/frontend.md`.

**Delivered**
- App shell: grouped, permission-aware sidebar (spec sections), breadcrumbs, workspace switcher, notifications, account menu, mobile drawer, skip link, global quota banner, toasts.
- Auth: login/register/onboarding, route protection with return-to, single-flight refresh-token rotation, logout (server-side revoke), expired-session redirect; dev session kept for local work only.
- Dashboard from live data (agents, workflows, executions overview, approvals, triggers, knowledge, usage/remaining quota, audit activity), 24h/7d/30d filter, deep-linking tiles, per-tile errors, skeletons, empty states.
- Agents: search/status filter, create, **edit → new draft version**, duplicate, archive/restore, confirmed delete, versions/publish/test (existing). Workflows: search/filter, rename, duplicate, archive/restore, confirmed delete; builder embedded in the shell (React Flow unchanged).
- Executions: error details, duration, tokens/cost only when reported, masked + permission-gated input/output inspector, per-node data, related tool calls/agents/approvals links. Admin pages split into Team, Audit Logs, Settings; Integrations vs Tool Registry.
- Backend additions: `GET /workspace` returns `permissions`+`user`; `POST /workflows/{id}/archive|unarchive`; **fixed the long-standing M8 bug** (deleting a workflow with executions returned 500).

**Tests executed (actual)**
- Backend `pytest` (full): **447 passed, 0 failed** (442 prior + 5 new: lifecycle/archive/delete-with-executions/permissions).
- Frontend vitest: **153 passed** (95 prior + 58 new: nav/breadcrumbs, route protection + session refresh, auth pages, toast/query policy, app shell incl. mobile drawer & permission filtering, dashboard, workflow/agent management, agent edit, execution detail). `tsc -b` clean; `npm run build` OK; lint 0 errors.
- Playwright: **16 passed** against the real API + worker (9 prior + 7 new: app shell navigation/breadcrumbs/tile links/404/account menu, mobile viewport drawer + no horizontal overflow, real sign-up→onboarding→sign-out→sign-in with route protection, agent journey, workflow journey; builder/approvals/knowledge/workspace specs updated for the shell).
- Bugs found by tests and fixed: first-match `aside` selector broke the builder e2e after the shell was added (spec updated; builder behaviour unchanged).

**Known limitations**: UI permission hiding is presentational (backend enforces); "Workflow Builder" nav opens the create dialog; duplicate/archive act on drafts and don't copy triggers/history; run-payload masking is key-name based; `Dialog` primitive has no focus trap/Escape handling; no dark mode, i18n, or persisted toasts; only executions/notifications update live, other lists refresh on mutation/reload; responsive behaviour verified at one mobile viewport (390px) and desktop only, no visual regression suite or screen-reader audit.
- Production deployment: **PENDING** (not performed).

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

## Demo workflows (post-milestone validation)

**Status:** Completed locally (created, published, and executed)

**Summary:** Three demo workflows were created using existing node types,
workflow APIs, and worker runtime (no webhook trigger):

- `Demo Workflow - HR Offer Approval`
- `Demo Workflow - Customer Support Triage`
- `Demo Workflow - Integration Failure Path`

The setup is idempotent and documented in `backend/scripts/create_demo_workflows.py`.
It reuses a real integration connection (`Demo HTTP Integration`),
updates workflow drafts by name, publishes them, and runs scenario
validation checks end-to-end.

**Runtime validations executed (actual):**

- human approval pause/resume approve path (`waiting_approval` -> `completed`)
- human approval pause/resume reject path (`waiting_approval` -> `completed`)
- support triage success path with real API + transform + AI (`completed`)
- failure path from real HTTP 503 (`failed`)

**Execution evidence from latest successful run:**

- HR approve: `7ba2b093-8552-4b45-80e9-37017d28ff31`
- HR reject: `913a4ea7-5add-4e45-9355-4898d01ba251`
- Support success: `c27aab8e-ad08-4dee-a93e-0f8fcdc96465`
- Failure expected: `9958e09b-b06a-403b-8b7d-f3fcc6fa81f7`

**Docs:** See `docs/DEMO_WORKFLOWS.md` for workflow definitions,
node chains, and run command.

**Deployment:** Not performed. Production deployment remains pending.

## Session continuity notes

- Resume point (updated): Milestone 12 is implemented in code/tests/docs but NOT closed: live checks for GitHub/Slack/Drive/Brave/OAuth are outstanding (need credentials). Milestones 13, 14 and 15 are complete locally. Milestone 16 has NOT been started. Production deployment remains PENDING explicit approval.
- Earlier note: Milestone 8 is complete in code/tests/docs. Milestone 7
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

