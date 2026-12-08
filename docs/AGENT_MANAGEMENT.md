# Agent Management

Milestone 7 introduces reusable, tenant-scoped AI agents that can be:

- Created and configured
- Versioned and published immutably
- Tested directly via API/UI
- Reused by workflow `ai_agent` nodes

## Data Model

## Agent

- `id`
- `tenant_id`
- `name`
- `description`
- `status`
- `created_by`
- `published_version_number`
- `created_at`
- `updated_at`

## AgentVersion

- `id`
- `agent_id`
- `tenant_id`
- `version_number`
- `status`
- `role`
- `system_prompt`
- `model_provider`
- `model_name`
- `temperature`
- `max_tokens`
- `timeout`
- `input_schema`
- `output_schema`
- `configuration`
- `created_by`
- `created_at`
- `published_at`

## AgentTool

- `agent_version_id`
- `tool_id`
- `permissions`
- `configuration`

## AgentKnowledgeBase

- `agent_version_id`
- `knowledge_base_id`
- `retrieval_configuration`

## AgentExecution

- `agent_id`
- `agent_version_id`
- `tenant_id`
- `execution_id` (optional workflow execution reference)
- `status`
- `input`
- `output`
- `error`
- `token_usage`
- `duration_ms`
- `created_at`

All tenant-owned tables are RLS protected with `tenant_id` policies.

## Versioning Model

- Each Agent has a mutable draft version.
- `POST /agents/{id}/publish` marks the current draft as immutable `published`.
- Publish creates a new draft copied from the published version.
- Existing workflow runs can reference a specific `agent_version_number` to avoid accidental behavior drift.

## Execution Flow

1. Resolve agent by tenant + `agent_id`.
2. Resolve requested version or current published version.
3. Validate input against `input_schema` (simple required-field enforcement).
4. Execute selected model provider through provider abstraction.
5. Validate output against `output_schema`.
6. Persist `AgentExecution` with status, output/error, duration, and token usage.

## Workflow Integration

`ai_agent` node now supports:

- Direct prompt mode (`system_prompt` + `user_prompt`)
- Managed mode (`agent_id` + optional `agent_version_number`)

Managed mode invokes the shared Agent execution service and returns:

- `response`
- `model`
- `provider`
- `agent_execution_id`
- `agent_id`
- `agent_version_id`

This avoids duplicate model-invocation logic in workflow executors.

## RBAC Permissions

- `agent:create`
- `agent:read`
- `agent:update`
- `agent:delete`
- `agent:publish`
- `agent:test`
- `agent:execute`

These are seeded into owner/admin/member/viewer role templates according to least-privilege intent.

## API Endpoints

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

## Testing Notes

- Provider execution is unit/integration tested with mocks.
- Live OpenAI provider validation requires environment credentials and was not assumed when unavailable.
- Workflow integration test validates `ai_agent` managed-mode invocation end-to-end using mocked provider output.
