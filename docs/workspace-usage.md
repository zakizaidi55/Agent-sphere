# Milestone 14 — SaaS Workspace & Usage Management

## 1. Audit (before coding)

**Workspace = tenant.** The existing `tenants` table *is* the workspace; no second concept is introduced.

| Area | Already exists (reused) | Missing (this milestone) |
|---|---|---|
| Organizations | create (creator → `owner`), list, get, switch (`/organizations`), `X-Tenant-Id` hint re-verified against an active `Membership` on every request | settings update, deactivate/delete lifecycle, enforcement of tenant `status`, plan/usage in workspace view |
| Membership | invite, accept, role change, suspend/activate, remove (`/memberships`), owner-only owner invites | list/revoke/extend invitations, reject invitation, ownership transfer, member activity view, member-count limits |
| RBAC | permission catalog + owner/admin/member/viewer roles, `require_permission` | new permissions only (`workspace:*`, `billing:*`, `usage:read`, `audit:read`) — no second permission system |
| Audit | `audit_logs` (RLS), `record_audit_event` | action coverage for new operations; protect rows from tampering (`UPDATE/DELETE` revoked from the app role); read API |
| Usage | per-execution `token_usage` (M9 monitoring), `tool_executions`, KB document rows | central metering, idempotent events, rollups, cost estimation rules, reservations, quotas |
| Workers | ARQ worker + cron (M8–M13) | concurrency slots (leases) acquired/released by the worker, stale-lease sweeper |
| Frontend | no workspace/usage/plan UI, no tenant switcher, no global API error handling | workspace settings/members, usage dashboard, plans, quota banner |

## 2. Plan

**Database** (`e7a8b9c0d1e2`): `plans` (central, global), `workspace_subscriptions` (history; one current row per tenant; billing-provider columns reserved, unused),
`usage_events` (idempotent ledger), `usage_rollups` (day/month counters updated in the same transaction as the event), `quota_reservations`
(monthly reservations + concurrency leases, with expiry). RLS on all tenant tables; `audit_logs` UPDATE/DELETE revoked from the app role.
**Services** (`app/billing/`): `plans` (defaults + resolution + overrides), `usage` (record/aggregate/estimate), `quota` (check/reserve/commit/release/expire, per-tenant advisory locks).
**Integrations**: agents, workflows, knowledge bases, documents/storage, members/invitations, integrations (count + provider feature), workflow executions (API reserve → worker commit),
concurrency slots (worker), agent executions, LLM tokens, embedding tokens, tool calls, KB processing.
**APIs**: `/workspace` (settings, lifecycle, transfer, activity, invitations, audit), `/usage`, `/plans`, `/subscription`, platform-admin plan/subscription management.
**Frontend**: Workspace page (details, switcher, members, invitations, danger zone), Usage dashboard, Plans page, global quota banner.
**Security**: tenant resolution unchanged (membership-verified); every query tenant-scoped + RLS; plan changes owner-only + platform admin; counters only written by server code.
**Tests**: unit (usage, rollups, idempotency, plan resolution, quota, reservations, expiry, concurrency, thresholds, plan changes), integration (API + workers), isolation, frontend.

---

# Implementation record

Status: implemented locally. **Nothing is deployed; production deployment is still PENDING.** No payment provider exists; nothing in this milestone
processes, simulates or displays payments, invoices or billing history.

## 3. Workspace & membership

* A **workspace is a tenant**. `X-Tenant-Id` is only a hint: `get_tenant_context` re-verifies an *active* membership on every request
  (400 missing/invalid, 403 not a member), so changing an id in a request grants nothing. `POST /organizations/{id}/switch` re-verifies and audits;
  the frontend stores the chosen id and sends it as the hint (`WorkspaceSwitcher`).
