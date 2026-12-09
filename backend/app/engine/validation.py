"""Structural + semantic validation for a `WorkflowDefinition`.

This is independent of LangGraph/execution -- it's run both by the
`/validate` endpoint and defensively before publishing or executing a
workflow. Validation never partially executes a workflow; it only
inspects the definition's shape.
"""

from collections import defaultdict, deque
from dataclasses import dataclass, field

from app.engine.node_executors.condition import SUPPORTED_OPERATORS
from app.engine.approval_config import validate_approval_config
from app.schemas.workflow import WorkflowDefinition, WorkflowNodeDefinition
from app.services.trigger_config import (
    TriggerConfigError,
    validate_schedule_config,
    validate_webhook_config,
)

SUPPORTED_SCHEMA_VERSIONS = {1}

# Node types that may appear in a definition at all (editor-level).
SUPPORTED_NODE_TYPES = {
    "manual_trigger",
    "schedule_trigger",
    "webhook_trigger",
    "ai_agent",
    "api_request",
    "condition",
    "transform_data",
    "delay",
    "human_approval",
    "output",
}

# Node types with a registered executor in this milestone. Workflows may
# reference the others for editing purposes, but publishing/executing a
# workflow that uses one is rejected with a clear error rather than
# failing confusingly mid-execution. `transform_data`/`delay` await their
# own executors.
#
# `schedule_trigger` / `webhook_trigger` (Milestone 10) are *trigger
# declarations*, not execution nodes: they carry the configuration of a
# schedule/webhook that starts this workflow, are synced into
# `workflow_triggers` on publish, and are compiled out of the execution
# graph (the single `manual_trigger` remains the graph's entry node and
# receives the trigger payload as its input). They must not have edges.
TRIGGER_DECLARATION_NODE_TYPES = {"schedule_trigger", "webhook_trigger"}
MAX_TRIGGER_DECLARATIONS_PER_TYPE = 10
EXECUTABLE_NODE_TYPES = {
    "manual_trigger",
    "ai_agent",
    "api_request",
    "condition",
    "transform_data",
    "delay",
    "output",
    "human_approval",  # Milestone 11: pauses via LangGraph interrupt/checkpoint
} | TRIGGER_DECLARATION_NODE_TYPES


@dataclass
class ValidationIssue:
    code: str
    message: str
    node_id: str | None = None

    def to_dict(self) -> dict:
        return {"code": self.code, "message": self.message, "nodeId": self.node_id}


@dataclass
class ValidationResult:
    errors: list[ValidationIssue] = field(default_factory=list)

    @property
    def valid(self) -> bool:
        return not self.errors

    def add(self, code: str, message: str, node_id: str | None = None) -> None:
        self.errors.append(ValidationIssue(code=code, message=message, node_id=node_id))


def _required_config_keys(node: WorkflowNodeDefinition, result: ValidationResult) -> None:
    config = node.config or {}
    if node.type == "ai_agent":
        has_direct_prompt = bool(config.get("user_prompt"))
        has_agent_reference = bool(config.get("agent_id"))
        if not has_direct_prompt and not has_agent_reference:
            result.add(
                "missing_config",
                "ai_agent node requires either a non-empty 'user_prompt' or an 'agent_id' reference in config",
                node.id,
            )
    elif node.type == "condition":
        if not config.get("field"):
            result.add(
                "missing_config", "condition node requires 'field' in config", node.id
            )
        if config.get("operator") not in SUPPORTED_OPERATORS:
            result.add(
                "invalid_config",
                f"condition node 'operator' must be one of {sorted(SUPPORTED_OPERATORS)}",
                node.id,
            )
        if "value" not in config:
            result.add(
                "missing_config", "condition node requires 'value' in config", node.id
            )
    elif node.type == "human_approval":
        for message in validate_approval_config(config):
            result.add("invalid_config", f"human_approval: {message}", node.id)
    elif node.type == "schedule_trigger":
        try:
            validate_schedule_config(config)
        except TriggerConfigError as exc:
            result.add("invalid_config", f"schedule_trigger: {exc}", node.id)
    elif node.type == "webhook_trigger":
        try:
            validate_webhook_config(config)
        except TriggerConfigError as exc:
            result.add("invalid_config", f"webhook_trigger: {exc}", node.id)
    elif node.type == "output":
        if not config.get("output_key"):
            result.add(
                "missing_config",
                "output node requires a non-empty 'output_key' in config",
                node.id,
            )
    elif node.type == "api_request":
        if not config.get("url"):
            result.add(
                "missing_config",
                "api_request node requires non-empty 'url' in config",
                node.id,
            )
        method = str(config.get("method") or "GET").upper()
        if method not in {"GET", "POST", "PUT", "PATCH", "DELETE", "HEAD"}:
            result.add(
                "invalid_config",
                "api_request node 'method' must be one of GET/POST/PUT/PATCH/DELETE/HEAD",
                node.id,
            )
    elif node.type == "transform_data":
        if not config.get("expression"):
            result.add(
                "missing_config",
                "transform_data node requires non-empty 'expression' in config",
                node.id,
            )
        if str(config.get("mode") or "template") not in {"template", "jsonata"}:
            result.add(
                "invalid_config",
                "transform_data node 'mode' must be 'template' or 'jsonata'",
                node.id,
            )
    elif node.type == "delay":
        if "durationSeconds" not in config:
            result.add(
                "missing_config",
                "delay node requires 'durationSeconds' in config",
                node.id,
            )


