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
