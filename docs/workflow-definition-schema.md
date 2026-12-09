# Workflow Definition Schema

The canonical, persisted workflow format. It is **independent of React
Flow's internal representation** (reused from Milestone 1's
`WorkflowDefinition` — see
[frontend/src/types/workflow.ts](../frontend/src/types/workflow.ts) for
the frontend's parallel TypeScript type, and
[backend/app/schemas/workflow.py](../backend/app/schemas/workflow.py) for
the Pydantic model the backend validates/executes against).

## Top-level shape

```json
{
  "schemaVersion": 1,
  "nodes": [ ... ],
  "edges": [ ... ],
  "variables": {}
}
```

| Field | Type | Notes |
| --- | --- | --- |
| `schemaVersion` | int | Currently only `1` is supported (`app.engine.validation.SUPPORTED_SCHEMA_VERSIONS`). |
| `nodes` | array | See below. |
| `edges` | array | See below. |
| `variables` | object | Workflow-level variables (reserved; not yet read by any executor). |

## Nodes

```json
{
  "id": "trigger_1",
  "type": "manual_trigger",
  "name": "Start",
  "position": { "x": 0, "y": 0 },
  "config": { ... },
  "inputMapping": {},
  "outputs": []
}
```

- `id` — unique within the workflow (validation rejects duplicates).
- `type` — one of `manual_trigger`, `ai_agent`, `api_request`, `condition`,
  `human_approval`, `output`. Only the first four have a registered
  executor in Milestone 3 — `api_request`/`human_approval` may still
  appear in a *draft* definition (useful once the editor adds them), but
  publishing or executing a workflow that uses one is rejected with a
  `no_executor` validation error.
- `name` / `position` — editor metadata, unused by the execution engine.
- `config` — **node-type-specific**, see below. Validated by
  `app.engine.validation._required_config_keys` and interpreted by the
  node's executor in `app/engine/node_executors/`.
- `inputMapping` / `outputs` — carried over from the Milestone 1 editor
  format; not consumed by the execution engine (nodes instead read state
  via `{{ path }}` templates / `field` config, see below).

### `manual_trigger`

No required config. Its executor output is simply the execution's
`input_data`, so later nodes can reference it as
`{{ node_outputs.<trigger_id>.<key> }}` just like any other node.

### `ai_agent`

```json
{
  "model": "gpt-4o-mini",
  "system_prompt": "You are a helpful research assistant.",
  "user_prompt": "Research the following topic: {{ input.topic }}"
}
```

- `user_prompt` (**required**, non-empty string) — sent to the model as
  the human message. May reference state via `{{ path }}` placeholders.
- `system_prompt` (optional) — sent as the system message if non-empty.
- `model` (optional) — defaults to `OPENAI_DEFAULT_MODEL`.

Calls OpenAI via `langchain_openai.ChatOpenAI`. If `OPENAI_API_KEY` isn't
configured, the node fails immediately with a clear configuration error
— it never returns a fake/placeholder response.

### `condition` (If/Else)

```json
{
  "field": "node_outputs.api_1.status",
  "operator": "equals",
  "value": 200
}
```

- `field` (**required**) — dotted path into state (`input.*` or
  `node_outputs.*`).
- `operator` (**required**) — one of `equals`, `not_equals`, `contains`,
  `greater_than`, `less_than`. **No `eval()`/arbitrary expressions are
  ever used.**
- `value` (**required**) — the literal to compare against.

A `condition` node's two outgoing edges must use `sourceHandle: "true"`
and `sourceHandle: "false"` to mark each branch.

### `output`

```json
{
  "output_key": "result",
  "source_node_id": "agent_1"
}
```

- `output_key` (**required**) — key under which the extracted value is
  stored in the execution's `output_data`.
- `value` (optional) — a static literal to store under `output_key`
  instead of reading from an upstream node. Takes precedence over
  `source_node_id`. Useful for giving each branch of an If/Else a fixed
  result, e.g. `{"output_key": "verdict", "value": "good boy"}` on one
  branch and `{"output_key": "verdict", "value": "bad boy"}` on the other.
- `source_node_id` (optional) — which upstream node's output to extract.
  Ignored if `value` is set. If omitted (and `value` isn't set), the
  output node's single graph predecessor is used automatically; required
  if the output node has more than one predecessor.

## Edges

```json
{ "id": "e1", "source": "trigger_1", "target": "agent_1" }
{ "id": "e2", "source": "condition_1", "sourceHandle": "true", "target": "output_1" }
```

- `source` / `target` — must reference existing node ids.
- `sourceHandle` — required for branching nodes (`condition`:
  `"true"`/`"false"`; `human_approval`: `"approved"`/`"rejected"`),
  `null`/omitted otherwise.

## State reference paths (`{{ ... }}` templates and `condition.field`)

Only two roots are allowed, enforced by
`app.engine.template.resolve_path` — anything else raises a clear error
rather than silently resolving to `None`:

- `input.<key>` — the execution's `input_data`.
- `node_outputs.<node_id>.<key>` — another node's output.

## Full example

```json
{
  "schemaVersion": 1,
  "nodes": [
    { "id": "trigger_1", "type": "manual_trigger", "name": "Start", "position": {"x": 0, "y": 0}, "config": {} },
    {
      "id": "agent_1",
      "type": "ai_agent",
      "name": "Research",
      "position": {"x": 1, "y": 0},
      "config": {
        "system_prompt": "You are a helpful research assistant.",
        "user_prompt": "Research the following topic: {{ input.topic }}"
      }
    },
    { "id": "output_1", "type": "output", "name": "Result", "position": {"x": 2, "y": 0}, "config": {"output_key": "result"} }
  ],
  "edges": [
    { "id": "e1", "source": "trigger_1", "target": "agent_1" },
    { "id": "e2", "source": "agent_1", "target": "output_1" }
  ],
  "variables": {}
}
```

## Structural validation rules

Enforced by `app.engine.validation.validate_workflow_definition`:

- Supported `schemaVersion`.
- Unique node ids.
- Supported node types (and, when `require_executable=True`, only types
  with a registered executor).
- Valid edge source/target ids; no self-loops; no duplicate edges.
- Exactly one `manual_trigger` node.
- At least one `output` node.
- `condition`/`human_approval` nodes must have both branches wired.
- No unsupported cycles (DFS-based cycle detection).
- No unreachable nodes (BFS from the trigger).
- A path must exist from the trigger to at least one output node.
- Required per-node-type config present (see above).

`POST /workflows/{id}/validate` runs these checks with
`require_executable=False` (a draft may reference not-yet-executable node
types while being edited). `POST /workflows/{id}/publish` and
`POST /workflows/{id}/execute` both run with `require_executable=True`.

## Human approval node (Milestone 11)

`human_approval` is now executable. It pauses the workflow and routes along its `approved` or `rejected`
outgoing edge (expired requests follow `rejected` unless `onExpire: "fail"`). Config keys are documented in
[human-approval.md](human-approval.md).

## Trigger declaration nodes (Milestone 10)

`schedule_trigger` and `webhook_trigger` nodes configure how a published workflow is started. They are
validated at publish, synced into `workflow_triggers`, must not have edges, and are not part of the execution
graph (the single `manual_trigger` remains the entry node). Config keys are documented in
[triggers-and-automation.md](triggers-and-automation.md).