def validate_workflow_definition(
    definition: WorkflowDefinition, *, require_executable: bool = False
) -> ValidationResult:
    """Validate a workflow definition's structure.

    `require_executable=True` additionally rejects node types without a
    registered executor (used before publish/execute; not used for plain
    `/validate` calls, which may be exploring a work-in-progress draft
    that references not-yet-implemented node types)."""
    result = ValidationResult()

    if definition.schemaVersion not in SUPPORTED_SCHEMA_VERSIONS:
        result.add(
            "unsupported_schema_version",
            f"Unsupported schemaVersion {definition.schemaVersion}; "
            f"supported: {sorted(SUPPORTED_SCHEMA_VERSIONS)}",
        )

    # --- unique node ids ---
    seen_ids: set[str] = set()
    duplicate_ids: set[str] = set()
    for n in definition.nodes:
        if n.id in seen_ids:
            duplicate_ids.add(n.id)
        seen_ids.add(n.id)
    for node_id in sorted(duplicate_ids):
        result.add("duplicate_node_id", f"Duplicate node id '{node_id}'", node_id)

    # Build node_by_id from first occurrence only, for the rest of the checks.
    node_by_id: dict[str, WorkflowNodeDefinition] = {}
    for n in definition.nodes:
        node_by_id.setdefault(n.id, n)
    node_ids = set(node_by_id.keys())

    # --- supported / executable node types ---
    for n in node_by_id.values():
        if n.type not in SUPPORTED_NODE_TYPES:
            result.add("unsupported_node_type", f"Unsupported node type '{n.type}'", n.id)
        elif require_executable and n.type not in EXECUTABLE_NODE_TYPES:
            result.add(
                "no_executor",
                f"Node type '{n.type}' has no registered executor yet "
                "(not supported for publish/execute in this milestone)",
                n.id,
            )

    # --- required node config ---
    for n in node_by_id.values():
        _required_config_keys(n, result)

    # --- trigger declarations are not part of the execution graph ---
    for n in node_by_id.values():
        if n.type in TRIGGER_DECLARATION_NODE_TYPES and any(
            e.source == n.id or e.target == n.id for e in definition.edges
        ):
            result.add(
                "trigger_node_connected",
                f"{n.type} nodes configure how the workflow starts and cannot be "
                "connected to other nodes",
                n.id,
            )
    for node_type in sorted(TRIGGER_DECLARATION_NODE_TYPES):
        count = sum(1 for n in node_by_id.values() if n.type == node_type)
        if count > MAX_TRIGGER_DECLARATIONS_PER_TYPE:
            result.add(
                "too_many_triggers",
                f"At most {MAX_TRIGGER_DECLARATIONS_PER_TYPE} {node_type} nodes are allowed",
            )

    # --- edges: valid endpoints, no self loops, no duplicates ---
    seen_edges: set[tuple[str, str, str | None]] = set()
    adjacency: dict[str, list[tuple[str, str | None]]] = defaultdict(list)
    incoming: dict[str, int] = defaultdict(int)
    for e in definition.edges:
        if e.source not in node_ids:
            result.add("invalid_edge", f"Edge source '{e.source}' is not a known node id")
            continue
        if e.target not in node_ids:
            result.add("invalid_edge", f"Edge target '{e.target}' is not a known node id")
            continue
        if e.source == e.target:
            result.add(
                "invalid_edge", f"Node '{e.source}' cannot connect to itself", e.source
            )
            continue
        edge_key = (e.source, e.target, e.sourceHandle)
        if edge_key in seen_edges:
            result.add(
                "duplicate_edge",
                f"Duplicate edge from '{e.source}' to '{e.target}'"
                + (f" (handle '{e.sourceHandle}')" if e.sourceHandle else ""),
            )
            continue
        seen_edges.add(edge_key)
        adjacency[e.source].append((e.target, e.sourceHandle))
        incoming[e.target] += 1

    # --- exactly one manual trigger ---
    triggers = [n for n in node_by_id.values() if n.type == "manual_trigger"]
    if len(triggers) == 0:
        result.add("missing_trigger", "Workflow must contain exactly one manual_trigger node")
    elif len(triggers) > 1:
        result.add(
            "multiple_triggers",
            "Workflow must contain exactly one manual_trigger node, found "
            f"{len(triggers)}",
        )

    # --- at least one output node ---
    outputs = [n for n in node_by_id.values() if n.type == "output"]
    if not outputs:
        result.add("missing_output", "Workflow must contain at least one output node")

    # --- condition/human_approval nodes must branch via sourceHandle ---
    for n in node_by_id.values():
        if n.type in ("condition", "human_approval"):
            handles = {h for _, h in adjacency.get(n.id, [])}
            expected = {"true", "false"} if n.type == "condition" else {"approved", "rejected"}
            missing = expected - handles
            if missing:
                result.add(
                    "incomplete_branching",
                    f"{n.type} node is missing outgoing edge(s) for: {sorted(missing)}",
                    n.id,
                )

    # --- cycle detection (DFS) ---
    WHITE, GRAY, BLACK = 0, 1, 2
    color: dict[str, int] = dict.fromkeys(node_ids, WHITE)

    def _dfs(start: str) -> str | None:
        stack: list[tuple[str, int]] = [(start, 0)]
        path: list[str] = []
        while stack:
            node_id, child_index = stack[-1]
            if child_index == 0:
                if color[node_id] == GRAY:
                    return node_id
                if color[node_id] == BLACK:
                    stack.pop()
                    continue
                color[node_id] = GRAY
                path.append(node_id)
            children = [t for t, _h in adjacency.get(node_id, [])]
            if child_index < len(children):
                stack[-1] = (node_id, child_index + 1)
                stack.append((children[child_index], 0))
            else:
                color[node_id] = BLACK
                path.pop()
                stack.pop()
        return None

    cycle_node = None
    for node_id in node_by_id:
        if color[node_id] == WHITE:
            cycle_node = _dfs(node_id)
            if cycle_node:
                break
    if cycle_node:
        result.add("cycle_detected", f"Workflow contains a cycle involving node '{cycle_node}'")

    # --- reachability from trigger; path to at least one output ---
    if triggers:
        trigger_id = triggers[0].id
        reachable: set[str] = {trigger_id}
        queue: deque[str] = deque([trigger_id])
        while queue:
            current = queue.popleft()
            for target, _handle in adjacency.get(current, []):
                if target not in reachable:
                    reachable.add(target)
                    queue.append(target)

        declarations = {
            n.id for n in node_by_id.values() if n.type in TRIGGER_DECLARATION_NODE_TYPES
        }
        for node_id in sorted(node_ids - reachable - declarations):
            result.add(
                "unreachable_node", f"Node '{node_id}' is not reachable from the trigger", node_id
            )

        if outputs and not any(o.id in reachable for o in outputs):
            result.add(
                "no_path_to_output", "No path exists from the trigger to any output node"
            )

    return result
