"""Compiles a validated `WorkflowDefinition` into an executable LangGraph
`CompiledStateGraph`. Has no dependency on React Flow or the database --
callers (the execution service) inject persistence via callbacks.
"""

from collections import defaultdict
from collections.abc import Awaitable, Callable
from typing import Any

from langgraph.errors import GraphBubbleUp
from langgraph.graph import END, START, StateGraph
from sqlalchemy.ext.asyncio import AsyncSession

from app.engine.node_executors.base import NodeExecutionContext, NodeExecutionError
from app.engine.registry import get_executor
from app.engine.validation import TRIGGER_DECLARATION_NODE_TYPES
from app.engine.state import WorkflowExecutionState
from app.schemas.workflow import WorkflowDefinition, WorkflowNodeDefinition

NodeStartCallback = Callable[[str, str, dict[str, Any]], Awaitable[None]]
NodeCompleteCallback = Callable[[str, dict[str, Any] | None, str | None], Awaitable[None]]
NodeWaitCallback = Callable[[str], Awaitable[None]]


def _build_adjacency(
    definition: WorkflowDefinition,
) -> tuple[dict[str, list[tuple[str, str | None]]], dict[str, list[str]]]:
    outgoing: dict[str, list[tuple[str, str | None]]] = defaultdict(list)
    incoming: dict[str, list[str]] = defaultdict(list)
    for edge in definition.edges:
        outgoing[edge.source].append((edge.target, edge.sourceHandle))
        incoming[edge.target].append(edge.source)
    return outgoing, incoming


def _make_node_runner(
    node: WorkflowNodeDefinition,
    predecessors: list[str],
    tenant_id: str,
    execution_id: str,
    on_node_start: NodeStartCallback | None,
    on_node_complete: NodeCompleteCallback | None,
    db_session: AsyncSession | None,
    on_node_wait: NodeWaitCallback | None = None,
) -> Callable[[WorkflowExecutionState], Awaitable[dict[str, Any]]]:
    executor = get_executor(node.type)
    context = NodeExecutionContext(
        tenant_id=tenant_id,
        execution_id=execution_id,
        predecessors=predecessors,
        db_session=db_session,
    )

    async def _run(state: WorkflowExecutionState) -> dict[str, Any]:
        if on_node_start:
            await on_node_start(node.id, node.type, dict(state.get("input") or {}))

        try:
            result = await executor(state, node, context)
        except GraphBubbleUp:
            # interrupt(): the node is paused, not failed. LangGraph control
            # flow must propagate untouched (never wrapped as a node error).
            if on_node_wait:
                await on_node_wait(node.id)
            raise
        except NodeExecutionError as exc:
            if on_node_complete:
                await on_node_complete(node.id, None, str(exc))
            raise
        except Exception as exc:  # pragma: no cover - defensive
            message = f"Unexpected error in node '{node.id}': {exc}"
            if on_node_complete:
                await on_node_complete(node.id, None, message)
            raise NodeExecutionError(message) from exc

        if on_node_complete:
            await on_node_complete(node.id, result, None)

        node_outputs = {**(state.get("node_outputs") or {}), node.id: result}
        update: dict[str, Any] = {"node_outputs": node_outputs, "current_node": node.id}
        if node.type == "output":
            update["final_output"] = {**(state.get("final_output") or {}), **result}
        return update

    return _run


def _make_condition_router(
    node_id: str, path_map: dict[str, str]
) -> Callable[[WorkflowExecutionState], str]:
    def _router(state: WorkflowExecutionState) -> str:
        node_output = (state.get("node_outputs") or {}).get(node_id, {})
        branch = "true" if node_output.get("result") else "false"
        if branch not in path_map:
            raise NodeExecutionError(
                f"condition node '{node_id}' chose branch '{branch}' but no "
                "outgoing edge has that sourceHandle"
            )
        return branch

    return _router


def _make_approval_router(
    node_id: str, path_map: dict[str, str]
) -> Callable[[WorkflowExecutionState], str]:
    def _router(state: WorkflowExecutionState) -> str:
        output = (state.get("node_outputs") or {}).get(node_id, {})
        # approved -> "approved"; rejected / expired -> "rejected" path.
        branch = "approved" if output.get("decision") == "approved" else "rejected"
        if branch not in path_map:
            raise NodeExecutionError(
                f"human_approval node '{node_id}' resolved to '{branch}' but no "
                "outgoing edge has that sourceHandle"
            )
        return branch

    return _router


def compile_workflow(
    definition: WorkflowDefinition,
    *,
    tenant_id: str,
    execution_id: str,
    db_session: AsyncSession | None = None,
    on_node_start: NodeStartCallback | None = None,
    on_node_complete: NodeCompleteCallback | None = None,
    on_node_wait: NodeWaitCallback | None = None,
    checkpointer: Any | None = None,
):
    """Build and compile a LangGraph `StateGraph` for `definition`.

    Assumes `definition` has already passed
    `app.engine.validation.validate_workflow_definition(..., require_executable=True)`.
    """
    outgoing, incoming = _build_adjacency(definition)
    graph: StateGraph = StateGraph(WorkflowExecutionState)

    trigger_node = next(n for n in definition.nodes if n.type == "manual_trigger")
    # schedule/webhook trigger nodes are declarations, not graph nodes.
    graph_nodes = [n for n in definition.nodes if n.type not in TRIGGER_DECLARATION_NODE_TYPES]

    for node in graph_nodes:
        runner = _make_node_runner(
            node,
            predecessors=incoming.get(node.id, []),
            tenant_id=tenant_id,
            execution_id=execution_id,
            db_session=db_session,
            on_node_start=on_node_start,
            on_node_complete=on_node_complete,
            on_node_wait=on_node_wait,
        )
        graph.add_node(node.id, runner)

    graph.add_edge(START, trigger_node.id)

    for node in graph_nodes:
        targets = outgoing.get(node.id, [])
        if not targets:
            graph.add_edge(node.id, END)
            continue

        if node.type in ("condition", "human_approval"):
            path_map = {handle: target for target, handle in targets if handle}
            router = (
                _make_approval_router(node.id, path_map)
                if node.type == "human_approval"
                else _make_condition_router(node.id, path_map)
            )
            graph.add_conditional_edges(node.id, router, path_map)
        else:
            for target, _handle in targets:
                graph.add_edge(node.id, target)

    return graph.compile(checkpointer=checkpointer)
