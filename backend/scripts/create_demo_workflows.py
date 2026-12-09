#!/usr/bin/env python3
"""Create and validate three demo workflows for AgentSphere.

This script is idempotent for workflow/integration creation by name:
- reuses an existing connection named "Demo HTTP Integration"
- reuses existing workflows by exact name and refreshes their draft definitions
- publishes workflows after draft updates

It also validates runtime behavior:
1) human approval pause + approve resume
2) human approval pause + reject resume
3) successful API/transform/AI execution
4) failure path from a real API 503 response

Usage:
  python scripts/create_demo_workflows.py

Environment variables:
  AGENTSPHERE_BASE_URL   default: http://localhost:8000
  AGENTSPHERE_DEV_EMAIL  default: dev@agentsphere.local
  AGENTSPHERE_TENANT_SLUG default: dev-tenant
"""

from __future__ import annotations

import json
import os
import sys
import time
from typing import Any

import httpx

BASE_URL = os.getenv("AGENTSPHERE_BASE_URL", "http://localhost:8000").rstrip("/")
DEV_EMAIL = os.getenv("AGENTSPHERE_DEV_EMAIL", "dev@agentsphere.local")
TENANT_SLUG = os.getenv("AGENTSPHERE_TENANT_SLUG", "dev-tenant")

WORKFLOW_HR = "Demo Workflow - HR Offer Approval"
WORKFLOW_SUPPORT = "Demo Workflow - Customer Support Triage"
WORKFLOW_FAILURE = "Demo Workflow - Integration Failure Path"
CONNECTION_NAME = "Demo HTTP Integration"


class ApiError(RuntimeError):
    pass


class Client:
    def __init__(self) -> None:
        self.http = httpx.Client(timeout=30.0)
        self.token: str | None = None
        self.tenant_id: str | None = None
        self.user_id: str | None = None

    def close(self) -> None:
        self.http.close()

    def _headers(self, *, require_tenant: bool = True) -> dict[str, str]:
        if not self.token:
            raise ApiError("Client access token is not initialized")
        headers = {
            "Authorization": f"Bearer {self.token}",
            "Content-Type": "application/json",
        }
        if self.tenant_id:
            headers["X-Tenant-Id"] = self.tenant_id
        elif require_tenant:
            raise ApiError("Client tenant context is not initialized")
        return headers

    def _request(self, method: str, path: str, *, payload: dict[str, Any] | None = None,
                 params: dict[str, Any] | None = None, auth: bool = True,
                 require_tenant: bool = True) -> Any:
        url = f"{BASE_URL}{path}"
        headers = self._headers(require_tenant=require_tenant) if auth else {"Content-Type": "application/json"}
        response = self.http.request(method, url, json=payload, params=params, headers=headers)
        if response.status_code >= 400:
            detail = response.text
            raise ApiError(f"{method} {path} failed ({response.status_code}): {detail}")
        if not response.content:
            return None
        return response.json()

    def login_dev(self) -> None:
        token_payload = self._request(
            "POST",
            "/api/v1/auth/dev-token",
            payload={"email": DEV_EMAIL, "tenant_slug": TENANT_SLUG},
            auth=False,
        )
        self.token = token_payload["access_token"]

        me = self._request("GET", "/api/v1/auth/me", require_tenant=False)
        memberships = me.get("memberships") or []
        if not memberships:
            raise ApiError("Authenticated user has no memberships")
        self.tenant_id = memberships[0]["tenantId"]
        self.user_id = me["user"]["id"]

    def ensure_http_connection(self) -> str:
        rows = self._request("GET", "/api/v1/integrations")["items"]
        for row in rows:
            if row.get("name") == CONNECTION_NAME and row.get("status") != "revoked":
                return row["id"]

        created = self._request(
            "POST",
            "/api/v1/integrations",
            payload={
                "provider": "http",
                "name": CONNECTION_NAME,
                "authType": "none",
                "credentials": {},
                "config": {"allowedHosts": ["postman-echo.com", "httpbin.org"]},
                "scope": "tenant",
            },
        )
        return created["id"]

    def get_workflow_by_name(self, name: str) -> dict[str, Any] | None:
        rows = self._request("GET", "/api/v1/workflows")
        for row in rows:
            if row.get("name") == name:
                return row
        return None

    def ensure_workflow(self, name: str, description: str, definition: dict[str, Any]) -> str:
        found = self.get_workflow_by_name(name)
        if found is None:
            created = self._request(
                "POST",
                "/api/v1/workflows",
                payload={"name": name, "description": description},
            )
            workflow_id = created["id"]
        else:
            workflow_id = found["id"]

        detail = self._request("GET", f"/api/v1/workflows/{workflow_id}")
        draft_def = detail["draft"]["definition"]
        if draft_def != definition or detail.get("description") != description:
            self._request(
                "PUT",
                f"/api/v1/workflows/{workflow_id}/draft",
                payload={
                    "name": name,
                    "description": description,
                    "definition": definition,
                },
            )

        self._request("POST", f"/api/v1/workflows/{workflow_id}/publish")
        return workflow_id

    def execute_workflow(self, workflow_id: str, input_data: dict[str, Any]) -> str:
        created = self._request(
            "POST",
            f"/api/v1/workflows/{workflow_id}/execute",
            payload={"input_data": input_data},
        )
        return created["id"]

    def get_execution(self, execution_id: str) -> dict[str, Any]:
        return self._request("GET", f"/api/v1/executions/{execution_id}")

    def wait_for_status(self, execution_id: str, wanted: set[str], timeout_s: int = 180) -> dict[str, Any]:
        start = time.time()
        while True:
            detail = self.get_execution(execution_id)
            if detail["status"] in wanted:
                return detail
            if time.time() - start > timeout_s:
                raise ApiError(
                    f"Execution {execution_id} did not reach {sorted(wanted)} within {timeout_s}s; "
                    f"last status={detail['status']}"
                )
            time.sleep(1.0)

    def find_pending_approval(self, execution_id: str) -> dict[str, Any]:
        rows = self._request(
            "GET",
            "/api/v1/approvals",
            params={"scope": "inbox", "status": "pending", "limit": 100, "offset": 0},
        )["items"]
        for row in rows:
            if row.get("executionId") == execution_id:
                return row
        raise ApiError(f"No pending approval found for execution {execution_id}")

    def decide_approval(self, approval_id: str, decision: str, comment: str) -> dict[str, Any]:
        if decision not in {"approve", "reject"}:
            raise ValueError("decision must be 'approve' or 'reject'")
        return self._request(
            "POST",
            f"/api/v1/approvals/{approval_id}/{decision}",
            payload={"comment": comment},
        )


