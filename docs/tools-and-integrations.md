# Milestone 12 — Tools & Integrations Platform

Status: implemented locally. **Nothing is deployed; production deployment is still PENDING.**
Read [§ What is genuinely implemented vs. needs credentials](#what-is-genuinely-implemented-vs-needs-credentials) before relying on any integration.

## 1. Audit (done before coding)

| Area | Found | Decision |
|---|---|---|
| Tool registry | none. `agent_tools.tool_id` was an unused UUID placeholder | new `app/tools` registry; `agent_tools` gets a string `tool_key` (migration `c5e6f7a8b9c0`) |
| Agent execution | `services/agent_execution.execute_agent` made one provider call, no tool calling | add a bounded tool-calling loop **inside** it (`agent_tool_loop`); no second engine. Managed `ai_agent` nodes reuse it unchanged |
| Credentials | only M10's webhook-secret Fernet helper | general `core/crypto.py` + `integration_connections` table |
| Approvals (M11) | node-level `interrupt()` + `approval_requests` | tool calls reuse the same request / decision / resume path |
| Monitoring (M9) | `execution_events` | tool lifecycle events recorded there + `tool_executions` ledger |
| RBAC / RLS | `require_permission`, forced RLS | new permissions; new tables get forced RLS |

## 2. Architecture

```
LLM ──proposes──▶ tool call (name + JSON args)
                     │
        agent_tool_loop  (messages persisted per step)
                     │
        tool_runtime.execute_tool_call
          1 registry lookup + availability
          2 tool enabled on THIS agent version?        (never trust the model)
          3 JSON-schema validation of arguments        (values never echoed back)
          4 invoking user's permissions re-checked     (tool:execute + tool's own)
          5 read-only vs read/write; per-run and per-tenant limits
          6 approval policy → bound to hash(tool, args, connection)
          7 connection authorisation (tenant, provider, status, ownership)
          8 execute: timeout, retries (read-only tools only)
          9 sanitised history + M9 events
                     │
        tools/providers/*  ──▶  tools/net.SafeHttpClient (SSRF-safe)
```

* **Registry** (`app/tools/registry.py`): `ToolSpec` carries key, name, description, category,
  version, input schema (JSON Schema 2020-12), optional output schema, risk (`read|write|destructive`,
  optionally dynamic per call, e.g. HTTP verb), required permissions, timeout, retry policy,
  per-agent settings schema, approval policy hook, availability. `register_tool` validates the key
  format and schemas; discovery via `list_tools`, `GET /tools`, `GET /tools/{key}`.
  Adding a tool = one module that calls `register_tool` (see the developer guide below); the agent
  engine is untouched.
* **Agent loop** (`services/agent_tool_loop.py`): binds the agent's enabled tools to the chat model
  (`bind_tools`), executes proposed calls through the runtime, feeds results back wrapped as
  `{"status":"ok","untrusted_external_content": …}`, repeats until the model answers. Bounded by
  `maxToolCalls` (agent config, hard cap 25), per-tool `limits.maxCalls`, and
  `TOOL_LOOP_MAX_SECONDS`. The transcript is stored on `agent_executions.transcript` after every step.
* **Durability / no duplicate side effects**: `tool_executions` has a unique
  `(tenant_id, call_key)` ledger (`call_key = <agent_execution_id>:<step>`). A finished call is never
  re-executed; a write call found in `running` state after a crash is marked `outcome_unknown` and is
  **not** repeated.
* **Provider independence**: handlers only see validated args and a `ToolContext`
  (decrypted credentials for the duration of the call, non-secret connection config, the safe HTTP
  client). They never touch the DB or the LLM.

### Tool developer guide

```python
from app.tools.base import RISK_WRITE, ToolContext, ToolError, ToolSpec
from app.tools.registry import register_tool

async def handler(args: dict, ctx: ToolContext):
    creds = ctx.credentials or {}
    resp = await ctx.http.request("GET", "https://api.example.com/x",
                                  allowed_hosts=["api.example.com"],
                                  auth_headers={"Authorization": f"Bearer {creds['token']}"},
                                  credential_hosts=["api.example.com"], timeout=ctx.timeout_seconds)
    if resp.status >= 400:
        raise ToolError("provider_error", "Example API returned an error", retryable=resp.status >= 500)
    return resp.json()

register_tool(ToolSpec(
    key="example.get_thing", name="Get thing", description="…", category="example", version="1.0.0",
    provider="example",                      # connection provider (add it to services/connections.PROVIDERS)
    input_schema={"type": "object", "additionalProperties": False, "required": ["id"],
                  "properties": {"id": {"type": "string", "maxLength": 64}}},
    handler=handler,
))
```

Rules: always use `ctx.http` (never raw `httpx`/`requests`); raise `ToolError` with a message that is
safe to show to the LLM and store in history; never log `ctx.credentials`; mark side-effecting tools
`risk=RISK_WRITE`; validate path segments (`check_slug`); import the module in
`app/tools/providers/__init__.py`.

## 3. Integrations

| Tool keys | Provider API | Auth |
|---|---|---|
| `http.request` | any public REST API | connection `http`: bearer / basic / API-key header / API-key query / none; **credential only sent to the connection's `allowedHosts`** |
| `github.list_repos`, `get_repo`, `list_issues`, `create_issue`*, `list_pull_requests`, `get_pull_request` | GitHub REST (`api.github.com`) | PAT / fine-grained token, or OAuth app |
| `slack.post_message`*, `list_channels`, `get_channel_info` | Slack Web API | bot token, or OAuth v2 |
| `email.send`* | SMTP (real SMTP delivery, STARTTLS/SSL/none) | SMTP connection |
| `gdrive.list_files`, `get_file`, `read_file` | Google Drive v3 | OAuth (refresh handled) or pasted access token |
| `search.web` | Brave Search API | API key |

\* write tools — blocked unless the agent is granted **read & write** on that tool.

Per-agent restrictions (all enforced server-side): GitHub `allowedRepos`; Slack `allowedChannels`
(IDs; **empty list = nothing allowed**; `@channel/@here/@everyone` blocked); Drive `allowedFolderIds`
(direct parent only); email `allowedRecipientDomains` / `allowedRecipients` / `internalDomains`;
HTTP `allowedHosts` / `allowedMethods` (default GET only).

### What is genuinely implemented vs. needs credentials

* **Verified by real execution in this repository's tests:** SMTP delivery (a real SMTP conversation
  against a local server, including AUTH, `NOOP` health check and the private-network refusal);
  encryption, rotation, revocation; SSRF defences; schema/permission/limit enforcement; the agent
  tool-calling loop; approval pause/resume binding — all against deterministic mocks of the
  providers' HTTP APIs and a scripted chat model.
