"""Notification pipeline (Milestone 11).

State changes write a `notification_outbox` row in the same transaction.
A worker cron job (`process_outbox`) resolves recipients and creates
in-app `notifications` (idempotent per outbox row + user), then hands each
to the registered channels. Only the in-app channel exists: there is no
email integration in this codebase and none is faked — add a channel by
implementing `NotificationChannel` and appending it to `CHANNELS`.
"""

from __future__ import annotations

import logging
import uuid
from datetime import UTC, datetime
from typing import Any, Protocol

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.database import AdminSessionLocal
from app.models.approval import ApprovalRequest, Notification, NotificationOutbox
from app.models.identity import (
    Membership,
    MembershipStatus,
    Permission,
    Role,
    RolePermission,
)
from app.services.trigger_dispatch import set_tenant_context

LOGGER = logging.getLogger("agentsphere.notifications")

TITLES = {
    "approval_requested": "Approval requested: {title}",
    "approval_decided": "Approved: {title}",
    "approval_rejected": "Rejected: {title}",
    "approval_expiring": "Approval expiring soon: {title}",
    "approval_expired": "Approval expired: {title}",
    "approval_cancelled": "Approval cancelled: {title}",
}
# Who hears about it: approvers (to act) vs. requester + approvers (outcome).
APPROVER_EVENTS = {"approval_requested", "approval_expiring"}


class NotificationChannel(Protocol):
    name: str

    async def deliver(self, session: AsyncSession, notification: Notification) -> None: ...


class InAppChannel:
    """In-app delivery *is* the persisted `notifications` row."""

    name = "in_app"

    async def deliver(self, session: AsyncSession, notification: Notification) -> None:
        return None


CHANNELS: list[NotificationChannel] = [InAppChannel()]


async def _members_with_roles(session: AsyncSession, tenant_id: uuid.UUID, roles: list[str]) -> set[uuid.UUID]:
    rows = await session.execute(
        select(Membership.user_id)
        .join(Role, Role.id == Membership.role_id)
        .where(
            Membership.tenant_id == tenant_id,
            Membership.status == MembershipStatus.active,
            Role.name.in_(roles),
        )
    )
    return {r[0] for r in rows}


async def _members_with_permission(session: AsyncSession, tenant_id: uuid.UUID, permission: str) -> set[uuid.UUID]:
    rows = await session.execute(
        select(Membership.user_id)
        .join(RolePermission, RolePermission.role_id == Membership.role_id)
        .join(Permission, Permission.id == RolePermission.permission_id)
        .where(
            Membership.tenant_id == tenant_id,
            Membership.status == MembershipStatus.active,
            Permission.name == permission,
        )
    )
    return {r[0] for r in rows}


async def resolve_recipients(
    session: AsyncSession, approval: ApprovalRequest, event_type: str, payload: dict[str, Any]
) -> set[uuid.UUID]:
    users = {uuid.UUID(u) for u in approval.assigned_user_ids or []}
    roles = [r for r in approval.assigned_roles or []]
    if event_type in APPROVER_EVENTS:
        recipients = set(users)
        if roles:
            recipients |= await _members_with_roles(session, approval.tenant_id, roles)
        if not users and not roles:
            recipients |= await _members_with_permission(session, approval.tenant_id, "approval:decide")
        return recipients
    recipients = set(users)
    if approval.requested_by:
        recipients.add(approval.requested_by)
    decider = payload.get("decided_by")
    if decider:
        recipients.discard(uuid.UUID(decider))
    return recipients


async def process_outbox(*, session_factory=None) -> int:
    settings = get_settings()
    factory = session_factory or AdminSessionLocal
    processed = 0
    seen: set[uuid.UUID] = set()  # a failing row is retried on the next run, not in a hot loop
    for _ in range(settings.notification_batch_size):
        async with factory() as session:
            row = (
                await session.execute(
                    select(NotificationOutbox)
                    .where(
                        NotificationOutbox.processed_at.is_(None),
                        NotificationOutbox.id.not_in(seen) if seen else True,
                    )
                    .order_by(NotificationOutbox.created_at)
                    .limit(1)
                    .with_for_update(skip_locked=True)
                )
            ).scalar_one_or_none()
            if row is None:
                break
            seen.add(row.id)
            await set_tenant_context(session, row.tenant_id)
            try:
                async with session.begin_nested():
                    await _fan_out(session, row)
                row.processed_at = datetime.now(UTC)
            except Exception as exc:  # noqa: BLE001
                row.attempts += 1
                row.last_error = f"{type(exc).__name__}: {exc}"[:500]
                if row.attempts >= settings.notification_max_attempts:
                    row.processed_at = datetime.now(UTC)  # give up; error stays recorded
                LOGGER.warning("notification outbox %s failed: %s", row.id, row.last_error)
            await session.commit()
            processed += 1
    return processed


async def _fan_out(session: AsyncSession, row: NotificationOutbox) -> None:
    approval = None
    if row.approval_id:
        approval = (
            await session.execute(select(ApprovalRequest).where(ApprovalRequest.id == row.approval_id))
        ).scalar_one_or_none()
    if approval is None:
        return
    recipients = await resolve_recipients(session, approval, row.event_type, row.payload or {})
    title = TITLES.get(row.event_type, "Approval update: {title}").format(
        title=(row.payload or {}).get("title", approval.title)
    )
    body = approval.decision_comment if row.event_type != "approval_requested" else approval.description
    for user_id in recipients:
        created = (
            await session.execute(
                pg_insert(Notification)
                .values(
                    id=uuid.uuid4(),
                    tenant_id=row.tenant_id,
                    user_id=user_id,
                    outbox_id=row.id,
                    type=row.event_type,
                    title=title[:255],
                    body=(body or None),
                    link=f"/approvals/{approval.id}",
                    data={"approval_id": str(approval.id), "execution_id": str(approval.execution_id)},
                )
                .on_conflict_do_nothing(constraint="uq_notification_outbox_user")
                .returning(Notification.id)
            )
        ).scalar_one_or_none()
        if created is None:
            continue
        notification = (
            await session.execute(select(Notification).where(Notification.id == created))
        ).scalar_one()
        for channel in CHANNELS:
            await channel.deliver(session, notification)
