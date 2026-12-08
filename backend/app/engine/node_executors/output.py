"""Output executor: extracts a configured value from workflow state and
stores it under `output_key`.

Config:
    output_key (str, required): key under which to store the extracted
        value in the execution's `final_output`.
    value (any, optional): a static literal to store under `output_key`
        instead of reading from an upstream node -- useful for a branch
        of an If/Else that should produce a fixed result (e.g. a literal
        "good boy" / "bad boy" string). Takes precedence over
        `source_node_id` when present.
    source_node_id (str, optional): which upstream node's output to use.
        Ignored if `value` is set. If omitted (and `value` isn't set),
        the node's single graph predecessor is used; if the output node
        has more than one predecessor, `source_node_id` is required to
        disambiguate.
"""

from typing import Any

from app.engine.node_executors.base import NodeExecutionContext, NodeExecutionError
from app.engine.registry import register
from app.engine.state import WorkflowExecutionState
from app.schemas.workflow import WorkflowNodeDefinition


@register("output")
async def execute_output(
    state: WorkflowExecutionState,
    node: WorkflowNodeDefinition,
    context: NodeExecutionContext,
) -> dict[str, Any]:
    config = node.config
    output_key = config.get("output_key")
    if not output_key or not isinstance(output_key, str):
        raise NodeExecutionError(
            "output node config requires a non-empty string 'output_key'"
        )

    if "value" in config:
        return {output_key: config["value"]}

    source_node_id = config.get("source_node_id")
    if not source_node_id:
        if len(context.predecessors) != 1:
            raise NodeExecutionError(
                "output node has "
                f"{len(context.predecessors)} predecessors; specify "
                "'source_node_id' in config to disambiguate"
            )
        source_node_id = context.predecessors[0]

    node_outputs = state.get("node_outputs") or {}
    if source_node_id not in node_outputs:
        raise NodeExecutionError(
            f"output node has no recorded output for predecessor "
            f"node '{source_node_id}' (it may not have run on this path)"
        )

    return {output_key: node_outputs[source_node_id]}
