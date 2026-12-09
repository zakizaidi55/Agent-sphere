# Triggers & Automation (Milestone 10)

Workflows can start without a human pressing "Run": on a **schedule**, from a
signed **webhook**, or in reaction to an internal **event**. All three share one
firing path that reuses the existing Milestone 8 execution + ARQ queue; there is
no second execution engine or scheduler.

```mermaid
graph LR
  CRON[ARQ cron tick / python -m app.scheduler] --> FIRE
  HOOK[POST /api/v1/hooks/public_id] --> FIRE
  EVT[event emitters: worker, agents] --> DISPATCH[event dispatcher] --> FIRE
  FIRE[fire_trigger: idempotent trigger_runs row + limits] --> CQE[create_queued_execution<br/>publish check, validation, input limit]
  CQE --> DB[(PostgreSQL)]
  CQE --> Q[(Redis / ARQ)] --> W[worker -> LangGraph]
  W -->|completed / failed| DISPATCH
```

## Data model

| Table | Purpose |
|---|---|
| `workflow_triggers` | One row per schedule / webhook / event trigger: config (JSONB), `state` (`active`/`paused`/`disabled`/`completed`), `next_run_at`, last-run summary, webhook `public_id` + encrypted secret(s). RLS by tenant. |
| `trigger_runs` | Durable ledger of every firing. `UNIQUE(trigger_id, idempotency_key)` is what makes scheduled/event firing exactly-once across instances. Also records skipped/failed firings. |
| `webhook_deliveries` | Debug log of inbound webhook requests (method, outcome, HTTP status, allow-listed headers, body size, payload preview for authenticated requests, execution id). |

Execution rows started by a trigger carry `metadata_json.trigger = {trigger_id, type, run_id, ...}`;
the trigger's `input` becomes the execution input that the workflow's single
`manual_trigger` node receives.

Input shapes: schedule `{schedule: {triggerId, scheduledFor, firedAt}, ...inputData}`;
webhook `{payload, webhook: {deliveryId, triggerId, method, receivedAt, query}}`;
event `{event: {id, type, occurredAt, payload}}`.

## Workflow builder integration

`schedule_trigger` and `webhook_trigger` nodes are **trigger declarations, not
execution nodes**: they carry configuration, have no edges (validation rejects
`trigger_node_connected`), and are compiled out of the LangGraph graph. The one
`manual_trigger` stays the graph entry. On **publish**, `sync_workflow_triggers`
reconciles the published definition with `workflow_triggers`:

* new node -> new trigger (webhook gets its public id + secret);
* existing node -> config updated, id/secret/history preserved, operator state
  (paused/disabled) preserved unless the node's own `enabled` flag changed;
* removed node -> trigger disabled (`disabledReason = node_removed`), never silently kept active.

Node config is validated at publish (and by `/validate`) with the same rules as the API.
Node-owned triggers can be enabled/disabled/paused/resumed from Automation, but their
configuration is edited in the builder (API edit/delete return 409). Triggers can also be
created directly in Automation (`source: "api"`). Event triggers are API-created only.

### Schedule node config (camelCase, shared with the frontend)

| Key | Notes |
|---|---|
| `scheduleType` | `once` \| `interval` \| `cron` (legacy `{cronExpression}` still accepted -> cron) |
| `runAt` | once: ISO local time in `timezone` (or aware ISO) |
| `intervalSeconds` | interval: integer >= `SCHEDULER_MIN_INTERVAL_SECONDS` |
| `cronExpression` | cron: exactly 5 fields; expressions firing more often than the minimum interval are rejected |
| `timezone` | IANA zone, default `UTC` |
| `startDate` / `endDate` | optional; date-only means start/end of day in `timezone`; `endDate` inclusive |
| `enabled` | initial state |
| `inputData` | static JSON merged into the execution input |

### Webhook node config

`allowedMethods` (subset of GET/POST/PUT/PATCH/DELETE, default POST), `authMode`
(`signature` default | `secret`), `payloadSchema` (JSON Schema 2020-12), `rateLimitPerMinute`, `enabled`.

## Scheduling

* **Durable**: state lives in `workflow_triggers.next_run_at`; nothing in memory.
* **Hosts**: an ARQ cron job (`scheduler_tick_job`, every `SCHEDULER_POLL_INTERVAL_SECONDS`)
  inside the existing worker, and optionally `python -m app.scheduler` for a dedicated process.
  Both call `run_scheduler_tick`; any number of instances is safe.
* **Multi-instance safety**: a due trigger is claimed with `SELECT ... FOR UPDATE SKIP LOCKED`;
  in the *same transaction* the `trigger_runs` row (unique per trigger + slot), the execution
  row and the advanced `next_run_at` are written. Enqueue happens after commit.
