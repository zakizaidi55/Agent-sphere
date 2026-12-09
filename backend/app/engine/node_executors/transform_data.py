"""Transform data executor.

Supports template-style transformation by rendering `{{ ... }}` placeholders
against workflow execution state.
"""

import json

from app.engine.node_executors.base import NodeExecutionContext, NodeExecutionError
from app.engine.registry import register
from app.engine.state import WorkflowExecutionState
from app.engine.template import render_template
from app.schemas.workflow import WorkflowNodeDefinition


def _best_effort_json(value: str):
    stripped = value.strip()
    if not stripped:
        return ""
    if not (stripped.startswith("{") or stripped.startswith("[")):
        return value
    try:
        return json.loads(stripped)
    except ValueError:
        return value


@register("transform_data")
async def execute_transform_data(
    state: WorkflowExecutionState,
    node: WorkflowNodeDefinition,
    context: NodeExecutionContext,
) -> dict:
    config = node.config or {}
    mode = str(config.get("mode") or "template")
    expression = config.get("expression")
    if not isinstance(expression, str) or not expression.strip():
        raise NodeExecutionError("transform_data node requires non-empty string 'expression'")

    if mode not in {"template", "jsonata"}:
        raise NodeExecutionError("transform_data.mode must be 'template' or 'jsonata'")

    rendered = render_template(expression, state)
    result = _best_effort_json(rendered)
    return {
        "mode": mode,
        "result": result,
    }
