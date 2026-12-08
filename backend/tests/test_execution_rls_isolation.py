import uuid

import pytest
from sqlalchemy import text

from app.models.identity import Tenant, TenantStatus, User
from app.models.workflow import (
    ExecutionStatus,
    NodeExecution,
    NodeExecutionStatus,
    Workflow,
    WorkflowExecution,
    WorkflowStatus,
    WorkflowVersion,
)

pytestmark = pytest.mark.asyncio


async def _seed_two_tenants_with_executions(db_session):
    """Uses the admin (superuser, RLS-bypassing) session to set up two
    tenants, each with a published workflow and one completed execution
    (including a node_executions row), for direct RLS verification
    against `workflow_executions`/`node_executions`."""
    async with db_session() as session:
        tenant_a = Tenant(
            name="RLS Exec Tenant A",
            slug=f"rls-exec-a-{uuid.uuid4().hex[:8]}",
            status=TenantStatus.active,
        )
        tenant_b = Tenant(
            name="RLS Exec Tenant B",
            slug=f"rls-exec-b-{uuid.uuid4().hex[:8]}",
            status=TenantStatus.active,
        )
        user = User(
            email=f"rls-exec-{uuid.uuid4().hex[:8]}@example.com",
            password_hash="x",
            is_active=True,
        )
        session.add_all([tenant_a, tenant_b, user])
        await session.flush()

        definition = {"schemaVersion": 1, "nodes": [], "edges": [], "variables": {}}

        executions = {}
        for tenant in (tenant_a, tenant_b):
            workflow = Workflow(
                tenant_id=tenant.id,
                name=f"Workflow for {tenant.name}",
                status=WorkflowStatus.published,
                published_version_number=1,
                created_by=user.id,
            )
            version = WorkflowVersion(
                tenant_id=tenant.id,
                version=1,
                status=WorkflowStatus.published,
                definition=definition,
                created_by=user.id,
            )
            workflow.versions.append(version)
            session.add(workflow)
            await session.flush()

            execution = WorkflowExecution(
                tenant_id=tenant.id,
                workflow_id=workflow.id,
                workflow_version_id=version.id,
                status=ExecutionStatus.completed,
                input_data={},
                output_data={"result": "ok"},
                created_by=user.id,
            )
            session.add(execution)
            await session.flush()

            session.add(
                NodeExecution(
                    tenant_id=tenant.id,
                    execution_id=execution.id,
                    node_id="trigger_1",
                    node_type="manual_trigger",
                    status=NodeExecutionStatus.completed,
                )
            )
            executions[tenant.id] = execution.id

        await session.commit()
        return tenant_a.id, tenant_b.id, executions[tenant_a.id], executions[tenant_b.id]


async def _set_tenant_context(session, tenant_id: uuid.UUID) -> None:
    await session.execute(
        text("SELECT set_config('app.current_tenant_id', :tid, true)"),
        {"tid": str(tenant_id)},
    )


async def test_tenant_cannot_read_other_tenant_execution_via_rls(
    db_session, app_role_sessionmaker
):
    tenant_a_id, _tenant_b_id, execution_a_id, execution_b_id = (
        await _seed_two_tenants_with_executions(db_session)
    )

    async with app_role_sessionmaker() as session:
        await _set_tenant_context(session, tenant_a_id)

        own = await session.execute(
            text("SELECT id FROM workflow_executions WHERE id = :id"),
            {"id": str(execution_a_id)},
        )
        assert own.scalar_one_or_none() == execution_a_id

        other = await session.execute(
            text("SELECT id FROM workflow_executions WHERE id = :id"),
            {"id": str(execution_b_id)},
        )
        assert other.scalar_one_or_none() is None


async def test_tenant_cannot_read_other_tenant_node_executions_via_rls(
    db_session, app_role_sessionmaker
):
    tenant_a_id, _tenant_b_id, execution_a_id, execution_b_id = (
        await _seed_two_tenants_with_executions(db_session)
    )

    async with app_role_sessionmaker() as session:
        await _set_tenant_context(session, tenant_a_id)

        result = await session.execute(text("SELECT execution_id FROM node_executions"))
        visible_execution_ids = {row[0] for row in result.all()}

    assert execution_a_id in visible_execution_ids
    assert execution_b_id not in visible_execution_ids
