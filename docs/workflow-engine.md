# Workflow Execution Engine

Milestones 3 and 8: a workflow execution engine built on FastAPI +
LangGraph, executed asynchronously via Redis-backed ARQ workers.

Worker runtime details are documented in
[docs/background-workers.md](background-workers.md).

See also: [docs/workflow-definition-schema.md](workflow-definition-schema.md)
(the JSON format), [docs/database-design.md](database-design.md) (full
schema), [docs/security.md](security.md) (tenant isolation / RLS).

## Architecture

```mermaid
graph LR
  API["POST /workflows/{id}/execute"] --> DB[(PostgreSQL)]
  API --> Q[(Redis queue)]
  Q --> WORKER[ARQ Worker]
  WORKER -->|load execution/version| DB
  WORKER -->|compile + run| LG[LangGraph StateGraph]
  LG --> NODES[Node executors]
  NODES --> REG[engine.registry]
  WORKER -->|persist node + final status| DB
```

### Module layout

```
backend/app/
  engine/
    state.py             WorkflowExecutionState (TypedDict)
    registry.py           node-type -> executor registration
    template.py            safe {{ path }} resolution (no eval)
    validation.py          structural + config validation
    compiler.py             WorkflowDefinition -> LangGraph StateGraph
    executor.py              execution service (DB + compiler orchestration)
    node_executors/
      base.py               NodeExecutionError, NodeExecutionContext
      manual_trigger.py
      ai_agent.py
      condition.py
      output.py
  models/workflow.py        + WorkflowExecution, NodeExecution (this milestone)
  schemas/execution.py       execution/node-execution Pydantic schemas
  api/v1/workflows.py        + validate/publish/versions/execute endpoints
  api/v1/executions.py        execution history/detail/nodes endpoints
```

This reuses the existing `app/{core,models,schemas,api/v1}` layout from
Milestones 1–2 rather than introducing a separate `app/modules/workflows/`
tree, and adds `app/engine/` for execution-specific logic that doesn't
fit the models/schemas/api split.

## Execution state

```python
class WorkflowExecutionState(TypedDict, total=False):
    input: dict[str, Any]
    node_outputs: dict[str, Any]
    current_node: str | None
    execution_id: str
    tenant_id: str
  user_id: str
    final_output: dict[str, Any]
    error: str | None
```

Threaded through every node in the compiled graph. It is plain,
JSON-serializable data — node executors never receive ORM objects or a
DB session, keeping them independent and easy to test/add to later.

## Node executors

A node executor is a small async callable:
`(state, node, context) -> dict[str, Any]`, registered via
`@register("node_type")`. Four are implemented in this milestone:
`manual_trigger`, `ai_agent`, `condition`, `output`. Adding
`api_request`/`human_approval`/`delay` later only requires a new module
in `node_executors/` — nothing else changes.

The `ai_agent` executor supports:

- Direct prompt mode: invokes provider based on node config
  (`user_prompt` / `system_prompt`).
- Managed mode: resolves `agent_id` (and optional
  `agent_version_number`) and invokes the shared Agent execution service,
  then returns the persisted result into workflow state.

Executors raise `NodeExecutionError` for any expected failure (missing
config, provider error, unresolvable state reference). The compiler's
per-node wrapper catches it, records the `NodeExecution` row as `failed`,
and re-raises to stop the graph.

## Compiler

`app.engine.compiler.compile_workflow` builds a `langgraph.graph.StateGraph`:

- One `add_node` per workflow node, wrapping the registered executor with
  persistence callbacks (`on_node_start`/`on_node_complete`) and output
  bookkeeping (`node_outputs[node.id] = result`; for `output` nodes, also
  merges into `final_output`).
- `START -> <trigger node>`.
- Plain nodes: one `add_edge` per outgoing edge.
- `condition`/`human_approval` nodes: `add_conditional_edges`, routing on
  the node's own `node_outputs[node_id]["result"]` boolean.
- Nodes with no outgoing edges: `add_edge(node_id, END)`.

The compiler has **no dependency on React Flow** and no dependency on the
database — it's pure graph construction from a `WorkflowDefinition`.

## Execution service (`app/engine/executor.py`)

`execute_workflow(db, tenant_id, user_id, workflow_id, input_data, ...)`:

1. Verifies **tenant ownership** of the workflow (defense-in-depth:
   explicit `tenant_id` filter *and* PostgreSQL RLS — see
   [docs/security.md](security.md)).
2. Rejects execution if the workflow has no published version
   (`workflow.status != published`) — drafts and archived versions can
   never be executed.
3. Loads the **exact** published `WorkflowVersion` row (matched by
   `workflow.published_version_number`), never a draft.
4. Re-validates the definition defensively (`require_executable=True`) —
   publish already validates, so this should never trigger, but it's
   cheap insurance against a corrupted/hand-edited row.
5. Creates the `WorkflowExecution` row (`status=pending` → `running`).
6. Compiles + runs the graph via `ainvoke`, with callbacks that create a
   `NodeExecution` row (`status=running`) before each node and update it
   (`completed`/`failed`) after.
