"""Human approval executor (Milestone 11).

Uses LangGraph's ``interrupt()``: on first entry the node persists an
approval request (idempotently) and the graph pauses at a persisted
checkpoint; on resume LangGraph re-enters this node and ``interrupt()``
returns the decision. The only code that runs before ``interrupt()`` is the
idempotent request lookup/creation, so resuming never repeats side effects.

Output: ``{decision: approved|rejected|expired, approval_id, comment,
decided_by, decided_at}``. The compiler routes ``approved`` along the
``approved`` edge and everything else along ``rejected``.
"""

from typing import Any

from langgraph.types import interrupt

from app.engine.node_executors.base import NodeExecutionContext, NodeExecutionError
from app.engine.registry import register
from app.engine.state import WorkflowExecutionState
from app.schemas.workflow import WorkflowNodeDefinition
import uuid


@register("human_approval")
async def execute_human_approval(
    state: WorkflowExecutionState,
    node: WorkflowNodeDefinition,
    context: NodeExecutionContext,
) -> dict[str, Any]:
    # Lazy: the service imports engine modules (circular otherwise).
    from app.services.approval_service import create_approval_request, get_request_for_node

    db = context.db_session
    if db is None:
        raise NodeExecutionError("human_approval requires a database session")
    attempt = int(state.get("attempt") or 0)
    request = await get_request_for_node(db, uuid.UUID(context.execution_id), node.id, attempt)
    if request is None:
        request = await create_approval_request(db, state=state, node=node)

    decision = interrupt({"approval_id": str(request.id), "node_id": node.id})

    if not isinstance(decision, dict) or "decision" not in decision:
        raise NodeExecutionError("Invalid approval resume payload")
    return dict(decision)