def hr_workflow_definition(user_id: str) -> dict[str, Any]:
    return {
        "schemaVersion": 1,
        "variables": {},
        "nodes": [
            {
                "id": "trigger_manual",
                "type": "manual_trigger",
                "name": "Manual Trigger",
                "position": {"x": 80, "y": 220},
                "config": {},
                "inputMapping": {},
                "outputs": [],
            },
            {
                "id": "ai_review",
                "type": "ai_agent",
                "name": "AI Review",
                "position": {"x": 300, "y": 220},
                "config": {
                    "system_prompt": "You are an HR reviewer. Keep output concise and practical.",
                    "user_prompt": (
                        "Review candidate {{ input.candidateName }} for role {{ input.role }}. "
                        "Use this profile: {{ input.candidateProfile }}. "
                        "Return a short recommendation and top 3 reasons."
                    ),
                },
                "inputMapping": {},
                "outputs": [],
            },
            {
                "id": "approval_gate",
                "type": "human_approval",
                "name": "Human Approval",
                "position": {"x": 530, "y": 220},
                "config": {
                    "title": "Approve offer for {{ input.candidateName }}",
                    "instructions": "Review the AI recommendation before final decision.",
                    "assigneeUserIds": [user_id],
                    "approverRoles": [],
                    "requiredApprovals": 1,
                    "allowSelfApproval": True,
                    "onExpire": "reject",
                    "timeoutHours": 4,
                    "contextFields": [
                        "input.candidateName",
                        "input.role",
                        "node_outputs.ai_review.response",
                    ],
                },
                "inputMapping": {},
                "outputs": [],
            },
            {
                "id": "output_approved",
                "type": "output",
                "name": "Approved Output",
                "position": {"x": 770, "y": 140},
                "config": {
                    "output_key": "review_result",
                    "value": {"decision": "approved", "action": "prepare_offer"},
                },
                "inputMapping": {},
                "outputs": [],
            },
            {
                "id": "output_rejected",
                "type": "output",
                "name": "Rejected Output",
                "position": {"x": 770, "y": 300},
                "config": {
                    "output_key": "review_result",
                    "value": {"decision": "rejected", "action": "send_rejection"},
                },
                "inputMapping": {},
                "outputs": [],
            },
        ],
        "edges": [
            {
                "id": "e1",
                "source": "trigger_manual",
                "target": "ai_review",
                "sourceHandle": None,
                "targetHandle": None,
                "label": None,
            },
            {
                "id": "e2",
                "source": "ai_review",
                "target": "approval_gate",
                "sourceHandle": None,
                "targetHandle": None,
                "label": None,
            },
            {
                "id": "e3",
                "source": "approval_gate",
                "target": "output_approved",
                "sourceHandle": "approved",
                "targetHandle": None,
                "label": "approved",
            },
            {
                "id": "e4",
                "source": "approval_gate",
                "target": "output_rejected",
                "sourceHandle": "rejected",
                "targetHandle": None,
                "label": "rejected",
            },
        ],
    }


