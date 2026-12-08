"""Safe, read-only path resolution and `{{ ... }}` template rendering
against the execution state.

No `eval()`/`exec()` is ever used. Paths are plain dotted-key lookups
into the state's JSON-like structure (`input`, `node_outputs`); anything
else is rejected.
"""

import re
from typing import Any

from app.engine.node_executors.base import NodeExecutionError
from app.engine.state import WorkflowExecutionState

_PLACEHOLDER_RE = re.compile(r"\{\{\s*([a-zA-Z0-9_.]+)\s*\}\}")
_ALLOWED_ROOTS = ("input", "node_outputs")


def resolve_path(state: WorkflowExecutionState, path: str) -> Any:
    """Resolve a dotted path like `input.topic` or
    `node_outputs.agent_1.response` against the execution state. Raises
    `NodeExecutionError` for an unknown root or missing key -- this is
    intentionally strict so config typos fail loudly instead of silently
    producing `None`."""
    parts = path.split(".")
    if not parts or parts[0] not in _ALLOWED_ROOTS:
        raise NodeExecutionError(
            f"Invalid state reference '{path}': must start with "
            f"one of {_ALLOWED_ROOTS}"
        )

    value: Any = state.get(parts[0])
    for part in parts[1:]:
        if isinstance(value, dict):
            if part not in value:
                raise NodeExecutionError(
                    f"Invalid state reference '{path}': no key '{part}'"
                )
            value = value[part]
        else:
            raise NodeExecutionError(
                f"Invalid state reference '{path}': "
                f"'{part}' is not a key in a mapping"
            )
    return value


def render_template(template: str, state: WorkflowExecutionState) -> str:
    """Replace every `{{ path }}` placeholder in `template` with the
    resolved, stringified value from `state`. Not a general templating
    engine on purpose -- only simple substitution, no control flow, no
    arbitrary code execution."""

    def _replace(match: re.Match[str]) -> str:
        value = resolve_path(state, match.group(1))
        return str(value)

    return _PLACEHOLDER_RE.sub(_replace, template)
