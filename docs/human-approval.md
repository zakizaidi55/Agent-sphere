# Human Approval & HITL (Milestone 11)

A `human_approval` node pauses a running workflow at a **persisted LangGraph
checkpoint**, creates an approval request, and resumes the same execution — on the
same engine, queue and database — once the required humans decide.

```mermaid
sequenceDiagram
  participant W as ARQ worker
  participant G as LangGraph (+PostgresCheckpointSaver)
  participant DB as PostgreSQL
  participant U as Approver (UI/API)
  W->>G: ainvoke(input, thread_id=execution_id)
  G->>DB: checkpoints, approval_requests row (idempotent)
  G-->>W: interrupt()  -> graph returns paused
  W->>DB: COMMIT: checkpoint + request + status=waiting_approval
  Note over W: worker is released; no transaction open
  U->>DB: decide (SELECT ... FOR UPDATE)
  DB-->>DB: COMMIT decision + status=queued + metadata.resume
  U->>W: enqueue job wfresume:{approval_id}
  W->>G: load checkpoint; ainvoke(Command(resume=decision))
  G-->>W: continue on the approved / rejected edge
```

## What runs where

| Piece | File |
|---|---|
| Node executor (`interrupt()`) | `app/engine/node_executors/human_approval.py` |
| Router (`approved` / everything else -> `rejected`) | `app/engine/compiler.py` |
| Persistent checkpointer | `app/engine/checkpointer.py` (tables `workflow_checkpoints`, `_blobs`, `_writes`) |
| Pause / resume in the engine | `app/engine/executor.py` (`run_execution_attempt`) |
| Lifecycle, atomic decisions, expiry | `app/services/approval_service.py` |
| Notifications | `app/services/notifications.py` |
| Cron jobs (expiry + outbox) | `app/workers/approval_jobs.py` |
| API | `app/api/v1/approvals.py` |
| Config validation | `app/engine/approval_config.py` |

## LangGraph pause / resume

* **Checkpointer.** `PostgresCheckpointSaver` subclasses LangGraph's `InMemorySaver` (so all
  checkpoint semantics are LangGraph's own) and writes through to tenant-scoped, RLS-protected tables,
  inside the engine's own transaction. It is attached **only to workflows that contain a
  `human_approval` node**; every other workflow runs exactly as before. `thread_id` = execution id.
* **Pause.** The node looks up its request (unique `(execution, node, attempt)`), creates it only if
  missing, then calls `interrupt()`. The graph returns paused; the engine marks the node `waiting`,
  the execution `waiting_approval`, and commits checkpoint + request + status **together**. Nothing is
  held while a human thinks: no transaction, no worker slot, no timer.