def support_workflow_definition(connection_id: str) -> dict[str, Any]:
    return {
        "schemaVersion": 1,
        "variables": {},
        "nodes": [
            {
                "id": "trigger_manual",
                "type": "manual_trigger",
                "name": "Manual Trigger",
                "position": {"x": 80, "y": 220},
                "config": {},
                "inputMapping": {},
                "outputs": [],
            },
            {
                "id": "trigger_schedule",
                "type": "schedule_trigger",
                "name": "Hourly Schedule",
                "position": {"x": 80, "y": 80},
                "config": {
                    "scheduleType": "interval",
                    "intervalSeconds": 3600,
                    "timezone": "UTC",
                    "enabled": True,
                    "inputData": {
                        "customerName": "Acme Corp",
                        "priority": "high",
                        "message": "Scheduled follow-up check",
                    },
                },
                "inputMapping": {},
                "outputs": [],
            },
            {
                "id": "api_triage",
                "type": "api_request",
                "name": "API Request",
                "position": {"x": 300, "y": 220},
                "config": {
                    "connection_id": connection_id,
                    "method": "POST",
                    "url": "https://postman-echo.com/post",
                    "headers": {"Content-Type": "application/json"},
                    "body": {
                        "customer": "{{ input.customerName }}",
                        "priority": "{{ input.priority }}",
                        "message": "{{ input.message }}",
                    },
                    "timeoutMs": 10000,
                },
                "inputMapping": {},
                "outputs": [],
            },
            {
                "id": "transform_context",
                "type": "transform_data",
                "name": "Transform Data",
                "position": {"x": 530, "y": 220},
                "config": {
                    "mode": "template",
                    "expression": (
                        '{"customer":"{{ input.customerName }}",'
                        '"priority":"{{ input.priority }}",'
                        '"apiStatus":"{{ node_outputs.api_triage.status }}"}'
                    ),
                },
                "inputMapping": {},
                "outputs": [],
            },
            {
                "id": "ai_summary",
                "type": "ai_agent",
                "name": "AI Agent",
                "position": {"x": 760, "y": 220},
                "config": {
                    "system_prompt": "You are a support lead producing concise internal summaries.",
                    "user_prompt": (
                            "Create a support triage summary for {{ node_outputs.transform_context.result.customer }}. "
                            "Priority is {{ node_outputs.transform_context.result.priority }} and API status "
                            "is {{ node_outputs.transform_context.result.apiStatus }}. "
                        "Issue text: {{ input.message }}"
                    ),
                },
                "inputMapping": {},
                "outputs": [],
            },
            {
                "id": "output_final",
                "type": "output",
                "name": "Output",
                "position": {"x": 980, "y": 220},
                "config": {"output_key": "support_summary", "source_node_id": "ai_summary"},
                "inputMapping": {},
                "outputs": [],
            },
        ],
        "edges": [
            {"id": "e1", "source": "trigger_manual", "target": "api_triage", "sourceHandle": None,
             "targetHandle": None, "label": None},
            {"id": "e2", "source": "api_triage", "target": "transform_context", "sourceHandle": None,
             "targetHandle": None, "label": None},
            {"id": "e3", "source": "transform_context", "target": "ai_summary", "sourceHandle": None,
             "targetHandle": None, "label": None},
            {"id": "e4", "source": "ai_summary", "target": "output_final", "sourceHandle": None,
             "targetHandle": None, "label": None},
        ],
    }


def failure_workflow_definition(connection_id: str) -> dict[str, Any]:
    return {
        "schemaVersion": 1,
        "variables": {},
        "nodes": [
            {
                "id": "trigger_manual",
                "type": "manual_trigger",
                "name": "Manual Trigger",
                "position": {"x": 80, "y": 220},
                "config": {},
                "inputMapping": {},
                "outputs": [],
            },
            {
                "id": "delay_one_second",
                "type": "delay",
                "name": "Delay",
                "position": {"x": 300, "y": 220},
                "config": {"durationSeconds": 1},
                "inputMapping": {},
                "outputs": [],
            },
            {
                "id": "api_expected_failure",
                "type": "api_request",
                "name": "API Request",
                "position": {"x": 520, "y": 220},
                "config": {
                    "connection_id": connection_id,
                    "method": "GET",
                    "url": "https://httpbin.org/status/503",
                    "timeoutMs": 10000,
                },
                "inputMapping": {},
                "outputs": [],
            },
            {
                "id": "output_unreachable",
                "type": "output",
                "name": "Output",
                "position": {"x": 760, "y": 220},
                "config": {"output_key": "failure_demo", "value": "should_not_run"},
                "inputMapping": {},
                "outputs": [],
            },
        ],
        "edges": [
            {"id": "e1", "source": "trigger_manual", "target": "delay_one_second", "sourceHandle": None,
             "targetHandle": None, "label": None},
            {"id": "e2", "source": "delay_one_second", "target": "api_expected_failure", "sourceHandle": None,
             "targetHandle": None, "label": None},
            {"id": "e3", "source": "api_expected_failure", "target": "output_unreachable", "sourceHandle": None,
             "targetHandle": None, "label": None},
        ],
    }


