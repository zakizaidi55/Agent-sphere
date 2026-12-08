"""Importing this package registers every built-in node executor."""

from app.engine.node_executors import (  # noqa: F401
    ai_agent,
    condition,
    manual_trigger,
    output,
)
