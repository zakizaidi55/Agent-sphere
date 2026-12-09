"""Shared types for the workflow execution engine.

`WorkflowExecutionState` is the typed, LangGraph-compatible state object
threaded through every node in a compiled graph. It is intentionally
small and JSON-serializable (no ORM objects) so it stays decoupled from
persistence concerns -- node executors only read/return plain data.
"""

from typing import Any, TypedDict


class WorkflowExecutionState(TypedDict, total=False):
    #: The `input_data` the execution was started with.
    input: dict[str, Any]
    #: Accumulated per-node outputs, keyed by node id.
    node_outputs: dict[str, Any]
    #: The id of the node most recently executed.
    current_node: str | None
    #: `WorkflowExecution.id` (string form) -- useful for executors that
    #: need to correlate side effects with this run.
    execution_id: str
    #: The verified tenant id (string form) this execution belongs to.
    tenant_id: str
    #: The verified user id (string form) that started this execution.
    user_id: str
    #: Populated by `output` node(s) as the graph runs; this is what gets
    #: persisted to `WorkflowExecution.output_data` on completion.
    final_output: dict[str, Any]
    #: Execution attempt number (retry_count); scopes approval requests.
    attempt: int
    #: Set if a node executor raised; LangGraph execution stops as soon
    #: as an exception propagates, so this is mostly informational.
    error: str | None


def new_execution_state(
    *,
    input_data: dict[str, Any],
    execution_id: str,
    tenant_id: str,
    user_id: str,
    attempt: int = 0,
) -> WorkflowExecutionState:
    return WorkflowExecutionState(
        input=input_data,
        node_outputs={},
        current_node=None,
        execution_id=execution_id,
        tenant_id=tenant_id,
        user_id=user_id,
        final_output={},
        error=None,
        attempt=attempt,
    )
