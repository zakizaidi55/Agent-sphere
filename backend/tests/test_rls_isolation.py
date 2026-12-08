import uuid

import pytest
from sqlalchemy import text

from app.models.identity import Tenant, TenantStatus, User
from app.models.workflow import Workflow, WorkflowStatus

pytestmark = pytest.mark.asyncio


async def _seed_two_tenants_with_workflows(db_session):
    """Uses the admin (superuser, RLS-bypassing) session to set up fixture
    data: two tenants, each owning one workflow."""
    async with db_session() as session:
        tenant_a = Tenant(name="RLS Tenant A", slug=f"rls-a-{uuid.uuid4().hex[:8]}", status=TenantStatus.active)
        tenant_b = Tenant(name="RLS Tenant B", slug=f"rls-b-{uuid.uuid4().hex[:8]}", status=TenantStatus.active)
        user = User(email=f"rls-{uuid.uuid4().hex[:8]}@example.com", password_hash="x", is_active=True)
        session.add_all([tenant_a, tenant_b, user])
        await session.flush()

        workflow_a = Workflow(
            tenant_id=tenant_a.id,
            name="Tenant A Workflow",
            status=WorkflowStatus.draft,
            created_by=user.id,
        )
        workflow_b = Workflow(
            tenant_id=tenant_b.id,
            name="Tenant B Workflow",
            status=WorkflowStatus.draft,
            created_by=user.id,
        )
        session.add_all([workflow_a, workflow_b])
        await session.commit()
        await session.refresh(workflow_a)
        await session.refresh(workflow_b)
        return tenant_a.id, tenant_b.id, workflow_a.id, workflow_b.id


async def _set_tenant_context(session, tenant_id: uuid.UUID) -> None:
    await session.execute(
        text("SELECT set_config('app.current_tenant_id', :tid, true)"),
        {"tid": str(tenant_id)},
    )


async def test_tenant_can_read_own_records(db_session, app_role_sessionmaker):
    tenant_a_id, _tenant_b_id, workflow_a_id, _workflow_b_id = (
        await _seed_two_tenants_with_workflows(db_session)
    )

    async with app_role_sessionmaker() as session:
        await _set_tenant_context(session, tenant_a_id)
        result = await session.execute(
            text("SELECT id FROM workflows WHERE id = :id"), {"id": str(workflow_a_id)}
        )
        assert result.scalar_one_or_none() == workflow_a_id


async def test_tenant_cannot_read_other_tenant_records(db_session, app_role_sessionmaker):
    tenant_a_id, _tenant_b_id, _workflow_a_id, workflow_b_id = (
        await _seed_two_tenants_with_workflows(db_session)
    )

    async with app_role_sessionmaker() as session:
        await _set_tenant_context(session, tenant_a_id)
        result = await session.execute(
            text("SELECT id FROM workflows WHERE id = :id"), {"id": str(workflow_b_id)}
        )
        assert result.scalar_one_or_none() is None


async def test_tenant_cannot_update_other_tenant_records(db_session, app_role_sessionmaker):
    tenant_a_id, _tenant_b_id, _workflow_a_id, workflow_b_id = (
        await _seed_two_tenants_with_workflows(db_session)
    )

    async with app_role_sessionmaker() as session:
        await _set_tenant_context(session, tenant_a_id)
        result = await session.execute(
            text("UPDATE workflows SET name = 'hacked' WHERE id = :id"),
            {"id": str(workflow_b_id)},
        )
        await session.commit()
        assert result.rowcount == 0

    # Confirm (via the admin/superuser session) the row was left untouched.
    async with db_session() as session:
        row = await session.execute(
            text("SELECT name FROM workflows WHERE id = :id"), {"id": str(workflow_b_id)}
        )
        assert row.scalar_one() == "Tenant B Workflow"


async def test_tenant_cannot_delete_other_tenant_records(db_session, app_role_sessionmaker):
    tenant_a_id, _tenant_b_id, _workflow_a_id, workflow_b_id = (
        await _seed_two_tenants_with_workflows(db_session)
    )

    async with app_role_sessionmaker() as session:
        await _set_tenant_context(session, tenant_a_id)
        result = await session.execute(
            text("DELETE FROM workflows WHERE id = :id"), {"id": str(workflow_b_id)}
        )
        await session.commit()
        assert result.rowcount == 0

    async with db_session() as session:
        row = await session.execute(
            text("SELECT id FROM workflows WHERE id = :id"), {"id": str(workflow_b_id)}
        )
        assert row.scalar_one_or_none() == workflow_b_id


async def test_tenant_cannot_enumerate_other_tenant_records(db_session, app_role_sessionmaker):
    tenant_a_id, _tenant_b_id, workflow_a_id, workflow_b_id = (
        await _seed_two_tenants_with_workflows(db_session)
    )

    async with app_role_sessionmaker() as session:
        await _set_tenant_context(session, tenant_a_id)
        result = await session.execute(text("SELECT id FROM workflows"))
        visible_ids = {row[0] for row in result.all()}

    assert workflow_a_id in visible_ids
    assert workflow_b_id not in visible_ids


async def test_tenant_context_does_not_leak_across_pooled_connections(
    db_session, app_role_sessionmaker
):
    """SET LOCAL-equivalent `set_config(..., true)` is transaction-scoped:
    once a session's transaction ends, a different session borrowing the
    same pooled physical connection must not see the previous tenant's
    data."""
    tenant_a_id, tenant_b_id, workflow_a_id, workflow_b_id = (
        await _seed_two_tenants_with_workflows(db_session)
    )

    # First "request": acts as tenant A, then its transaction ends.
    async with app_role_sessionmaker() as session:
        await _set_tenant_context(session, tenant_a_id)
        result = await session.execute(text("SELECT id FROM workflows"))
        assert {row[0] for row in result.all()} == {workflow_a_id}
        await session.commit()

    # Second "request" on a session that may reuse the same pooled
    # connection: with no tenant context set at all, it must see nothing
    # (not tenant A's leftover context, and not tenant B's data either).
    async with app_role_sessionmaker() as session:
        result = await session.execute(text("SELECT id FROM workflows"))
        assert result.all() == []
        await session.rollback()

    # Third "request": acts as tenant B and must only see its own data.
    async with app_role_sessionmaker() as session:
        await _set_tenant_context(session, tenant_b_id)
        result = await session.execute(text("SELECT id FROM workflows"))
        assert {row[0] for row in result.all()} == {workflow_b_id}
