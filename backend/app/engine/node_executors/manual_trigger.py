"""Manual trigger executor.

The simplest node: it just initializes the graph with the input data the
execution was started with. Its "output" is the raw input, so downstream
nodes can reference `node_outputs.<trigger_id>` the same way they'd
reference any other node's output.
"""

from typing import Any

from app.engine.node_executors.base import NodeExecutionContext
from app.engine.registry import register
from app.engine.state import WorkflowExecutionState
from app.schemas.workflow import WorkflowNodeDefinition


@register("manual_trigger")
async def execute_manual_trigger(
    state: WorkflowExecutionState,
    node: WorkflowNodeDefinition,
    context: NodeExecutionContext,
) -> dict[str, Any]:
    return dict(state.get("input") or {})
