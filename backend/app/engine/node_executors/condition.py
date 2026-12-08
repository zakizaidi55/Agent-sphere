"""If/Else condition executor.

Evaluates one of a small, fixed set of safe operators against a value
resolved from execution state -- never `eval()`/arbitrary expressions.

Config:
    field (str): dotted path into state, e.g. "node_outputs.api_1.status".
    operator (str): one of "equals", "not_equals", "contains",
        "greater_than", "less_than".
    value: the literal to compare against.
"""

from typing import Any, Callable

from app.engine.node_executors.base import NodeExecutionContext, NodeExecutionError
from app.engine.registry import register
from app.engine.state import WorkflowExecutionState
from app.engine.template import resolve_path
from app.schemas.workflow import WorkflowNodeDefinition


def _contains(actual: Any, expected: Any) -> bool:
    if actual is None:
        return False
    try:
        return expected in actual
    except TypeError as exc:
        raise NodeExecutionError(
            f"'contains' is not supported between {type(actual).__name__} "
            f"and {type(expected).__name__}"
        ) from exc


SUPPORTED_OPERATORS: dict[str, Callable[[Any, Any], bool]] = {
    "equals": lambda actual, expected: actual == expected,
    "not_equals": lambda actual, expected: actual != expected,
    "contains": _contains,
    "greater_than": lambda actual, expected: actual > expected,
    "less_than": lambda actual, expected: actual < expected,
}


@register("condition")
async def execute_condition(
    state: WorkflowExecutionState,
    node: WorkflowNodeDefinition,
    context: NodeExecutionContext,
) -> dict[str, Any]:
    config = node.config
    field = config.get("field")
    operator = config.get("operator")
    if not field or operator not in SUPPORTED_OPERATORS:
        raise NodeExecutionError(
            "condition node config requires 'field' and an 'operator' "
            f"from {sorted(SUPPORTED_OPERATORS)}"
        )
    expected_value = config.get("value")
    actual_value = resolve_path(state, field)

    try:
        result = bool(SUPPORTED_OPERATORS[operator](actual_value, expected_value))
    except NodeExecutionError:
        raise
    except TypeError as exc:
        raise NodeExecutionError(
            f"condition evaluation failed for operator '{operator}': {exc}"
        ) from exc

    return {"result": result, "field": field, "operator": operator}