* Tenant `status`: `active` | `suspended` (= *deactivated*, owner-reversible) | `archived` (= *deleted*, soft). A non-active workspace answers **423**
  `workspace_inactive` to everything except `/workspace`, `/organizations`, `/usage`, `/plans`, `/subscription`, `/auth` (so owners can see the state and
  reactivate, and anyone can still read usage/plan). Workers and every metered operation refuse new work for non-active workspaces. Deactivate/delete need
  `workspace:delete` (owner) **and** typing the exact workspace name. Permanent purge is deliberately not exposed (operator task).
* **Reused** (Milestone 4/4.1, `/organizations/{id}/members…`): invite, accept, role change, suspend/reactivate, remove, last-owner protection, owner-only owner invites.
  **Added**: `PATCH /workspace`, `/workspace/{deactivate,reactivate}`, `DELETE /workspace`, `POST /workspace/transfer-ownership` (owner → active member; old owner becomes admin;
  row-locked), invitation list/revoke/extend (`/workspace/invitations…`, extending an expired one re-checks the seat limit), `POST /invitations/reject` (invitee declines; new
  `declined` status), `GET /workspace/members/{id}/activity`, `GET /workspace/audit-logs`.
* **Permissions** (added to the existing catalog, no second system): `workspace:read` (all roles), `workspace:manage` (owner, admin), `workspace:delete` + `workspace:transfer` + `billing:manage`
  (owner), `usage:read` (owner, admin, member), `audit:read` (owner, admin), `platform:manage_plans` (platform_admin only). Re-run `python -m app.db.seed` on existing databases.

## 4. Plans and subscriptions

* `plans` (global, central): `limits` JSON (null = unlimited), `features` (`providers` allow-list), `warning_thresholds` (default 80/90). Edited by platform
  administrators only (`PUT /admin/plans/{key}`; the app DB role has **no write privilege** on `plans`). `DEFAULT_PLANS` only seeds *missing* rows.
* Default tiers — **Free** (3 members, 3 agents, 5 workflows, 1 KB, 25 docs, 50 MB, 100 workflow/agent executions, 100k LLM tokens, 200k embedding tokens, 200 tool calls,
  1 concurrent, providers `http`, `brave_search`), **Starter**, **Professional**, **Enterprise** (unlimited except 50 concurrent). Placeholders, not commercial offers; no prices exist.
* `workspace_subscriptions`: history with exactly one `is_current` row per workspace (partial unique index), `status`, `effective_at/ends_at`, `limit_overrides` (platform-admin, audited),
  `changed_by/change_reason`, and **reserved, unused** `billing_provider / provider_customer_id / provider_subscription_id` columns for a future payment integration.
* Resolution (`billing/plans.resolve_plan`): current subscription → plan limits ⊕ overrides; `canceled`/expired ⇒ Free; **no subscription row ⇒ `LEGACY_DEFAULT_PLAN` (enterprise)**;
  the migration grandfathers every existing workspace onto Enterprise so nothing that exists becomes over-limit; new workspaces get `DEFAULT_PLAN_KEY` (free).
* Changes: `PUT /subscription` (owner, only while `PLAN_SELF_SERVICE` is true — the default until a billing provider exists — otherwise platform administrators use
  `PUT /admin/workspaces/{id}/subscription`). **Downgrades are refused** (409 `downgrade_blocked`, with per-resource details) while a static resource (members, agents, workflows,
  KBs, documents, storage, integrations) exceeds the target limit — nothing is ever deleted automatically; monthly overages are reported as warnings and simply block new work until the
  month resets. Every change is audited (`subscription.upgraded|downgraded`).
* Future billing integration points: a provider webhook handler would call `subscriptions.change_plan(...)`/set `status` and fill the provider columns; `plan_self_service` flips to false.

## 5. Usage metering

`usage_events` is an append-only ledger; `billing/usage.record_usage` is the only writer. Properties:
* **Idempotent**: `UNIQUE (tenant_id, idempotency_key)` + `INSERT … ON CONFLICT DO NOTHING`; the day and month rollups (`usage_rollups`) are upserted **only when the event row was inserted, in the same
  transaction** — a retried/duplicated operation can neither double count nor desynchronise the counters.
