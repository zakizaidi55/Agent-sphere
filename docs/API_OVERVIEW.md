# API Overview

This document summarizes public backend endpoints implemented through Milestone 9.

## Authentication

- `POST /api/v1/auth/register`
- `POST /api/v1/auth/login`
- `POST /api/v1/auth/refresh`
- `POST /api/v1/auth/logout`
- `GET /api/v1/auth/me`
- `POST /api/v1/auth/dev-token` (development helper)

## Organizations and Membership

- `POST /api/v1/organizations`
- `GET /api/v1/organizations`
- `GET /api/v1/organizations/{id}`
- `POST /api/v1/organizations/{id}/switch`
- `GET /api/v1/organizations/{id}/members`
- `POST /api/v1/organizations/{id}/members/invitations`
- `PATCH /api/v1/organizations/{id}/members/{membership_id}/role`
- `PATCH /api/v1/organizations/{id}/members/{membership_id}/status`
- `DELETE /api/v1/organizations/{id}/members/{membership_id}`
- `POST /api/v1/invitations/accept`

## Workflows

- `POST /api/v1/workflows`
- `GET /api/v1/workflows`
- `GET /api/v1/workflows/{workflow_id}`
- `PUT /api/v1/workflows/{workflow_id}`
- `PUT /api/v1/workflows/{workflow_id}/draft`
- `PUT /api/v1/workflows/{workflow_id}/definition`
- `DELETE /api/v1/workflows/{workflow_id}`
- `POST /api/v1/workflows/{workflow_id}/validate`
- `POST /api/v1/workflows/{workflow_id}/publish`
- `GET /api/v1/workflows/{workflow_id}/versions`
- `POST /api/v1/workflows/{workflow_id}/versions/{version_number}/restore`
- `POST /api/v1/workflows/{workflow_id}/execute`

## Workflow Executions

- `GET /api/v1/executions`
- `GET /api/v1/executions/overview`
- `GET /api/v1/executions/history`
- `GET /api/v1/executions/stream` (SSE)
- `GET /api/v1/executions/{execution_id}`
- `GET /api/v1/executions/{execution_id}/events`
- `GET /api/v1/executions/{execution_id}/nodes`
- `POST /api/v1/executions/{execution_id}/cancel`
- `POST /api/v1/executions/{execution_id}/retry`

## Triggers and Automation (Milestone 10)

See [triggers-and-automation.md](triggers-and-automation.md).

- `GET|POST /api/v1/triggers`, `GET|PATCH|DELETE /api/v1/triggers/{id}`
- `POST /api/v1/triggers/{id}/{enable|disable|pause|resume}`
- `POST /api/v1/triggers/{id}/rotate-secret`
- `GET /api/v1/triggers/{id}/runs`, `GET /api/v1/triggers/{id}/deliveries`
- `POST /api/v1/triggers/schedule-preview`, `GET /api/v1/triggers/event-types`
- `ANY /api/v1/hooks/{public_id}` (public; secret/signature authenticated)

## Human Approval (Milestone 11)

See [human-approval.md](human-approval.md).

- `GET /api/v1/approvals` (scopes `inbox|assigned|group|history|all`), `GET /api/v1/approvals/{id}`
- `POST /api/v1/approvals/{id}/approve|reject|cancel`, `POST /api/v1/approvals/{id}/comments`
- `GET /api/v1/notifications`, `POST /api/v1/notifications/{id}/read`, `POST /api/v1/notifications/read-all`

## Frontend support endpoints (Milestone 15)
`GET /workspace` now also returns `permissions` (the caller's role permissions, display-only) and `user`. `POST /workflows/{id}/archive|unarchive` (requires `workflow:update`;
archived workflows cannot be executed). Deleting a workflow that already has executions now succeeds (204).

## Workspace, Usage and Plans (Milestone 14)
Details: `docs/workspace-usage.md`. Quota rejections are **402** `{code: quota_exceeded|plan_feature_unavailable, resource, current, limit, requested, suggestedAction}`; inactive workspaces **423** `workspace_inactive`.
- Workspace: `GET|PATCH /workspace`, `POST /workspace/deactivate|reactivate`, `DELETE /workspace` (soft archive), `POST /workspace/transfer-ownership`,
  `GET /workspace/invitations`, `DELETE /workspace/invitations/{id}`, `POST /workspace/invitations/{id}/extend`, `POST /invitations/reject`,
  `GET /workspace/audit-logs`, `GET /workspace/members/{id}/activity`. Members/roles/suspension/removal: existing `/organizations/{id}/members…`.
- Usage (`usage:read`): `GET /usage/summary`, `/usage/series?period=day|month`, `/usage/events`, `/usage/reservations`.
- Plans: `GET /plans`, `GET /subscription`, `PUT /subscription` (owner; self-service only while enabled).
- Platform admin (`platform:manage_plans`): `PUT /admin/plans/{key}`, `PUT /admin/workspaces/{id}/subscription`, `PUT /admin/workspaces/{id}/limit-overrides`, `GET /admin/workspaces/{id}/usage`.

## Knowledge Bases (Milestone 13)
Details: `docs/knowledge-base-rag.md`. Permissions `knowledge:read|write|delete`.
- `GET /knowledge-bases/config` (embedding setup, limits, formats); `POST|GET /knowledge-bases`; `GET|PATCH|DELETE /knowledge-bases/{id}`.
- `POST|GET /knowledge-bases/{id}/documents` (multipart upload, async processing); `GET|DELETE /…/documents/{doc}`;
  `POST /…/documents/{doc}/reprocess`; `GET /…/documents/{doc}/chunks`; `POST /knowledge-bases/{id}/search`.
- Agent versions: `knowledge_bases: [{knowledge_base_id, retrieval_configuration}]`; agent output gains `citations`,
  `unverifiedCitations`, `retrievedSources`, `grounded`, `knowledgeSearched`.

## Tools and Integrations (Milestone 12)
Details: `docs/tools-and-integrations.md`.
- `GET /tools`, `GET /tools/{key}` — tool catalog (`tool:read`); `POST /tools/{key}/test` (`tool:manage`).
- `GET /tool-executions`, `GET /tool-executions/{id}` — sanitised history (`tool:read`).
- `GET /integrations/providers`, `GET /integrations`, `GET /integrations/{id}` (`integration:read`).
- `POST /integrations`, `POST /integrations/{id}/rotate`, `POST /integrations/{id}/test`,
  `DELETE /integrations/{id}`, `POST /integrations/oauth/start|callback` (`integration:manage`). Secrets are never returned.
- Agent versions now take `tools: [{tool_key, permissions: ["read"|"write"], configuration}]` (replaces the unused `tool_id`).

## AI Agent Management (Milestone 7)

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

## Security and Isolation Guarantees

- Every tenant-owned route is authenticated and permission-guarded with RBAC checks.
- Tenant isolation is enforced in application filters and PostgreSQL RLS policies.
- Cross-tenant resource probing returns `404` to avoid existence leaks.
- Provider secrets (for example `OPENAI_API_KEY`) are never returned by API responses.