* **Resume.** A decision flips the execution `waiting_approval -> queued` and stores
  `metadata.resume = {approval_id, value}` *in the same transaction as the decision*, then enqueues a job
  with the **per-approval id `wfresume:{approval_id}`** (reusing the original `wfexec:` id would be silently
  dropped by ARQ, which keeps the first job's result). The worker loads the checkpoint from PostgreSQL and
  runs `Command(resume=value)`; LangGraph re-enters the approval node, `interrupt()` returns the decision,
  and the node's output (`{decision: approved|rejected|expired, comment, decided_by, ...}`) drives routing.
* **No repeated side effects.** Earlier nodes are *not* re-run (state comes from the checkpoint). The only
  code in the approval node before `interrupt()` is the idempotent request lookup/creation; its node row is
  reused rather than recreated. Tests assert the trigger node starts exactly once and exactly one request exists.
* **Durability.** `waiting_approval` is ignored by worker startup recovery, so pending approvals survive
  worker restarts (verified live with a hard `kill -9` + restart). A decision whose enqueue was lost leaves the
  execution `queued` with `resume` set; startup recovery and the scheduler's stranded sweep re-enqueue it.
* **Duplicates.** One decision per user (unique partial index); the approval row is locked
  (`FOR UPDATE`) so concurrent deciders serialize and losers get 409; a duplicate/late job against a paused or
  finished execution is a no-op; resume job ids are deterministic.
* **Fresh attempts.** A normal retry re-runs from scratch: checkpoints are dropped and pending requests from
  earlier attempts are cancelled (requests are scoped by `attempt`).
* **Cancellation.** Cancelling a waiting execution cancels its pending requests and drops its checkpoints.

## Lifecycle and statuses

`pending -> approved | rejected | cancelled | expired`. Each request stores tenant, workflow, execution,
node id, title, description, masked context, requester, assignees (users and/or roles), required approvals,
self-approval policy, `due_at`, decision time/comment/decider. All persisted in PostgreSQL with an
append-only `approval_events` history (created, each approve/reject vote, comments, cancelled, expired,
expiring_soon) and `audit_logs` rows (`approval.requested|approved|rejected|cancelled|expired|commented|vote`).

* **Rejected path** is taken for `rejected` **and** `expired` (`onExpire: "reject"`, default) or the execution
  fails (`onExpire: "fail"`). Cancelling a request cancels the waiting execution.
* **Multi-approver**: `requiredApprovals: N`; N distinct approvals approve it, **any** rejection vetoes it.
* **Expiry** is durable: an ARQ cron job (`approval_maintenance_job`, every `SCHEDULER_POLL_INTERVAL_SECONDS`,
  `FOR UPDATE SKIP LOCKED`, safe on every worker) expires overdue requests and sends one "expiring soon"
  warning. A decision submitted after `due_at` is refused even before the job runs.

### Node config (camelCase, shared with the frontend)

`title` and `instructions` (support `{{ input.x }}` templates), `approverRoles`, `assigneeUserIds`,
`requiredApprovals` (1-10), `allowSelfApproval` (default true), `timeoutHours`, `onExpire`
(`reject`|`fail`), `contextFields` (state paths shown to approvers). Validated at publish and by `/validate`.
With neither roles nor users, anyone holding `approval:decide` may decide.

## RBAC and visibility

New permissions (re-run `python -m app.db.seed` on existing databases):

| Permission | owner | admin | member | viewer |
|---|---|---|---|---|
| `approval:read` (inbox, requests visible to you, notifications) | ✓ | ✓ | ✓ | – |
| `approval:decide` | ✓ | ✓ | ✓ | – |
| `approval:manage` (see all, cancel any) | ✓ | ✓ | – | – |

Deciding requires `approval:decide` **and** assignment (named user, or membership role listed in
`approverRoles`, or open assignment) and, if configured, not being the requester. A request is *visible* to
assignees, the requester and `approval:manage` holders; anyone else — including other tenants — gets **404**.
Cancel requires the requester or `approval:manage`. Approvers only ever see the masked **context snapshot**
the workflow author listed (secret-looking keys become `***`, size-limited) — never the execution's raw input,
outputs or internal state.

## API (`/api/v1`)

| | |
|---|---|
| `GET /approvals?scope=inbox\|assigned\|group\|history\|all&status&workflow_id&created_from&created_to&limit&offset` | list (`approval:read`) |
| `GET /approvals/{id}` | detail incl. context, events, `canDecide`/`canCancel`/`blockedReason` |
| `POST /approvals/{id}/approve` `{comment?}` / `.../reject` | `approval:decide`; 409 if already decided/expired/duplicate vote |
| `POST /approvals/{id}/comments` `{comment}` | add a comment |
| `POST /approvals/{id}/cancel` `{comment?}` | requester or `approval:manage` |
| `GET /notifications`, `POST /notifications/{id}/read`, `POST /notifications/read-all` | own in-app notifications |

Requests are *created by workflow execution* (the node), not by a public endpoint. `POST /executions/{id}/cancel`
now also handles `waiting_approval`.

## Notifications

State changes write a `notification_outbox` row **in the same transaction**; the cron job fans each row out to
recipients (approvers for requested/expiring; requester + assignees, excluding the decider, for outcomes) as
in-app `notifications` (unique per outbox row + user, so reprocessing never duplicates), then offers each to the
registered channels. Failures are retried (`NOTIFICATION_MAX_ATTEMPTS`) and recorded on the outbox row.
Types: `approval_requested`, `approval_decided`, `approval_rejected`, `approval_expiring`, `approval_expired`,
`approval_cancelled`. **No email is sent**: there is no email integration in this codebase, and none is faked.
To add one, implement `NotificationChannel.deliver` and append it to `CHANNELS` in `app/services/notifications.py`.

## Trigger integration (Milestone 10)

`approval.completed` is now really emitted (approved / rejected / expired / cancelled) with payload
`{approval_id, decision, workflow_id, execution_id}`; event triggers can filter on `decision` / `workflow_id`,
and the recursion guard applies (the emitting workflow's own triggers are skipped).

## Frontend

`/approvals` (tabs: Pending for me, Assigned to me, My groups, History, All visible; filters by status,
workflow, created date; pagination; notification bell with unread count) and `/approvals/:id` (request,
instructions, masked context, workflow/execution links, approvers, due date, history + comments, approve /
reject / cancel each behind a confirmation dialog). The builder's Human Approval panel exposes all config
fields; the run dialog shows a "waiting for approval" banner.

## Configuration

| Variable | Default | |
|---|---|---|
| `APPROVAL_EXPIRING_SOON_SECONDS` | 3600 | warn this long before `due_at` |
| `APPROVAL_MAX_CONTEXT_BYTES` | 50000 | larger context is replaced by a marker |
| `APPROVAL_MAX_COMMENT_CHARS` | 5000 | |
| `NOTIFICATION_BATCH_SIZE` | 100 | outbox rows / expiries per cron run |
| `NOTIFICATION_MAX_ATTEMPTS` | 5 | |

Plus the existing `SCHEDULER_POLL_INTERVAL_SECONDS` (cron cadence) and Milestone 8 worker settings.

## Local development (Podman)

```bash
podman-compose -f podman-compose.yml up -d          # Postgres + Redis
cd backend && source .venv/bin/activate
alembic upgrade head && python -m app.db.seed       # migration b4d5e6f7a8b9 + approval:* permissions
uvicorn app.main:app --reload --port 8000
arq app.worker.WorkerSettings                       # jobs + scheduler tick + approval expiry/notifications
cd ../frontend && npm run dev                       # http://localhost:5173/approvals
```

Try it: add a Human Approval node (connect **Approved** and **Rejected**), publish, run the workflow, and open
**Approvals**. Stop and restart the worker while the request is pending — it stays pending and resumes on approval.

## Known limitations

* No email (or other external) notification channel; in-app only.
* The first-version checkpointer keeps one thread's checkpoints in memory per attempt while it runs (bounded by
  one execution) and writes through; checkpoints are deleted when an execution finishes.
* A request cannot be re-assigned after creation; changing approvers means publishing a new version.
* Approvers see only the author-listed context; there is no way to request more data from the UI.
* Parallel graph branches share the engine's single DB session (pre-existing M8 design); checkpoint writes are
  serialized with a lock, but parallel approval nodes are untested.
* Fixed here (pre-existing, Milestone 8): `commit()` clears the transaction-local tenant context, so
  `POST /workflows/{id}/execute`, retry and cancel returned 500 under the real RLS app role (tests use the admin
  role, which bypasses RLS). A regression test now runs the full flow under `agentsphere_app`.
* Not fixed (pre-existing, Milestone 8): deleting a workflow that already has executions returns 500.

---

# Implementation record (audit and plan)

## Audit findings (pre-implementation)

| Area | State before M11 | Gap / decision |
|---|---|---|
| `human_approval` node | Editor-only (M5): config `approverRoles/instructions/timeoutHours`, outgoing `approved`/`rejected` handles enforced by validation. No executor; `require_executable` rejects it at publish | Add executor + make executable; extend config |
| LangGraph | `graph.compile()` with **no checkpointer**; one `ainvoke` per worker attempt; retries rerun from scratch; branch router only knows `true`/`false` | Add a persistent checkpointer (only for workflows containing an approval node, so other workflows are unchanged); approval router (`approved`/`rejected`) |
| Checkpoint infra | None exists (only `langgraph-checkpoint` base package installed; no Postgres saver dependency) | Tenant-scoped, RLS-protected Postgres tables + `PostgresCheckpointSaver` (subclass of LangGraph's `InMemorySaver` that write-through persists and reloads per thread), written in the engine's own transaction |
| Worker | ARQ job → `run_execution_attempt`; startup recovery requeues queued/running/retrying; deterministic job ids | Add `waiting_approval` execution status (not touched by recovery); resume = status back to `queued` + a **distinct** job id per approval (ARQ keeps the first job's result, so reusing `wfexec:{id}` would be silently dropped) |
| Node rows | `uq_node_execution_node`; attempts delete node rows | Resume must **not** delete rows or re-create them; add `waiting` node status |
| Monitoring | Execution events + SSE | Emit approval lifecycle events on the execution timeline |
| RBAC | `require_permission`, seeded roles | New `approval:read|decide|manage`; eligibility = permission **and** assignment (user / role) |
| Triggers (M10) | `approval.completed` event registered, no emitter | Emit on decided/expired/cancelled; loop-guard chain already supported |
| Notifications | None | Transactional outbox + ARQ cron processor + channel registry; in-app only (no fake email) |
| Expiry | None | ARQ cron job (durable, `FOR UPDATE SKIP LOCKED`), not in-memory timers |

## Plan
1. Tables: `approval_requests`, `approval_events` (decision/comment/audit history, unique per user decision), `notification_outbox`, `notifications`, `workflow_checkpoints`/`_blobs`/`_writes` (all RLS); enum values `waiting_approval`, `waiting`.
2. Checkpointer + engine changes (interrupt, resume, cancel while waiting).
3. Approval service: atomic decisions via `SELECT … FOR UPDATE`, eligibility, multi-approver, expiry, cancellation.
4. API, notifications, cron jobs, event emission, audit.
5. Frontend inbox + detail + node config.
6. Tests, docs, tracker.
