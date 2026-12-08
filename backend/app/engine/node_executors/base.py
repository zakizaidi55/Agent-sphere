"""Base types shared by all node executors.

A node executor is a small, independent async callable with a
consistent interface: given the current execution state and this node's
definition, return the (JSON-serializable) output for *this node only*.
Executors never mutate `state` in place and never talk to the database
directly -- persistence is handled by the compiler/execution service
wrapper around each executor call, so executors stay independent and
easy to add (API Request, Human Approval, Delay, ...) in later
milestones.
"""

from dataclasses import dataclass
from typing import Any, Protocol

from sqlalchemy.ext.asyncio import AsyncSession

from app.engine.state import WorkflowExecutionState
from app.schemas.workflow import WorkflowNodeDefinition


class NodeExecutionError(Exception):
    """Raised by a node executor for any expected failure (missing
    config, provider error, failed condition evaluation, etc). Caught by
    the compiler's node wrapper, recorded on the `NodeExecution` row, and
    re-raised to stop the graph."""


@dataclass(frozen=True)
class NodeExecutionContext:
    """Read-only graph context made available to a node executor, in
    addition to the shared execution state."""

    tenant_id: str
    execution_id: str
    #: Node ids with an edge pointing *into* this node.
    predecessors: list[str]
    #: Request-scoped DB session used by the execution service.
    db_session: AsyncSession | None = None


class NodeExecutor(Protocol):
    async def __call__(
        self,
        state: WorkflowExecutionState,
        node: WorkflowNodeDefinition,
        context: NodeExecutionContext,
    ) -> dict[str, Any]: ...