* **Implemented against the providers' documented APIs but NOT exercised against the live
  providers** (no credentials were available): GitHub, Slack, Google Drive, Brave Search, and every
  OAuth flow (GitHub/Slack/Google). They are covered by mocked-transport tests that assert request
  URLs, headers, bodies and error mapping. **Do not assume they work live until you have run the
  optional live checks below with your own credentials.**
* The generic HTTP tool works against any public API; its safety behaviour is tested, its live use
  needs only a reachable public URL.
* The real OpenAI tool-calling round-trip (`ChatOpenAI.bind_tools`) was not run live (no
  `OPENAI_API_KEY`); the loop is tested with a scripted chat model implementing the same interface.

### Optional live checks (when you have credentials)

```bash
# 1. create a connection in the UI (Tools & integrations → Connections → Connect), then
# 2. click "Test connection" (calls a cheap read-only endpoint: GitHub /user, Slack auth.test,
#    Drive /about, Brave search, SMTP login) — result + timestamp are stored on the connection.
# 3. run a tool directly (admin, goes through the full runtime):
curl -X POST localhost:8000/api/v1/tools/github.list_repos/test \
  -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' \
  -d '{"connectionId":"<id>","arguments":{}}'
```

## 4. Connections & credentials

* Table `integration_connections` (tenant RLS). `owner_user_id` NULL = tenant-wide, otherwise usable
  only by that user (other users get 404, never 403).