* **Crash recovery**: if the process dies (or Redis is down) between commit and enqueue, the
  execution stays `queued`; every tick re-enqueues trigger executions older than
  `SCHEDULER_STRANDED_EXECUTION_SECONDS` (ARQ job ids are deterministic, so this is idempotent).
  Worker startup recovery from Milestone 8 still applies.
* **Misfire policy**: after downtime a recurring schedule fires **once** (missed slots are
  coalesced) if the due slot is within `SCHEDULER_MISFIRE_GRACE_SECONDS`; otherwise the slot is
  recorded `skipped_misfire` and the schedule moves to the next future slot. Pause/resume and
  disable/enable never replay missed slots.
* **One-time** schedules move to `completed` after firing; recurring ones past `endDate` also complete.
* **Failures**: an unpublished/invalid workflow records a `failed` run (visible in history);
  after `SCHEDULER_AUTO_PAUSE_AFTER_FAILURES` consecutive failures the schedule auto-pauses
  (`disabledReason = auto_paused_failures`).
* **Execution limits cannot be bypassed**: firing uses `create_queued_execution` (published
  version only, definition re-validated, input size limit) plus
  `TRIGGER_MAX_ACTIVE_EXECUTIONS_PER_WORKFLOW`; retries/timeouts are the normal worker behaviour.

### Timezones and DST (verified by tests)

Cron/one-time wall-clock times are evaluated in the schedule's timezone.
Spring-forward gap (e.g. `30 2 * * *` on 2026-03-08 in New York): fires at the first valid
instant (03:00 EDT), the day is not skipped. Fall-back overlap: fixed-hour cron fires once
(first occurrence); wildcard-hour cron (`0 * * * *`) fires every real hour (Vixie semantics).
Interval schedules are absolute durations anchored on a UTC instant and unaffected by DST.

## Webhooks

`ANY /api/v1/hooks/{public_id}` (methods per config). `public_id` is an opaque 192-bit id; it
identifies the trigger but is **not** a credential. The tenant and workflow come only from the
trigger row (resolved through the narrow `resolve_webhook_trigger()` SECURITY DEFINER function,
after which all queries run under normal RLS) — callers cannot name a workflow or tenant.

Check order: IP rate limit -> resolve -> active -> per-trigger rate limit -> method (405) -> body
size (413) -> authentication (401, uniform body) -> replay/idempotency -> JSON parse (400) ->
schema validation (422 with paths) -> input-size limit (413) -> fire. Responses: `202`
`{deliveryId, executionId, status: "queued", duplicate: false}`; `200` with `duplicate: true` for a
repeated `Idempotency-Key`; `409` `workflow_unavailable` (not published) or `replay_detected`;
`429` with `Retry-After`; errors are `{"error": {"code", "message", "details?"}}`.

### Authentication

* **signature** (default): headers `X-AgentSphere-Timestamp: <unix seconds>` and
  `X-AgentSphere-Signature: v1=<hex HMAC-SHA256(secret, "<timestamp>.<raw body>")>`.
  Timestamps outside `WEBHOOK_SIGNATURE_TOLERANCE_SECONDS` are rejected; an accepted signature can
  never be accepted twice (unique index on its hash) -> replay protection.
* **secret**: `X-Webhook-Secret: <secret>`, constant-time compare.

```python
import hashlib, hmac, json, time, requests
body = json.dumps({"id": 7}).encode()
ts = str(int(time.time()))
sig = "v1=" + hmac.new(SECRET.encode(), ts.encode() + b"." + body, hashlib.sha256).hexdigest()
requests.post(URL, data=body, headers={"X-AgentSphere-Timestamp": ts, "X-AgentSphere-Signature": sig,
              "Content-Type": "application/json", "Idempotency-Key": "order-7"})
```

### Secrets

Generated server-side, encrypted at rest (Fernet, `TRIGGER_SECRET_ENCRYPTION_KEY`; required outside
development), **never** returned by GET/list, logged, audited, or stored in delivery records. The
plaintext is returned exactly once, in the create or rotate-secret response (a deliberate
interpretation of "never expose secrets": a secret that cannot be retrieved once is unusable).
Triggers created from builder nodes get a secret at publish time but nobody has seen it — click
**Rotate secret** in Automation to reveal a new one. Rotation accepts `graceSeconds` (default
`WEBHOOK_SECRET_ROTATION_GRACE_SECONDS`, 0 = revoke immediately) during which the previous secret
still verifies. Delivery logs store only allow-listed headers (never signature/secret headers) and
a 2 KB payload preview **only for authenticated requests**.

### Idempotency, limits

