from app.engine.validation import validate_workflow_definition
from app.schemas.workflow import WorkflowDefinition


def _def(nodes: list[dict], edges: list[dict]) -> WorkflowDefinition:
    return WorkflowDefinition.model_validate(
        {"schemaVersion": 1, "nodes": nodes, "edges": edges, "variables": {}}
    )


def _node(node_id: str, node_type: str, config: dict | None = None) -> dict:
    return {
        "id": node_id,
        "type": node_type,
        "name": node_id,
        "position": {"x": 0, "y": 0},
        "config": config or {},
    }


def _edge(source: str, target: str, source_handle: str | None = None) -> dict:
    return {
        "id": f"{source}->{target}:{source_handle}",
        "source": source,
        "target": target,
        "sourceHandle": source_handle,
    }


def _valid_linear_definition() -> WorkflowDefinition:
    return _def(
        nodes=[
            _node("trigger_1", "manual_trigger"),
            _node("agent_1", "ai_agent", {"user_prompt": "hello"}),
            _node("output_1", "output", {"output_key": "result"}),
        ],
        edges=[_edge("trigger_1", "agent_1"), _edge("agent_1", "output_1")],
    )


def test_valid_linear_workflow_passes():
    result = validate_workflow_definition(_valid_linear_definition())
    assert result.valid
    assert result.errors == []


def test_duplicate_node_ids_rejected():
    definition = _def(
        nodes=[
            _node("trigger_1", "manual_trigger"),
            _node("trigger_1", "output"),
        ],
        edges=[],
    )
    result = validate_workflow_definition(definition)
    assert not result.valid
    assert any(e.code == "duplicate_node_id" for e in result.errors)


def test_invalid_edge_endpoints_rejected():
    definition = _def(
        nodes=[_node("trigger_1", "manual_trigger")],
        edges=[_edge("trigger_1", "does_not_exist")],
    )
    result = validate_workflow_definition(definition)
    assert not result.valid
    assert any(e.code == "invalid_edge" for e in result.errors)


def test_missing_trigger_rejected():
    definition = _def(
        nodes=[_node("output_1", "output", {"output_key": "result"})],
        edges=[],
    )
    result = validate_workflow_definition(definition)
    assert not result.valid
    assert any(e.code == "missing_trigger" for e in result.errors)


def test_multiple_triggers_rejected():
    definition = _def(
        nodes=[
            _node("trigger_1", "manual_trigger"),
            _node("trigger_2", "manual_trigger"),
            _node("output_1", "output", {"output_key": "result"}),
        ],
        edges=[_edge("trigger_1", "output_1")],
    )
    result = validate_workflow_definition(definition)
    assert not result.valid
    assert any(e.code == "multiple_triggers" for e in result.errors)


def test_missing_output_rejected():
    definition = _def(
        nodes=[_node("trigger_1", "manual_trigger")],
        edges=[],
    )
    result = validate_workflow_definition(definition)
    assert not result.valid
    assert any(e.code == "missing_output" for e in result.errors)


def test_unreachable_node_rejected():
    definition = _def(
        nodes=[
            _node("trigger_1", "manual_trigger"),
            _node("output_1", "output", {"output_key": "result"}),
            _node("orphan", "output", {"output_key": "other"}),
        ],
        edges=[_edge("trigger_1", "output_1")],
    )
    result = validate_workflow_definition(definition)
    assert not result.valid
    assert any(
        e.code == "unreachable_node" and e.node_id == "orphan" for e in result.errors
    )


def test_cycle_rejected():
    definition = _def(
        nodes=[
            _node("trigger_1", "manual_trigger"),
            _node("agent_1", "ai_agent", {"user_prompt": "hi"}),
            _node("agent_2", "ai_agent", {"user_prompt": "hi"}),
            _node("output_1", "output", {"output_key": "result"}),
        ],
        edges=[
            _edge("trigger_1", "agent_1"),
            _edge("agent_1", "agent_2"),
            _edge("agent_2", "agent_1"),
            _edge("agent_2", "output_1"),
        ],
    )
    result = validate_workflow_definition(definition)
    assert not result.valid
    assert any(e.code == "cycle_detected" for e in result.errors)


def test_invalid_condition_operator_rejected():
    definition = _def(
        nodes=[
            _node("trigger_1", "manual_trigger"),
            _node(
                "condition_1",
                "condition",
                {"field": "input.x", "operator": "between", "value": 1},
            ),
            _node("output_1", "output", {"output_key": "result"}),
            _node("output_2", "output", {"output_key": "result"}),
        ],
        edges=[
            _edge("trigger_1", "condition_1"),
            _edge("condition_1", "output_1", "true"),
            _edge("condition_1", "output_2", "false"),
        ],
    )
    result = validate_workflow_definition(definition)
    assert not result.valid
    assert any(e.code == "invalid_config" for e in result.errors)


def test_condition_missing_branch_rejected():
    definition = _def(
        nodes=[
            _node("trigger_1", "manual_trigger"),
            _node(
                "condition_1",
                "condition",
                {"field": "input.x", "operator": "equals", "value": 1},
            ),
            _node("output_1", "output", {"output_key": "result"}),
        ],
        edges=[
            _edge("trigger_1", "condition_1"),
            _edge("condition_1", "output_1", "true"),
            # missing "false" branch
        ],
    )
    result = validate_workflow_definition(definition)
    assert not result.valid
    assert any(e.code == "incomplete_branching" for e in result.errors)


def test_missing_required_config_rejected():
    definition = _def(
        nodes=[
            _node("trigger_1", "manual_trigger"),
            _node("agent_1", "ai_agent", {}),  # missing user_prompt
            _node("output_1", "output", {"output_key": "result"}),
        ],
        edges=[_edge("trigger_1", "agent_1"), _edge("agent_1", "output_1")],
    )
    result = validate_workflow_definition(definition)
    assert not result.valid
    assert any(e.code == "missing_config" and e.node_id == "agent_1" for e in result.errors)


def test_api_request_is_executable_when_require_executable():
    definition = _def(
        nodes=[
            _node("trigger_1", "manual_trigger"),
            _node("api_1", "api_request", {"method": "GET", "url": "https://example.com"}),
            _node("output_1", "output", {"output_key": "result"}),
        ],
        edges=[_edge("trigger_1", "api_1"), _edge("api_1", "output_1")],
    )
    plain_result = validate_workflow_definition(definition, require_executable=False)
    assert plain_result.valid

    strict_result = validate_workflow_definition(definition, require_executable=True)
    assert strict_result.valid


def test_transform_data_requires_expression():
    definition = _def(
        nodes=[
            _node("trigger_1", "manual_trigger"),
            _node("t_1", "transform_data", {"mode": "template"}),
            _node("output_1", "output", {"output_key": "result"}),
        ],
        edges=[_edge("trigger_1", "t_1"), _edge("t_1", "output_1")],
    )
    result = validate_workflow_definition(definition)
    assert not result.valid
    assert any(e.code == "missing_config" and e.node_id == "t_1" for e in result.errors)
