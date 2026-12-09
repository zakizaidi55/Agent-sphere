# Milestone 15 — Complete Frontend Experience

## 1. Audit (before coding)

Stack in use: React 19 + TypeScript + Vite, Tailwind, small shadcn-style `components/ui`, React Router, TanStack Query, React Hook Form + Zod (agent form), React Flow (builder), Zustand-style editor store, Vitest, Playwright.

| Area | State before M15 | Gap |
|---|---|---|
| Layout / navigation | **none** — every page is a standalone `p-8` container; navigation was a row of buttons on the workflow list page | app shell, sidebar, top bar, breadcrumbs, mobile nav, permission-aware sections |
| Auth | dev-token auto session only; no login/register UI, no logout, 401 handling = re-mint dev token | login/register, route protection, refresh-token rotation, logout, expired-session handling (keeping the dev session for local work) |
| Dashboard | none | real-data dashboard |
| Feedback | per-page inline messages; no toasts | toast system + global mutation error handling; skeletons |
| Agents | list, create (tools/KB editors), detail (rename, versions list, test, executions) | search/filter, **edit config → new version**, duplicate, archive, confirmed delete |
| Workflows | list (create only), builder (versions, restore, publish, run, validate) | search/filter, rename, duplicate, archive, confirmed delete |
| Executions | history (filters, search, pagination), live SSE, detail (timeline, cancel, retry, tokens) | reached via shell nav; breadcrumbs |
| Automation / Approvals / Knowledge / Tools / Workspace / Usage / Plans | implemented in M10–M14 | reachable only through ad-hoc buttons; Audit Logs, Team and Settings are sub-tabs of one page; Tool Registry/Integrations share one page |
| Permissions in UI | roles known only per-page | a single permission source for nav + page affordances (`GET /workspace` now returns the caller's permission names; the backend remains the authority) |

## 2. Plan
1. Backend: expose `permissions` (and user) on `GET /workspace`; test.
2. Foundations: auth store + login/register + `RequireAuth` + refresh/401 handling; toast + skeleton primitives; QueryClient mutation/error policy.
3. App shell: sidebar sections per spec, top bar (breadcrumbs, workspace switcher, notifications, profile menu), mobile drawer, permission-filtered nav, route table via layout route.
4. Dashboard from existing APIs (executions overview, agents, workflows, approvals, triggers, knowledge, usage, audit).
5. Split workspace admin into Team / Audit Logs / Settings routes; Tool Registry vs Integrations via tabs; remove ad-hoc nav rows.
6. Agents (search/filter/edit/versions/duplicate/archive/delete) and Workflows (search/filter/rename/duplicate/archive/delete).
7. Tests (Vitest + Playwright incl. real login and a mobile viewport), docs, tracker.

---

# Implementation record

Status: implemented locally. **Nothing is deployed; production deployment is still PENDING.**

## Architecture

```
src/
  main.tsx               QueryClient (lib/query-client) + router; dev-token bootstrap only when allowed
  App.tsx                route table: public (/login, /register) · RequireAuth (/onboarding) · WorkspaceGate · AppShell · pages
  app/                   RequireAuth, WorkspaceGate, nav.ts (single nav definition), breadcrumbs.ts, usePermissions, session
  components/
    shell/AppShell       sidebar (md+), mobile drawer, top bar (breadcrumbs, workspace switcher, notifications, account menu)
    ui/                  button, card, dialog, input, select, badge, skeleton, toaster … (shadcn-style primitives)
    workspace/           WorkspaceSwitcher, QuotaBanner, UsageChart
  features/<module>/     api.ts (TanStack Query hooks, one per backend resource), helpers, module components
  pages/                 route-level screens (thin: compose feature hooks + components)
  lib/                   api-client (axios + session/refresh/tenant hint/quota publishing), query-client, toast, quota-events
```

### Session, workspace context and permissions
* **One Axios client** (`lib/api-client`) attaches the bearer token and the active-workspace hint (`X-Tenant-Id`, always re-verified by the backend).
  A `401` triggers a single-flight refresh-token rotation and one retry; if refresh fails the session is cleared and `RequireAuth` redirects to
  `/login?next=…` (only same-app paths are honoured — no open redirect). Logout revokes the refresh token server-side and clears local state.
* **Local development**: the dev-token session keeps working until a real login/logout happens (`agentsphere_no_dev_session` flag), and the login page offers
  "Use local development session" only in Vite dev builds. Production builds never mint dev tokens.
* **WorkspaceGate** guarantees a valid active workspace before any scoped page mounts (none → `/onboarding`; stale id → first membership).
* **Permissions in the UI are presentation only**: `GET /workspace` returns the caller's permission names; `nav.ts` and page affordances use them to hide what a
  role cannot use. Every API call is still authorised by the backend (tests exist for both layers).
* **Quota/plan rejections** (402/423 with structured bodies) are published by the client and shown by one `QuotaBanner`; they are not toasted as errors.

### Navigation (`app/nav.ts`)
Overview: Dashboard · AI Workforce: Agents, Workflows, Workflow Builder (opens the create-workflow dialog), Executions · Automation: Triggers & Schedules, Approvals ·
Knowledge & Tools: Knowledge Bases, Integrations, Tool Registry · Workspace: Team Members, Usage & Billing (+ Plans), Audit Logs, Settings. Each entry names the permission
required to *see* it. Breadcrumbs derive from the URL. Below `md` the sidebar becomes a drawer (also holds the workspace switcher). The workflow canvas route is full-bleed.

### Data and feedback conventions
* All server state via TanStack Query; one hook per resource in `features/*/api.ts`; mutations invalidate the affected keys. `createQueryClient()` sets the policy:
  no retry on 4xx, one retry on 5xx/network, no refetch on focus; failed mutations show an error toast; `meta.success` produces a success toast.
* Forms use React Hook Form + Zod (login, register, onboarding, agent create/edit); simple dialogs use controlled inputs with explicit validation messages.
* Destructive actions always use a confirmation dialog (workflow/agent delete, member removal, ownership transfer, workspace deactivate/delete — the last two require typing the name).
* Loading → `Skeleton`; empty → explanatory text with a next step; error → inline `role="alert"` (per tile on the dashboard, so one failing module never blanks the page).
* Secrets are never rendered (credential inputs are `type=password`; the API never returns them; run payloads are additionally masked client-side).

### Pages added/changed in this milestone
Dashboard (real counts from agents, workflows, execution overview, approvals, triggers, knowledge, usage, audit; date range 24h/7d/30d; tiles deep-link with filters) ·
Login · Register · Onboarding · Settings · Team Members · Audit Logs · Integrations vs Tool Registry (same page, different initial tab) ·
Agent list (search/status filter, edit, duplicate, archive/restore, delete) · Agent edit (**saves a new draft version**; published versions stay immutable) ·
Workflow list (search/filter, rename, duplicate, archive/restore, confirmed delete) · Execution detail (error details, duration, tokens/cost only when reported, masked input/output
inspector gated by `workflow:execute`, per-node data, related tool calls/agents/approvals). Existing M10–M14 screens now live inside the shell.

### Backend additions needed by the UI
`GET /workspace` → `permissions`, `user`; `POST /workflows/{id}/archive|unarchive`; fix: deleting a workflow that has executions no longer returns 500.

## API integration summary
| UI area | Endpoints |
|---|---|
| Auth/session | `/auth/login`, `/auth/register`, `/auth/refresh`, `/auth/logout`, `/organizations` (+`/switch`), `GET /workspace` |
| Dashboard | `/agents`, `/workflows`, `/executions/overview`, `/approvals`, `/triggers`, `/knowledge-bases`, `/usage/summary`, `/workspace/audit-logs` |
| Agents | `/agents` CRUD, `/agents/{id}/versions`, `/publish`, `/test`, `/executions` |
| Workflows | `/workflows` CRUD, `/definition`, `/validate`, `/publish`, `/versions`, `/restore`, `/archive`, `/execute` |
| Executions | `/executions/history|overview|stream (SSE)|{id}|{id}/events|cancel|retry`, `/tool-executions` |
| Automation/Approvals | `/triggers…`, `/approvals…`, `/notifications` |
| Knowledge/Tools | `/knowledge-bases…`, `/tools`, `/integrations…`, `/tool-executions` |
| Workspace | `/workspace…`, `/organizations/{id}/members…`, `/usage…`, `/plans`, `/subscription` |

## UI conventions
Use `Button` variants (`default` primary, `outline` secondary, `destructive`), `Badge` variants for status (`success|warning|destructive|secondary|outline`), `Card` for grouped
content, `Dialog` for modals (focus is not trapped by the primitive — keep dialogs short), icons from `lucide-react`, `aria-label` on icon-only buttons, `role="progressbar"` with
`aria-valuenow` on meters, `role="alert"` for errors and `role="status"` for confirmations. Pages are `mx-auto max-w-* p-4 md:p-8` inside the shell's scroll area.

## User journeys (covered by Playwright)
1. Sign-up → onboarding → empty dashboard → sign out → protected-route redirect → bad credentials → sign in → return to the page you were headed to.
2. Dashboard → every sidebar module (breadcrumb + active state) → tile deep links → 404 page; mobile drawer.
3. Agent: create → edit (new version) → duplicate → archive filter → confirmed delete.
4. Workflow: create → build in the canvas (shell-embedded) → save/publish/run; list: duplicate → archive/restore → delete.
5. Existing journeys from M10–M14: automation triggers, approvals, knowledge bases, integrations/tools, usage/plans/workspace settings.

## Local development
```bash
podman-compose -f podman-compose.yml up -d
cd backend && alembic upgrade head && python -m app.db.seed && uvicorn app.main:app --port 8000 &
arq app.worker.WorkerSettings &       # needed for executions, approvals, document processing
cd ../frontend && npm install && npm run dev        # http://localhost:5173 (proxies /api to :8000; dev session or /login)
npx vitest run && npx tsc -b && npm run build && npx playwright test
```

## Known limitations
* Permission checks in the UI are cosmetic by design; a stale permission list (role changed in another tab) is refreshed on the next workspace fetch.
* "Workflow Builder" in the sidebar opens the create dialog (the builder itself is per-workflow). There is no separate cross-workflow canvas.
* Workflow archive/duplicate act on the *draft*; duplicating does not copy triggers or run history.
* Run payload masking is key-name based plus the backend's masking; arbitrary secrets inside free-text values are not detected.
* `Dialog` does not trap focus or close on Escape (pre-existing primitive); toasts are not persisted; no dark-mode work was done.
* Real-time updates exist for executions (SSE) and notifications/approvals polling; other lists refresh on mutation or reload.
* No i18n; dates use the browser locale.