`Idempotency-Key` (1-255 printable ASCII) dedupes per trigger via a unique partial index on accepted
deliveries (race-safe). A delivery that fails because the workflow is unavailable does not consume
its key. Limits: `WEBHOOK_MAX_BODY_BYTES`, per-IP and per-trigger rate limits
(`WEBHOOK_RATE_LIMIT_PER_MINUTE` or the trigger's `rateLimitPerMinute`; Redis fixed window shared
across API instances, in-memory fallback if Redis is unreachable).

## Event registry

`app/services/event_registry.py`. Each `EventDefinition` has a type, pydantic payload model and the
payload fields triggers may filter on (equality). Future integrations call `register_event(...)`.

| Event | Emitted by | Filterable |
|---|---|---|
| `workflow.execution.completed` | worker, on successful completion | `workflow_id` |
| `workflow.execution.failed` | worker, when retries are exhausted / not retryable (not on each retry) | `workflow_id` |
| `agent.execution.completed` | `execute_agent` | `agent_id` |
| `approval.completed` | *registered; emitter ships with Milestone 11* | `decision`, `workflow_id` |
| `knowledge_base.processing.completed` | *registered; emitter ships with Milestone 13* | `knowledge_base_id` |

Dispatch (`app/services/event_dispatch.py`): validate payload -> tenant taken from the emitting row
(never the payload) -> active event triggers of that tenant matching type + filters -> idempotent
`fire_trigger` keyed `evt:{event_id}` -> enqueue. Emitters use `safe_dispatch_event`, which never
raises. **Recursion guard**: executions started by events carry `trigger.chain` (workflow ids) and
`depth`; a trigger whose workflow is already in the chain — including the emitting workflow itself —
is recorded `skipped_loop`, and depth is capped by `EVENT_TRIGGER_MAX_DEPTH`.
`GET /api/v1/triggers/event-types` returns the registry with JSON Schemas.

## API

| | |
|---|---|
| `GET /api/v1/triggers?workflow_id&type&state` | list (`trigger:read`) |
| `POST /api/v1/triggers` | create schedule / webhook / event (`trigger:create`); webhook response includes the one-time `secret` |
| `GET /triggers/{id}`, `PATCH /triggers/{id}` | read / edit API-created triggers (`trigger:update`) |
| `POST /triggers/{id}/{enable\|disable\|pause\|resume}` | state changes (`trigger:update`) |
| `POST /triggers/{id}/rotate-secret` `{graceSeconds?}` | `trigger:rotate_secret` |
| `DELETE /triggers/{id}` | API-created only (`trigger:delete`) |
| `GET /triggers/{id}/runs`, `/deliveries` | trigger execution history / webhook deliveries (`trigger:read`) |
| `POST /triggers/schedule-preview` | next N runs, DST-aware (`trigger:read`) |
| `GET /triggers/event-types` | event registry (`trigger:read`) |
| `ANY /hooks/{public_id}` | public ingress, authenticated by secret/signature |

RBAC: owner/admin all five `trigger:*` permissions; member read/create/update; viewer read.
Existing databases pick up the new permissions by re-running `python -m app.db.seed` (idempotent).
Other tenants' triggers return 404. Every create/update/state change/rotation/delete/publish-sync is
written to `audit_logs` (`trigger.*`) without secrets.

## Configuration (environment variables)

| Variable | Default | |
|---|---|---|
| `TRIGGER_SECRET_ENCRYPTION_KEY` | – | Fernet key; **required outside development** |
| `SCHEDULER_POLL_INTERVAL_SECONDS` | 10 | tick period (cron granularity, capped at 30) |
| `SCHEDULER_BATCH_SIZE` | 50 | triggers claimed per tick |
| `SCHEDULER_MISFIRE_GRACE_SECONDS` | 3600 | late-fire window |
| `SCHEDULER_MIN_INTERVAL_SECONDS` | 60 | minimum interval / cron frequency |
| `SCHEDULER_AUTO_PAUSE_AFTER_FAILURES` | 5 | |
| `SCHEDULER_STRANDED_EXECUTION_SECONDS` | 60 | re-enqueue threshold |
| `TRIGGER_MAX_PER_WORKFLOW` | 20 | API-created triggers per workflow |
| `TRIGGER_MAX_ACTIVE_EXECUTIONS_PER_WORKFLOW` | 50 | |
| `WEBHOOK_MAX_BODY_BYTES` | 262144 | (execution input limit still applies) |
| `WEBHOOK_RATE_LIMIT_PER_MINUTE` | 60 | per trigger; per-IP limit is 5x |
| `WEBHOOK_SIGNATURE_TOLERANCE_SECONDS` | 300 | |
| `WEBHOOK_SECRET_ROTATION_GRACE_SECONDS` | 3600 | |
| `WEBHOOK_RATE_LIMIT_BACKEND` | `redis` | `redis` \| `memory` |
| `EVENT_TRIGGER_MAX_DEPTH` | 3 | |

## Local development (Podman)

