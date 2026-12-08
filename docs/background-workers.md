# Background Workers and Asynchronous Execution

Milestone 8 moves workflow execution off the API request thread and into
Redis-backed ARQ workers.

Milestone 9 adds execution monitoring and observability over the async
runtime using persisted execution events + tenant-scoped SSE streams.

## Architecture

```mermaid
graph LR
  API[POST /workflows/{id}/execute] --> DB[(PostgreSQL)]
  API --> REDIS[(Redis queue)]
  REDIS --> WORKER[ARQ worker process]
  WORKER --> DB
  WORKER --> LANG[LangGraph compiler/executors]
  API --> POLL[GET /executions/{id}]
  POLL --> DB
```

### Backend components

- Queue utilities: `backend/app/workers/queue.py`
- Worker job handlers: `backend/app/workers/workflow_jobs.py`
- ARQ worker entrypoint: `backend/app/worker.py`
- Execution orchestration: `backend/app/engine/executor.py`
- API endpoints:
  - `POST /api/v1/workflows/{id}/execute`
  - `POST /api/v1/executions/{id}/cancel`
  - `POST /api/v1/executions/{id}/retry`
  - `GET /api/v1/executions`, `GET /api/v1/executions/{id}`
  - `GET /api/v1/executions/overview`
  - `GET /api/v1/executions/history`
  - `GET /api/v1/executions/{id}/events`
  - `GET /api/v1/executions/stream` (SSE)

## Monitoring and observability

- Every execution lifecycle transition can be recorded in
  `execution_events` (queued, started, node started/completed/failed,
  retry scheduled, completed/failed/cancelled, dead-lettered, recovered).
- Events are persisted in Postgres (history/replay source of truth) and
  published to Redis pub/sub for realtime fanout.
- SSE streams are tenant-scoped and support:
  - `Last-Event-ID` reconnect semantics
  - optional execution-specific filtering (`execution_id`)
  - heartbeat messages for idle periods
- Event payloads and execution details are masked with sensitive-key
  redaction before API response/streaming.

## Execution lifecycle

Workflow execution statuses:

- `queued`
- `running`
- `retrying`
- `completed`
- `failed`
- `cancelled`

Worker and API paths enforce valid transitions and persist:

- `started_at`, `completed_at`
- `cancel_requested_at`, `cancelled_at`
- `retry_count`, `max_retries`, `next_retry_at`
- `dead_lettered_at`
- `worker_id`, `queue_job_id`
- `error_message` and `metadata_json`

## Reliability behavior

### Retries and backoff

- Configurable maximum retries (`WORKFLOW_RETRY_MAX_ATTEMPTS`)
- Exponential backoff with cap:
  - base: `WORKFLOW_RETRY_BACKOFF_SECONDS`
  - max: `WORKFLOW_RETRY_BACKOFF_MAX_SECONDS`
- Retry state is persisted (`retrying`) before requeue/defer.

### Timeouts

- Per-execution timeout is persisted (`timeout_seconds`)
- Defaults from `WORKFLOW_EXECUTION_TIMEOUT_SECONDS`
- Timeouts are marked failed with `failure_kind=timeout`

### Cancellation

- `POST /executions/{id}/cancel` supports queued/running jobs.
- Queued jobs are immediately marked `cancelled`.
- Running jobs are cancellation-requested and cooperatively cancelled at
  node boundaries.

### Duplicate prevention and idempotency

- Queue job IDs are deterministic (`wfexec:{execution_id}`), preventing
  duplicate queue records for the same execution.
- API supports `idempotency_key` in execute payload to avoid creating
  duplicate execution records for repeated client retries.

### Dead-letter tracking

Failed jobs that exceed retry limits or are unsafe to retry are marked with:

- `dead_lettered_at`
- metadata reason (`dead_letter_reason`)

### Recovery after worker restart

On worker startup:

- stale queued/retrying/running executions are identified
- recoverable executions are moved to `queued`
- jobs are re-enqueued safely

## Tenant and user context in workers

- API enqueues both `execution_id` and `tenant_id`.
- Worker sets transaction-local tenant/user context using PostgreSQL
  `set_config` before execution.
- Execution loads are tenant-scoped and remain RLS-compatible.

## Local development (Podman)

Start local infrastructure:

```bash
podman-compose -f podman-compose.yml up -d
```

Start backend API:

```bash
cd backend
source .venv/bin/activate
uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Start worker process (separate terminal):

```bash
cd backend
source .venv/bin/activate
arq app.worker.WorkerSettings
```

Scale workers by launching multiple worker processes with the same command.

## Environment variables

- `REDIS_URL` (default: `redis://localhost:6379/0`)
- `WORKFLOW_QUEUE_NAME` (default: `arq:queue`)
- `WORKFLOW_WORKER_CONCURRENCY` (default: `4`)
- `WORKFLOW_RETRY_MAX_ATTEMPTS` (default: `3`)
- `WORKFLOW_RETRY_BACKOFF_SECONDS` (default: `5`)
- `WORKFLOW_RETRY_BACKOFF_MAX_SECONDS` (default: `300`)
- `WORKFLOW_EXECUTION_TIMEOUT_SECONDS` (default: `120`)
- `WORKFLOW_STALE_RUNNING_TIMEOUT_SECONDS` (default: `600`)

## Notes on side effects and retries

To avoid blind replay of non-idempotent operations, the worker prevents
automatic retries when a failed execution already completed known
non-idempotent node types (`api_request`, `webhook_trigger`,
`human_approval`).

Future milestones can extend this with explicit idempotency keys per tool,
external outbox patterns, and side-effect checkpoints.