7. On completion: `status=completed`, `output_data=final_output`. On any
   node failure: `status=failed`, `error_message` set. Either way,
   `completed_at` is always set.
8. Any node that never ran on the executed path (the untaken branch of
   an If/Else) gets a `NodeExecution` row with `status=skipped`, so the
   full node list is always visible in execution history.
9. Commits **once**, at the very end (see the RLS/transaction note below).

Input size is capped by `WORKFLOW_EXECUTION_MAX_INPUT_BYTES` (default
100 KB) and rejected before any node runs.

### Why only one commit

PostgreSQL RLS tenant context here is transaction-local
(`set_config(..., true)`, same mechanism as Milestones 1–2). Committing
mid-execution would clear that context before the next per-node
read/write in the *same* request — so the execution service only
`flush()`es between steps and `commit()`s once, after the whole run
finishes (success or failure). See [docs/security.md](security.md) for
the full explanation and the bug this avoids.

### Why no live progress stream yet

Because everything commits once at the end, per-node progress isn't
durably visible to *other* requests until the execution finishes — there
is no real-time "node X is now running" push yet. That's intentional:
Milestone 3 is a synchronous, in-process execution model; live progress
needs SSE (Milestone 6) and/or moving node-level writes to their own
short transactions once a background worker (Milestone 5) is involved.

## Background worker runtime

As of Milestone 8, execution is queue-first:

- `POST /workflows/{id}/execute` enqueues work and returns an execution id.
- ARQ workers consume jobs, create fresh async DB sessions, restore
  tenant/user context, and run workflow attempts.
- Reliability controls include retries, exponential backoff, timeout,
  cancellation, dead-letter tracking, and stale-run recovery.

See [docs/background-workers.md](background-workers.md) for operational
details.

## API endpoints

| Method & path | Purpose |
| --- | --- |
| `POST /api/v1/workflows` | Create a workflow (Milestone 1) |
| `GET /api/v1/workflows` | List the tenant's workflows (Milestone 1) |
| `GET /api/v1/workflows/{id}` | Workflow detail + current draft (Milestone 1) |
| `PUT /api/v1/workflows/{id}` | Update workflow metadata (name/description) only |
| `PUT /api/v1/workflows/{id}/draft` | Combined metadata+definition update (Milestone 1 editor autosave; unchanged) |
| `PUT /api/v1/workflows/{id}/definition` | Update only the draft definition |
| `POST /api/v1/workflows/{id}/validate` | Validate the current draft (`require_executable=False`) |
| `POST /api/v1/workflows/{id}/publish` | Snapshot the draft into a new immutable published version; opens a fresh draft |
| `GET /api/v1/workflows/{id}/versions` | List all versions (draft + published + archived) |
| `POST /api/v1/workflows/{id}/execute` | Enqueue async execution of the latest published version |
| `GET /api/v1/executions` | List the tenant's execution history |
| `GET /api/v1/executions/{id}` | Execution detail, including all node executions |
| `GET /api/v1/executions/{id}/nodes` | Node-level execution rows only |
| `POST /api/v1/executions/{id}/cancel` | Request cancellation (or cancel immediately if still queued) |
| `POST /api/v1/executions/{id}/retry` | Create and enqueue a retry execution when eligible |
| `DELETE /api/v1/workflows/{id}` | Delete a workflow (Milestone 1) |

All endpoints depend on `TenantContext` (never a client-supplied tenant
id) and return `404` for cross-tenant access attempts.

## Environment variables

| Variable | Default | Purpose |
| --- | --- | --- |
| `LLM_PROVIDER` | `openai` | Which provider `ai_agent` nodes call: `openai` or `ollama`. Server-side only — never selectable per-node, so a workflow definition can't control which credentials/network egress are used. |
| `OPENAI_API_KEY` | *(unset)* | Required when `LLM_PROVIDER=openai`. Unset → nodes fail with a clear config error, never a fake response. |
| `OPENAI_DEFAULT_MODEL` | `gpt-4o-mini` | Used when a node's `config.model` is omitted (`openai` provider). |
| `OLLAMA_BASE_URL` | `http://localhost:11434/v1` | Used when `LLM_PROVIDER=ollama` — a local Ollama server's OpenAI-compatible endpoint. No real API key needed. |
| `OLLAMA_DEFAULT_MODEL` | `llama3.2:1b` | Used when a node's `config.model` is omitted (`ollama` provider). |
| `AI_AGENT_TIMEOUT_SECONDS` | `30` | Per-call timeout passed to the chat client. |
| `WORKFLOW_EXECUTION_MAX_INPUT_BYTES` | `100000` | Max JSON-encoded size of `execute`'s `input_data`. |

### Using a local Ollama server instead of OpenAI

No OpenAI account needed for local dev:

```bash
podman start ollama   # or: ollama serve
```

```env
# backend/.env
LLM_PROVIDER=ollama
OLLAMA_BASE_URL=http://localhost:11434/v1
OLLAMA_DEFAULT_MODEL=llama3.2:1b
```