```bash
podman-compose -f podman-compose.yml up -d        # Postgres + Redis
cd backend && source .venv/bin/activate
alembic upgrade head && python -m app.db.seed     # migration a3c4d5e6f7a8 + new permissions
uvicorn app.main:app --reload --port 8000
arq app.worker.WorkerSettings                     # runs jobs AND the scheduler cron tick
# optional dedicated scheduler (safe alongside workers):  python -m app.scheduler
cd ../frontend && npm run dev                     # Automation UI at http://localhost:5173/automation
```

To try it: publish a workflow containing a Schedule Trigger node (cron `*/5 * * * *`) or create a
trigger in **Automation**; watch it fire within one poll interval. For webhooks, create a webhook
trigger, copy the secret from the one-time dialog and sign requests as shown above.
Webhook ingress and the scheduler assume the migration/owner database role bypasses RLS (a
superuser in the Podman setup), consistent with the existing worker-recovery code path.

## Known limitations

* Approval (M11) and knowledge-base (M13) events are registered and dispatchable but nothing emits them yet.
* Trigger firing is at-least-once at the queue boundary and exactly-once at the `trigger_runs` ledger.
* Webhook payload previews are stored (2 KB, tenant-scoped, authenticated requests only); there is no retention job yet for `webhook_deliveries` / `trigger_runs`.
* Rate-limited and unknown-id webhook requests are not persisted (to avoid write amplification).
* Event triggers have no node type in the builder (API/Automation only).
* Webhook payloads are JSON only; form-encoded bodies are rejected.
* Deleting a *workflow that already has executions* fails (pre-existing Milestone 8 ORM-cascade issue, unrelated to triggers; DB cascade for triggers works).

---

# Implementation record (audit, plan, gaps)

## 1. Audit findings (pre-implementation)

| Area | State before M10 | Gap |
|---|---|---|
| Trigger nodes | `schedule_trigger` / `webhook_trigger` were editor-placeable only; `validation.py` rejected them at publish (`no_executor`); frontend config types (`cronExpression`, `requireSignature`, …) were never persisted to anything runtime | No scheduler, no webhook receiver, no config validation |
| Execution | `create_queued_execution` (publish check, validation, size limit, idempotency key) + ARQ `process_workflow_execution_job`; worker startup recovers queued/running executions | Reuse as-is. Needs `commit=False` + metadata params so trigger paths can create the execution atomically with their own bookkeeping |
| Redis / queue | ARQ queue `arq:queue`; deterministic job id `wfexec:{execution_id}` (enqueue is idempotent) | Reuse; add a cron tick to the existing worker |
| Auth / RBAC | `require_permission(...)`, seeded permissions/roles, RLS via `app.current_tenant_id` | New `trigger:*` permissions; public webhook ingress has no user/tenant until the trigger is resolved |
| RLS | `FORCE ROW LEVEL SECURITY` + `tenant_isolation` policy per table | Public lookup of `public_id -> tenant` must not require disabling RLS → `SECURITY DEFINER` lookup function |
| Rate limiting | in-process sliding window (login only) | Webhooks need a distributed limiter (Redis, memory fallback) |
| Audit | `record_audit_event` | Use for every trigger config change (never include secrets) |
| Events | Execution events (M9) are per-execution timeline rows, not a trigger bus | New event registry + dispatcher |
| Entry node | Compiler starts the graph at the single `manual_trigger` | Schedule/webhook nodes are **trigger declarations**, not graph nodes (compiled out, no edges) — keeps triggers distinct from execution nodes |

## 2. Plan

1. `workflow_triggers`, `trigger_runs`, `webhook_deliveries` tables (RLS, migration).
2. Pure schedule calculator (once / interval / cron, IANA timezone, DST, start/end).
3. One shared `fire_trigger()` path → `create_queued_execution` → existing ARQ queue.
4. Scheduler tick (`FOR UPDATE SKIP LOCKED` claim + unique `trigger_runs(trigger_id, idempotency_key)`), hosted as an ARQ cron job in the existing worker and optionally as `python -m app.scheduler`.
5. Public webhook ingress `/api/v1/hooks/{public_id}` (HMAC signature or shared secret, replay protection, size limit, rate limit, JSON-Schema payload validation, idempotency, delivery log).
6. Event registry + dispatcher (workflow completed/failed, agent completed, approval completed, KB processed) with loop prevention and idempotency.
7. Management API `/api/v1/triggers`, publish-time sync from trigger nodes, validation.
8. Frontend: builder config forms + Automation pages.
9. Tests, docs, tracker.

## 3. Scope boundaries / gaps knowingly left

- Approval (M11) and knowledge-base (M13) subsystems do not exist yet; their event types and schemas are registered and fully dispatchable, but no code emits them until those milestones land.
- External integrations (M12) are not implemented; the registry is the extension point.