* **Encryption** (`app/core/crypto.py`): Fernet via `MultiFernet`. Keys come from
  `INTEGRATION_ENCRYPTION_KEYS` (comma-separated, newest first) — never from source or the DB.
  In development a key is derived from `JWT_SECRET`; outside development a missing key is an error.
  Each ciphertext embeds a binding context (`tenant_id:connection_id`) and refuses to decrypt if
  moved to another row/tenant.
* **Rotation of keys**: prepend a new key, keep the old one, run `re_encrypt` over rows (or simply
  rotate each connection), then drop the old key. **Rotation of a credential**:
  `POST /integrations/{id}/rotate` replaces the secret immediately.
* **Revocation**: `DELETE /integrations/{id}` overwrites the ciphertext with an empty envelope and
  marks it `revoked`; it can never be used again. This does **not** revoke the token at the provider.
* Secrets are never returned (only a `…last4` hint), never logged, never stored in workflow JSON,
  agent prompts, tool arguments or tool history (history stores masked, length-truncated metadata).
  Workflows/agents reference connections **by id**.
* Health: `POST /integrations/{id}/test`; OAuth Google access tokens are refreshed and re-encrypted
  transparently.

### OAuth configuration

Set client credentials in the server environment (never in the frontend):

| Provider | Env vars | Redirect URI to register |
|---|---|---|
| GitHub | `GITHUB_OAUTH_CLIENT_ID`, `GITHUB_OAUTH_CLIENT_SECRET` | `${OAUTH_REDIRECT_BASE_URL}/integrations/oauth/callback` |
| Slack | `SLACK_OAUTH_CLIENT_ID`, `SLACK_OAUTH_CLIENT_SECRET` | same |
| Google | `GOOGLE_OAUTH_CLIENT_ID`, `GOOGLE_OAUTH_CLIENT_SECRET` | same |

Flow: `POST /integrations/oauth/start` → provider consent → provider redirects the browser to the
frontend callback page → it POSTs `code` + signed `state` to `POST /integrations/oauth/callback`
(authenticated). `state` is HMAC-signed, expires (`OAUTH_STATE_TTL_SECONDS`) and is bound to tenant +
user. Requested access is `read` (least privilege) or `write`. Note: GitHub OAuth apps cannot grant
read-only access to *private* repos — use a fine-grained PAT for that. Without client credentials the
API answers `501 … not configured` and the UI says so.

## 5. Agent & workflow integration

* Agent versions store tools in `agent_tools` (`tool_key`, `permissions` = `["read"]`/`["read","write"]`,
  `configuration` = `{connectionId, settings, approval, limits, enabled}`). Saving validates tool
  existence, settings, connection ownership/provider, and that granting **write** needs `tool:manage`.
* The workflow builder shows (read-only) the tools of the selected managed agent; the node can only
  ever use what its agent version enables. **Frontend configuration is never trusted**: every call is
  re-authorised by the backend (§2 steps 2–7).
* `GET /tools`, `GET /tools/{key}`; `POST /tools/{key}/test` (needs `tool:manage`; approval-gated
  actions are denied there because there is no workflow to pause).
* `GET /tool-executions` (+ `/{id}`), filterable; results/bodies are never returned — only sanitised
  input/output metadata.

## 6. Human approval for sensitive actions

Per tool, `approval.mode`: `never` | `always` | `policy` (default: `policy` for write tools, `never`
for reads). `policy` asks the tool: email → any recipient outside `internalDomains` (empty = all
external); destructive tools always. Pausing reuses M11:

1. the agent loop persists the transcript, creates an approval request whose context carries
   `toolKey`, masked `arguments`, `argumentsHash`, reason, and calls `interrupt()`;
2. the worker is released (no transaction or timer is held);
3. on approve, the same execution resumes; the loop reloads the transcript (the LLM is **not**
   re-asked), recomputes `hash(tool, args, connection)` and refuses (`arguments_changed`) if it
   differs from what was approved, re-validates permissions and the connection, then executes once;
