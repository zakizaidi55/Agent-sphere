"""Persistent LangGraph checkpointer (Milestone 11).

`PostgresCheckpointSaver` reuses LangGraph's `InMemorySaver` for all
checkpoint semantics (versions, pending writes, history, delta channels)
and adds write-through persistence to the tenant-scoped
`workflow_checkpoints*` tables, plus `load()` to rebuild a thread from the
database. It writes through the *engine's own session/transaction*, so a
pause is atomic: the checkpoint, the approval request and the execution's
`waiting_approval` status commit together, and nothing is held open while
a human thinks (the worker finishes the attempt and releases everything).

Thread id == str(execution id); one saver instance per execution attempt,
so memory is bounded by a single run's checkpoints.
"""

from __future__ import annotations

import asyncio
import uuid
from typing import Any

from langgraph.checkpoint.memory import InMemorySaver
from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.approval import (
    WorkflowCheckpoint,
    WorkflowCheckpointBlob,
    WorkflowCheckpointWrite,
)


class PostgresCheckpointSaver(InMemorySaver):
    def __init__(self, session: AsyncSession, tenant_id: uuid.UUID, execution_id: uuid.UUID) -> None:
        super().__init__()
        self._session = session
        self._tenant_id = tenant_id
        self._execution_id = execution_id
        self._thread = str(execution_id)
        # Parallel graph branches may checkpoint concurrently; a single
        # AsyncSession must never be used by two coroutines at once.
        self._lock = asyncio.Lock()

    # ---- loading ----

    async def load(self) -> bool:
        """Rebuild this thread's in-memory view from the database.
        Returns True if any checkpoint exists."""
        async with self._lock:
            ex = self._execution_id
            cps = (
                await self._session.execute(
                    select(WorkflowCheckpoint).where(WorkflowCheckpoint.execution_id == ex)
                )
            ).scalars().all()
            for cp in cps:
                self.storage[self._thread][cp.checkpoint_ns][cp.checkpoint_id] = (
                    (cp.checkpoint_type, cp.checkpoint),
                    (cp.metadata_type, cp.metadata_blob),
                    cp.parent_checkpoint_id,
                )
            blobs = (
                await self._session.execute(
                    select(WorkflowCheckpointBlob).where(WorkflowCheckpointBlob.execution_id == ex)
                )
            ).scalars().all()
            for b in blobs:
                self.blobs[(self._thread, b.checkpoint_ns, b.channel, b.version)] = (b.type, b.data)
            writes = (
                await self._session.execute(
                    select(WorkflowCheckpointWrite).where(WorkflowCheckpointWrite.execution_id == ex)
                )
            ).scalars().all()
            for w in writes:
                self.writes[(self._thread, w.checkpoint_ns, w.checkpoint_id)][(w.task_id, w.idx)] = (
                    w.task_id,
                    w.channel,
                    (w.type, w.data),
                    w.task_path,
                )
            return bool(cps)

    # ---- write-through ----

    async def aput(self, config, checkpoint, metadata, new_versions):
        result = self.put(config, checkpoint, metadata, new_versions)
        ns = config["configurable"].get("checkpoint_ns", "")
        stored = self.storage[self._thread][ns][checkpoint["id"]]
        async with self._lock:
            for channel, version in new_versions.items():
                btype, bdata = self.blobs[(self._thread, ns, channel, version)]
                await self._session.execute(
                    pg_insert(WorkflowCheckpointBlob)
                    .values(
                        tenant_id=self._tenant_id,
                        execution_id=self._execution_id,
                        checkpoint_ns=ns,
                        channel=channel,
                        version=str(version),
                        type=btype,
                        data=bdata,
                    )
                    .on_conflict_do_nothing()
                )
            (ctype, cdata), (mtype, mdata), parent = stored
            await self._session.execute(
                pg_insert(WorkflowCheckpoint)
                .values(
                    tenant_id=self._tenant_id,
                    execution_id=self._execution_id,
                    checkpoint_ns=ns,
                    checkpoint_id=checkpoint["id"],
                    parent_checkpoint_id=parent,
                    checkpoint_type=ctype,
                    checkpoint=cdata,
                    metadata_type=mtype,
                    metadata_blob=mdata,
                )
                .on_conflict_do_nothing()
            )
        return result

    async def aput_writes(self, config, writes, task_id, task_path: str = "") -> None:
        self.put_writes(config, writes, task_id, task_path)
        ns = config["configurable"].get("checkpoint_ns", "")
        cid = config["configurable"]["checkpoint_id"]
        stored: dict[Any, Any] = self.writes.get((self._thread, ns, cid), {})
        async with self._lock:
            for (tid, idx), (_t, channel, (wtype, wdata), path) in stored.items():
                if tid != task_id:
                    continue
                stmt = pg_insert(WorkflowCheckpointWrite).values(
                    tenant_id=self._tenant_id,
                    execution_id=self._execution_id,
                    checkpoint_ns=ns,
                    checkpoint_id=cid,
                    task_id=tid,
                    idx=idx,
                    channel=channel,
                    type=wtype,
                    data=wdata,
                    task_path=path or "",
                )
                await self._session.execute(
                    stmt.on_conflict_do_update(
                        index_elements=["execution_id", "checkpoint_ns", "checkpoint_id", "task_id", "idx"],
                        set_={"channel": channel, "type": wtype, "data": wdata},
                    )
                )

    async def adelete_thread(self, thread_id: str | None = None) -> None:
        await delete_checkpoints(self._session, self._execution_id)
        self.storage.clear()
        self.blobs.clear()
        self.writes.clear()


async def delete_checkpoints(session: AsyncSession, execution_id: uuid.UUID) -> None:
    for model in (WorkflowCheckpointWrite, WorkflowCheckpointBlob, WorkflowCheckpoint):
        await session.execute(delete(model).where(model.execution_id == execution_id))
