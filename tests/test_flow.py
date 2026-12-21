"""Tests for Stage 11b: FlowDefinition validation and generic DAG-driven Orchestrator."""

from __future__ import annotations

import json

import pytest

from syntra.event_log import EventLog
from syntra.flow import (
    FlowDefinition,
    FlowEdge,
    FlowNode,
    FlowValidationError,
    default_flow_definition,
    validate_flow,
)
from syntra.gemini_client import GeminiClient
from syntra.orchestrator import Orchestrator


def test_default_flow_is_valid():
    order = validate_flow(default_flow_definition())
    assert order == ["planner", "researcher", "reviewer", "executor"]


def test_rejects_cycle():
    flow = FlowDefinition(
        nodes=[
            FlowNode(id="a", agent_type="planner"),
            FlowNode(id="b", agent_type="researcher"),
            FlowNode(id="c", agent_type="reviewer"),
        ],
        edges=[
            FlowEdge(id="e1", source="a", target="b"),
            FlowEdge(id="e2", source="b", target="c"),
            FlowEdge(id="e3", source="c", target="b"),
        ],
    )
    with pytest.raises(FlowValidationError, match="cycle"):
        validate_flow(flow)


def test_rejects_orphan_node():
    flow = FlowDefinition(
        nodes=[
            FlowNode(id="a", agent_type="planner"),
            FlowNode(id="b", agent_type="reviewer"),
            FlowNode(id="orphan", agent_type="researcher"),
        ],
        edges=[
            FlowEdge(id="e1", source="a", target="b"),
        ],
    )
    with pytest.raises(FlowValidationError, match="entry node|orphan"):
        validate_flow(flow)


def test_rejects_executor_without_upstream_hitl_gate():
    flow = FlowDefinition(
        nodes=[
            FlowNode(id="p", agent_type="planner"),
            FlowNode(id="r", agent_type="researcher"),
            FlowNode(id="e", agent_type="executor"),
        ],
        edges=[
            FlowEdge(id="e1", source="p", target="r"),
            FlowEdge(id="e2", source="r", target="e"),
        ],
    )
    with pytest.raises(FlowValidationError, match="HITL gate|reviewer"):
        validate_flow(flow)


def test_rejects_bypass_branch_to_executor():
    flow = FlowDefinition(
        nodes=[
            FlowNode(id="p", agent_type="planner"),
            FlowNode(id="rv", agent_type="reviewer"),
            FlowNode(id="ex", agent_type="executor"),
        ],
        edges=[
            FlowEdge(id="e1", source="p", target="rv"),
            FlowEdge(id="e2", source="rv", target="ex"),
            FlowEdge(id="e3", source="p", target="ex"),  # bypass!
        ],
    )
    with pytest.raises(FlowValidationError, match="HITL gate|reviewer"):
        validate_flow(flow)


async def test_orchestrator_executes_custom_5_node_flow():
    flow = FlowDefinition(
        version=2,
        nodes=[
            FlowNode(id="p1", agent_type="planner"),
            FlowNode(id="r1", agent_type="researcher"),
            FlowNode(id="r2", agent_type="researcher"),
            FlowNode(id="rv1", agent_type="reviewer"),
            FlowNode(id="ex1", agent_type="executor"),
        ],
        edges=[
            FlowEdge(id="e1", source="p1", target="r1"),
            FlowEdge(id="e2", source="r1", target="r2"),
            FlowEdge(id="e3", source="r2", target="rv1"),
            FlowEdge(id="e4", source="rv1", target="ex1"),
        ],
    )

    log = EventLog()

    async def transport(api_key: str, model: str, prompt: str, meta):
        sys_p = (meta or {}).get("system_instruction", "")
        if "Planner Agent" in sys_p:
            body = {
                "reasoning": "Planned 5-node custom flow.",
                "risk_level": "low",
                "payload": {
                    "goal": "Custom 5-node check",
                    "steps": [{"step_id": "s1", "title": "Check", "description": "Check", "risk_level": "low"}],
                    "assumptions": [],
                    "overall_risk_level": "low",
                },
            }
        elif "Researcher Agent" in sys_p:
            body = {
                "reasoning": "Gathered evidence.",
                "risk_level": "low",
                "payload": {
                    "findings": [{"topic": "Evidence", "summary": "Verified fact", "source": "internal", "confidence": 0.9}],
                    "open_questions": [],
                    "tool_calls_used": 1,
                },
            }
        elif "Reviewer Agent" in sys_p:
            body = {
                "reasoning": "Reviewed evidence safely.",
                "risk_level": "low",
                "payload": {
                    "approved": True,
                    "requires_hitl": False,
                    "risk_level": "low",
                    "concerns": [],
                    "proposed_action": "Publish summary",
                    "recommended_edits": [],
                },
            }
        else:
            body = {
                "reasoning": "Executed cleanly.",
                "risk_level": "low",
                "payload": {
                    "request_id": "req_5node",
                    "action_executed": "Publish summary",
                    "status": "succeeded",
                    "result_summary": "5-node custom flow succeeded.",
                    "idempotent": True,
                    "artifacts": [],
                },
            }
        return {"text": json.dumps(body), "usage": {"prompt_tokens": 10, "completion_tokens": 10}}

    client = GeminiClient(keys=["fake_5n_1"], event_log=log, transport=transport)
    orch = Orchestrator(client, event_log=log)
    state = await orch.run("Custom 5-node check", run_id="run_5n", flow=flow)
    assert state.status == "completed"
    assert state.flow_definition is not None
    assert len(state.flow_definition["nodes"]) == 5
    assert state.steps_taken == 5