* Each event: tenant, resource type, quantity, unit, `source` (`provider` = reported by the provider, `estimated` = chars÷4 only when nothing was reported, `measured` = counted by AgentSphere),
  timestamp, resource/execution ids, user, non-sensitive metadata (keys containing prompt/content/text/body/secret/password/api_key/credential are dropped), cost.
* **Cost** is stored only when pricing is configured (`OPENAI_*_COST_PER_1K_TOKENS`, `EMBEDDING_COST_PER_1K_TOKENS`) and is always labelled `estimated`; otherwise `null`. Provider-reported cost is not available from any current provider and is never fabricated.
* Aggregation: `GET /usage/series?period=day|month`, `/usage/events` (history), `/usage/summary` (limits, remaining, levels, source split, warnings).

### Metering rules (what counts)

| Resource | Counted when | Key | Not counted |
|---|---|---|---|
| `workflow_executions` | a worker **starts** it (reserved at API acceptance) | `wfexec:{id}` | rejected by quota, cancelled/failed-to-enqueue before start, worker retries of the same execution, resumes after approval |
| `agent_executions` | model work begins | `agentexec:{agent_execution}` | rejected by quota; resumes of a paused run |
| `llm_input/output_tokens` | after the model call, from provider usage (else labelled estimate) | `commit:llm:{agent_execution}:…` / `inline:{exec}:{node}:{attempt}` | calls that fail before the provider answers (reservation released; nothing invented) |
| `embedding_tokens` | document embedding (once per revision) and each retrieval query | `kbemb:{doc}:{rev}` / `embq:{uuid}` | reused embeddings, failed batches |
| `tool_calls` | immediately before the provider call | `toolcall:{tool_execution}` | validation/permission/approval denials, internal retry attempts |
| `kb_documents_processed` | worker claims a document revision | `kbproc:{doc}:{rev}` | retries of the same revision |
| `storage_bytes_delta` | upload (+) / delete (−) | `docadd:{id}` / `docdel:{id}` | (informational; the limit uses the live table sum) |
| `concurrent_executions` | lease while a worker runs an execution | `slot:{execution}` | — |

## 6. Quota enforcement

Centralised in `billing/quota.py`; modules never keep their own counters.
* **Hard limits** are checked server-side **before** work starts, inside the caller's transaction, under `pg_advisory_xact_lock(tenant, resource)` — concurrent requests for the last unit serialise
  (tests: 10 parallel creates ⇒ exactly the limit; same for monthly consumption and concurrency slots; verified live with 8 parallel API creates).
* **Static** resources: live `COUNT/SUM` over the owning tables right before the insert (cannot drift). **Monthly**: `rollup + active reservations + requested ≤ limit`. **Leases**: reservation rows with a TTL.
* **Reservation → reconciliation**: `reserve()` (idempotent per key) holds capacity; `commit_reservation()` records the *actual* usage (idempotent; still meters real work if the reservation had expired);
  `release_reservation()` frees it when the operation fails/cancels before consuming. Used for workflow executions (API → worker) and LLM tokens (`max_tokens` reserved → actual provider tokens).
* **Stale reservations never block**: counting ignores `expires_at < now()` immediately; cron `quota_maintenance_job` (every minute) marks them `expired`. Leases: TTL = execution timeout + 120 s, released in `finally`.
* **Workers**: a worker acquires a concurrency slot before running; no slot ⇒ the job is *deferred* (`Retry`, not a failure; the execution stays `queued`). Paused-for-approval executions release their slot.
  Workspace non-active ⇒ the execution fails with an explicit message.
* **Errors** are policy outcomes, not technical failures: HTTP **402** `quota_exceeded` `{code, message, resource, current, limit, requested, reserved, suggestedAction}`; **402** `plan_feature_unavailable`
  (e.g. an integration not in the plan); **423** `workspace_inactive`. Violations are audited (`quota.violation`). Warnings: 80%/90% (plan-configurable) fire once per resource/month/threshold
  (`usage.warning` audit + `usage_warnings` row) and the summary exposes `ok|warning|critical|exceeded`.
