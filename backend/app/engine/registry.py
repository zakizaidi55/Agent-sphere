"""Node executor registry.

Executors self-register via the `@register("node_type")` decorator in
their own module; `app.engine.node_executors` imports every executor
module so registration happens on import of the package.
"""

from app.engine.node_executors.base import NodeExecutionError, NodeExecutor

_REGISTRY: dict[str, NodeExecutor] = {}


def register(node_type: str):
    def _decorator(fn: NodeExecutor) -> NodeExecutor:
        _REGISTRY[node_type] = fn
        return fn

    return _decorator


def get_executor(node_type: str) -> NodeExecutor:
    try:
        return _REGISTRY[node_type]
    except KeyError as exc:
        raise NodeExecutionError(
            f"No executor registered for node type '{node_type}'"
        ) from exc


def supported_node_types() -> set[str]:
    """Node types with a registered executor, i.e. types that can
    actually be *executed* (a workflow definition may still reference
    other, not-yet-executable node types for editing purposes)."""
    return set(_REGISTRY.keys())