Restart the backend after changing `.env` (it's read once at process
start via `app.core.config.get_settings`, which is cached). Node configs
are unchanged — `ai_agent`'s `config.model`, if set, still overrides the
default for that specific node.

## Walkthrough: create, publish, execute

```bash
# 1. Mint a dev token (seeded dev tenant/user — see docs/database-design.md)
TOKEN=$(curl -s -X POST http://localhost:8000/api/v1/auth/dev-token \
  -H 'Content-Type: application/json' -d '{}' | python3 -c "import sys,json;print(json.load(sys.stdin)['access_token'])")

# 2. Create a workflow
WFID=$(curl -s -X POST http://localhost:8000/api/v1/workflows \
  -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' \
  -d '{"name":"Research Assistant"}' | python3 -c "import sys,json;print(json.load(sys.stdin)['id'])")

# 3. Set its definition (trigger -> ai_agent -> output)
curl -s -X PUT "http://localhost:8000/api/v1/workflows/$WFID/definition" \
  -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' -d '{
    "definition": {
      "schemaVersion": 1,
      "nodes": [
        {"id":"trigger_1","type":"manual_trigger","name":"Start","position":{"x":0,"y":0},"config":{}},
        {"id":"agent_1","type":"ai_agent","name":"Research","position":{"x":1,"y":0},
         "config":{"system_prompt":"You are a helpful research assistant.",
                    "user_prompt":"Research the following topic: {{ input.topic }}"}},
        {"id":"output_1","type":"output","name":"Result","position":{"x":2,"y":0},"config":{"output_key":"result"}}
      ],
      "edges": [
        {"id":"e1","source":"trigger_1","target":"agent_1"},
        {"id":"e2","source":"agent_1","target":"output_1"}
      ],
      "variables": {}
    }
  }'

# 4. Validate (optional — publish validates too)
curl -s -X POST "http://localhost:8000/api/v1/workflows/$WFID/validate" -H "Authorization: Bearer $TOKEN"
# {"valid":true,"errors":[]}

# 5. Publish
curl -s -X POST "http://localhost:8000/api/v1/workflows/$WFID/publish" -H "Authorization: Bearer $TOKEN"
# {"id":"...","workflowId":"...","version":1,"status":"published","publishedAt":"..."}

# 6. Execute (requires OPENAI_API_KEY to be set for this ai_agent example)
EXECUTION=$(curl -s -X POST "http://localhost:8000/api/v1/workflows/$WFID/execute" \
  -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' \
  -d '{"input_data": {"topic": "LangGraph"}}')
echo "$EXECUTION"
EXID=$(echo "$EXECUTION" | python3 -c "import sys,json;print(json.load(sys.stdin)['id'])")
# response status is typically queued/running (async worker model)

# 7. Poll execution + node-level detail
curl -s "http://localhost:8000/api/v1/executions/$EXID" -H "Authorization: Bearer $TOKEN" | python3 -m json.tool
curl -s "http://localhost:8000/api/v1/executions/$EXID/nodes" -H "Authorization: Bearer $TOKEN" | python3 -m json.tool

# 8. Optional: cancel an in-flight execution
curl -s -X POST "http://localhost:8000/api/v1/executions/$EXID/cancel" -H "Authorization: Bearer $TOKEN" | python3 -m json.tool

# 9. Optional: retry a failed/cancelled execution
curl -s -X POST "http://localhost:8000/api/v1/executions/$EXID/retry" -H "Authorization: Bearer $TOKEN" | python3 -m json.tool

# 10. Execution history
curl -s "http://localhost:8000/api/v1/executions" -H "Authorization: Bearer $TOKEN" | python3 -m json.tool
```

A condition/branching example (no OpenAI key required) is in
[docs/workflow-definition-schema.md](workflow-definition-schema.md#condition-ifelse).

## Running tests

```bash
cd backend && source .venv/bin/activate && pytest
```

Relevant test files for this milestone:

- `tests/test_workflow_validation.py` — structural validator unit tests.
- `tests/test_workflow_execution.py` — full create → definition → validate
  → publish → execute flow through the API, including AI Agent execution
  with a mocked model provider, AI Agent failure with no API key
  configured, If/Else branch routing (both directions), and node/execution
  history persistence.
- `tests/test_execution_tenant_isolation.py` — tenant A cannot read
  another tenant's workflow or execution via the API.
- `tests/test_execution_rls_isolation.py` — the same isolation guarantee
  verified directly against PostgreSQL using the restricted
  `agentsphere_app` role (not just mocked at the application layer).

## Known limitations (by design, deferred to later milestones)

- `api_request` and `human_approval` node types exist in the schema but
  have no executor yet; publishing/executing a workflow that uses one is
  rejected with a clear `no_executor` validation error.
- Worker process must be running to process queued executions.
- No automatic triggers, webhooks, or scheduling (Milestone 6).
- No SSE/live progress (Milestone 6); execution status is only visible
  via polling `GET /executions/{id}` after it completes.
- No fine-grained permission checks beyond "has an active membership in
  this tenant" (see [docs/security.md](security.md#security-considerations--known-gaps-tracked-for-later-milestones)).