* Policy: completed executions, usage, plan and settings stay readable when a limit is hit; only *new consuming work* is blocked.
* Enforced at: agent create (`agents`), workflow create (`workflows`), KB create (`knowledge_bases`), upload (`documents`, `storage_bytes`), integration create (`integrations` + plan provider list, re-checked
  when a tool runs), invitation create / member reactivate / extend expired invitation (`members`), execution create + worker start (`workflow_executions`, `concurrent_executions`), agent run
  (`agent_executions`, `llm_tokens`, and every extra tool-loop model turn), tool runtime (`tool_calls`), KB worker (`kb_documents_processed`, `embedding_tokens`), retrieval (`embedding_tokens`), scheduled/webhook triggers (rejected runs are recorded as failed trigger runs).

## 7. Frontend

`/workspace` (overview/settings, members & invitations, activity, danger zone), `/usage` (meters with progress bars, remaining, reserved, warnings, trends, token source split, cost, history),
`/plans` (comparison, history, confirmed plan change, explicit "no payment processing" notice), `WorkspaceSwitcher`, and a global `QuotaBanner` fed by the API client that explains any 402/423.
All values come from the APIs above; role-based controls mirror (never replace) backend checks.

## 8. Audit

`workspace.updated|deactivated|reactivated|archived|ownership_transferred`, `membership.invited|accepted|role_changed|status_changed|removed|invitation_revoked|invitation_extended|invitation_declined`,
`subscription.upgraded|downgraded`, `quota.configuration_changed`, `plan.definition_changed`, `quota.violation`, `usage.warning`. Metadata is non-sensitive (no tokens/secrets).
**`UPDATE`/`DELETE` on `audit_logs` are revoked from the application DB role** (append-only for the app; tested), and reads are tenant-scoped (`audit:read`).

## 9. Security notes

Tenant resolution unchanged and verified per request; all new tables have forced RLS (`workspace_subscriptions`, `usage_events`, `usage_rollups`, `quota_reservations`, `usage_warnings`) — tested for the app role
including forged inserts; counters have no write API; quantities/resource names validated; `plans` read-only for the app role; platform operations need `platform:manage_plans` and run on an explicit admin session.

## 10. Local development & tests

```bash
cd backend && alembic upgrade head && python -m app.db.seed      # plans + permissions
pytest tests/test_billing_core.py tests/test_workspace_api.py tests/test_usage_quota_integration.py
cd ../frontend && npx vitest run && npx playwright test e2e/workspace.spec.ts
# try limits locally: new workspaces start on Free; as a platform operator
#   update workspace_subscriptions set limit_overrides='{"agents": 1}' where tenant_id='…' and is_current;
```
Env: `DEFAULT_PLAN_KEY`, `LEGACY_DEFAULT_PLAN`, `PLAN_SELF_SERVICE`, `QUOTA_RESERVATION_TTL_SECONDS`, `QUOTA_LEASE_TTL_SECONDS`, `QUOTA_SLOT_RETRY_SECONDS`, `EMBEDDING_COST_PER_1K_TOKENS`.

## 11. Known limitations / decisions

* No payments/invoices/proration (by design). Plan *prices* do not exist; Enterprise is described as "custom".
* A quota rejection during a scheduled/webhook trigger counts as a failed trigger run (and consecutive failures can auto-pause the trigger, as for any failure).
* The tool-loop reserves `max_tokens` per agent run and re-checks remaining allowance before each extra model turn; a single long multi-turn run can overshoot the monthly token limit by the final turns' usage (the overshoot is metered, new work is then blocked).
* Token counts for providers that report none are `estimated` (chars ÷ 4) and count toward the limit.
* Usage rollups are monthly in UTC; there is no timezone-aware billing period and no rollover.
* Only the `members` seat count includes pending invitations; suspended members hold no seat.
* In-app warnings only (banner/summary/audit); no email or push notification exists in the platform.
* Platform-admin plan/override endpoints exist and are tested, but there is no admin UI.
* Workspace "delete" is a soft archive; data purge is not implemented.