4. on reject / expiry / cancel the call is never executed and the model is told so.

Approver roles/users, quorum, due time come from `approval.{approverRoles,assigneeUserIds,
requiredApprovals,timeoutHours}`; expiry always rejects; self-approval is off by default for tool
calls. Limitation: a `running` transcript is left behind if the workflow is cancelled while paused
(it is inert; cleared on the next run of that node).

## 7. Security

* **SSRF** (`app/tools/net.py`): http/https only; no embedded credentials; ports 80/443 only;
  hostnames resolved by us and *every* address must be globally routable — loopback, RFC1918,
  link-local (cloud metadata `169.254.169.254`), CGNAT, multicast, reserved, IPv4-mapped and NAT64/6to4
  forms are blocked; IP literals are checked directly (no resolver trust); `localhost`, `*.internal`,
  `*.local`, metadata hostnames refused; **DNS pinning** (connection goes to the validated IP with the
  original Host/SNI, so rebinding between check and connect is impossible); redirects are followed
  manually (max 3), re-validated every hop, credentials dropped when the origin changes; header
  names/values validated (CR/LF/NUL, hop-by-hop, `Host`, `Authorization`, `Cookie` smuggling blocked);
  responses streamed with a hard byte cap; timeouts everywhere. SMTP hosts get the same IP checks
  (connect to the pinned IP, verify TLS against the hostname).
  `TOOL_HTTP_ALLOW_PRIVATE_NETWORKS` exists for local dev/tests only and is ignored unless
  `ENVIRONMENT` is `development`/`test`.
* **Prompt injection**: tool output is untrusted. It is wrapped as `untrusted_external_content`,
  size-limited, the system prompt instructs the model not to follow instructions in results, and —
  the real protection — the model cannot do anything the agent's configuration does not already allow
  (tool enablement, read/write, allow-lists, approval, limits). This reduces, it does not eliminate,
  injection risk.
* **No** shell, Python, or filesystem tools exist; the LLM never executes code.
* Cross-tenant: connections/tool executions are RLS-protected and every lookup also filters by tenant.
* Excessive use: per-run call cap, per-tenant per-minute rate limit (Redis, memory fallback),
  per-tool timeouts, response caps.

## 8. Local development (Podman)

```bash
podman-compose -f podman-compose.yml up -d     # Postgres + Redis (unchanged)
cd backend && source .venv/bin/activate
alembic upgrade head                            # includes c5e6f7a8b9c0
python -m app.db.seed                           # adds tool:* / integration:* permissions
uvicorn app.main:app --reload --port 8000
arq app.worker.WorkerSettings                   # required for workflows / approval resume
# optional: export INTEGRATION_ENCRYPTION_KEYS=$(python -c "from app.core.crypto import generate_key;print(generate_key())")
```

Existing databases **must** re-run `python -m app.db.seed` for the new permissions.

## 9. API summary

| Method & path | Permission |
|---|---|
| `GET /tools`, `GET /tools/{key}` | `tool:read` |
| `POST /tools/{key}/test` | `tool:manage` |
| `GET /tool-executions`, `/{id}` | `tool:read` |
| `GET /integrations/providers`, `GET /integrations`, `GET /integrations/{id}` | `integration:read` |
| `POST /integrations`, `/{id}/rotate`, `/{id}/test`, `DELETE /{id}`, `/oauth/start`, `/oauth/callback` | `integration:manage` |

Roles: owner/admin get everything; member gets `tool:read`, `tool:execute`, `integration:read`;
viewer gets `tool:read`.

## 10. Known limitations

See the tracker for the maintained list: live provider calls unverified (see §3), Drive folder
restriction is direct-parent only, revocation is local, a Google refresh token is required for
long-lived Drive access, SMTP only (no SendGrid/SES API), no per-user connection sharing UI, tool
approval cannot be re-assigned after creation, parallel tool calls run sequentially.