def assert_status(detail: dict[str, Any], expected: str) -> None:
    actual = detail.get("status")
    if actual != expected:
        raise ApiError(f"Expected status '{expected}', got '{actual}': {json.dumps(detail, default=str)[:800]}")


def main() -> int:
    client = Client()
    try:
        print(f"Using API base URL: {BASE_URL}")
        client.login_dev()
        print(f"Authenticated dev user {DEV_EMAIL}; tenant={client.tenant_id}")

        connection_id = client.ensure_http_connection()
        print(f"Using integration connection: {connection_id}")

        wf_hr = client.ensure_workflow(
            WORKFLOW_HR,
            "Manual HR review with AI recommendation and human approval branch",
            hr_workflow_definition(client.user_id or ""),
        )
        wf_support = client.ensure_workflow(
            WORKFLOW_SUPPORT,
            "Manual and scheduled support triage using API request, transform, and AI summary",
            support_workflow_definition(connection_id),
        )
        wf_failure = client.ensure_workflow(
            WORKFLOW_FAILURE,
            "Failure demo using delay and a real API 503 response",
            failure_workflow_definition(connection_id),
        )

        print("Created/published workflows:")
        print(f"- {WORKFLOW_HR}: {wf_hr}")
        print(f"- {WORKFLOW_SUPPORT}: {wf_support}")
        print(f"- {WORKFLOW_FAILURE}: {wf_failure}")

        print("Running approval workflow (approve path)...")
        exec_hr_approve = client.execute_workflow(
            wf_hr,
            {
                "candidateName": "Ava Patel",
                "role": "Customer Support Lead",
                "candidateProfile": "8 years support operations, strong QA process, team mentorship experience",
            },
        )
        waiting = client.wait_for_status(exec_hr_approve, {"waiting_approval"})
        assert_status(waiting, "waiting_approval")
        approval = client.find_pending_approval(exec_hr_approve)
        client.decide_approval(approval["id"], "approve", "Looks good, proceed")
        completed = client.wait_for_status(exec_hr_approve, {"completed", "failed", "cancelled"})
        assert_status(completed, "completed")

        print("Running approval workflow (reject path)...")
        exec_hr_reject = client.execute_workflow(
            wf_hr,
            {
                "candidateName": "Noah Kim",
                "role": "Customer Support Lead",
                "candidateProfile": "2 years support, limited escalation ownership",
            },
        )
        waiting = client.wait_for_status(exec_hr_reject, {"waiting_approval"})
        assert_status(waiting, "waiting_approval")
        approval = client.find_pending_approval(exec_hr_reject)
        client.decide_approval(approval["id"], "reject", "Not enough role depth")
        completed = client.wait_for_status(exec_hr_reject, {"completed", "failed", "cancelled"})
        assert_status(completed, "completed")

        print("Running support triage workflow (success path)...")
        exec_support = client.execute_workflow(
            wf_support,
            {
                "customerName": "Acme Corp",
                "priority": "high",
                "message": "API responses are timing out for checkout",
            },
        )
        support_detail = client.wait_for_status(exec_support, {"completed", "failed", "cancelled"})
        assert_status(support_detail, "completed")

        print("Running failure workflow (expected failed execution)...")
        exec_failure = client.execute_workflow(
            wf_failure,
            {"requestId": "demo-failure-1"},
        )
        failure_detail = client.wait_for_status(exec_failure, {"failed", "cancelled"}, timeout_s=240)
        assert_status(failure_detail, "failed")

        print("All demo workflow scenarios passed.")
        print("Execution IDs:")
        print(f"- HR approve: {exec_hr_approve}")
        print(f"- HR reject: {exec_hr_reject}")
        print(f"- Support success: {exec_support}")
        print(f"- Failure expected: {exec_failure}")
        return 0
    except ApiError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    finally:
        client.close()


if __name__ == "__main__":
    raise SystemExit(main())
