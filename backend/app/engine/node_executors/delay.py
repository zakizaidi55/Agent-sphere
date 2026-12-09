"""Delay executor.

Pauses execution for a configured duration (in seconds), then continues.
"""

import asyncio
from datetime import UTC, datetime

from app.engine.node_executors.base import NodeExecutionContext, NodeExecutionError
from app.engine.registry import register
from app.engine.state import WorkflowExecutionState
from app.schemas.workflow import WorkflowNodeDefinition


@register("delay")
async def execute_delay(
    state: WorkflowExecutionState,
    node: WorkflowNodeDefinition,
    context: NodeExecutionContext,
) -> dict:
    raw_duration = (node.config or {}).get("durationSeconds", 0)
    try:
        duration_seconds = float(raw_duration)
    except (TypeError, ValueError) as exc:
        raise NodeExecutionError("delay node requires numeric 'durationSeconds'") from exc

    if duration_seconds < 0 or duration_seconds > 86_400:
        raise NodeExecutionError("delay.durationSeconds must be between 0 and 86400")

    await asyncio.sleep(duration_seconds)
    return {
        "durationSeconds": duration_seconds,
        "resumedAt": datetime.now(UTC).isoformat(),
    }
