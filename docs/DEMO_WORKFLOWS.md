# Demo Workflows

This document describes three local demo workflows created for AgentSphere using existing node types, execution APIs, and worker runtime. No deployment steps are included.

## Scope and constraints

- Webhook trigger is intentionally excluded.
- AI nodes use the configured runtime provider (`LLM_PROVIDER=ollama` in local validation).
- API request nodes use a real integration connection (`provider=http`) and real HTTP responses.
- Human approval pauses execution and resumes only after approve/reject.
- Workflows are saved and published through existing workflow APIs, so they appear in listing/editing/execution views.

## Provisioning script

- Script: `backend/scripts/create_demo_workflows.py`
- Behavior:
  - idempotently reuses or creates integration connection `Demo HTTP Integration`
  - idempotently reuses workflows by name and refreshes draft definitions
  - publishes the updated workflows
  - executes all required runtime scenarios and asserts expected status transitions

## Workflow 1: HR Offer Approval

- Name: `Demo Workflow - HR Offer Approval`
- Workflow ID: `56d54bbf-6a68-433c-9938-4e1cd4132aff`
- Nodes:
  - `manual_trigger`
  - `ai_agent`
  - `human_approval`
  - `output` (approved branch)
  - `output` (rejected branch)
- Branching:
  - `human_approval` uses `approved` and `rejected` source handles.
- Validation executed:
  - approve path: pauses at `waiting_approval`, resumes on approve, finishes `completed`
  - reject path: pauses at `waiting_approval`, resumes on reject, finishes `completed`

## Workflow 2: Customer Support Triage

- Name: `Demo Workflow - Customer Support Triage`
- Workflow ID: `f9af0dd6-489b-493a-b1c8-f0e4d51ada6c`
- Nodes:
  - `manual_trigger`
  - `schedule_trigger` (declaration only, not webhook)
  - `api_request`
  - `transform_data`
  - `ai_agent`
  - `output`
- Runtime details:
  - API node calls `https://postman-echo.com/post` through the real integration connection
  - transform node shapes context for the AI summary prompt
  - AI node runs against configured provider (`ollama`, model `llama3.2:1b` during local validation)
- Validation executed:
  - success path completes with status `completed`

## Workflow 3: Integration Failure Path

- Name: `Demo Workflow - Integration Failure Path`
- Workflow ID: `9cadd479-2425-4342-8b2c-7ee892270d59`
- Nodes:
  - `manual_trigger`
  - `delay`
  - `api_request`
  - `output` (intentionally unreachable)
- Runtime details:
  - API node calls `https://httpbin.org/status/503` through real integration
  - non-2xx response causes execution failure through normal error handling
- Validation executed:
  - failure scenario ends with status `failed`

## Validation run evidence

Command run:

```bash
cd backend
LLM_PROVIDER=ollama OPENAI_API_KEY='' OLLAMA_BASE_URL=http://localhost:11434/v1 OLLAMA_DEFAULT_MODEL=llama3.2:1b .venv/bin/python scripts/create_demo_workflows.py
```

Observed result:

- `All demo workflow scenarios passed.`
- Execution IDs:
  - HR approve: `7ba2b093-8552-4b45-80e9-37017d28ff31`
  - HR reject: `913a4ea7-5add-4e45-9355-4898d01ba251`
  - Support success: `c27aab8e-ad08-4dee-a93e-0f8fcdc96465`
  - Failure expected: `9958e09b-b06a-403b-8b7d-f3fcc6fa81f7`

## Deployment status

- No deployment performed.
- Production deployment remains pending.
