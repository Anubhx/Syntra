"""Unit tests for Stage 2: typed message contracts, Event Log, Shared State, and guards."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from syntra.contracts import (
    AgentMessage,
    DegradedFallbackPayload,
    ExecutionCompletedPayload,
    GateDecisionPayload,
    PlanProposedPayload,
    ResearchCompletedPayload,
    ReviewCompletedPayload,
)
from syntra.event_log import EventLog
from syntra.guards import BudgetExceeded, BudgetGuard, RunBudgets
from syntra.state import StateStore


def test_plan_proposed_round_trip():
    msg = AgentMessage(
        from_agent="planner",
        to_agent="researcher",
        type="plan_proposed",
        payload={
            "goal": "Draft deployment checklist",
            "steps": [
                {
                    "step_id": "s1",
                    "title": "Inspect staging config",
                    "description": "Verify environment variables and health checks",
                    "risk_level": "low",
                    "tool_hint": "inspect_config",
                }
            ],
            "assumptions": ["Staging mirrors production"],
            "overall_risk_level": "low",
        },
        reasoning="Breaking the goal into verifiable steps before execution.",
        risk_level="low",
    )
    raw = msg.model_dump_json()
    restored = AgentMessage.model_validate_json(raw)
    assert restored.id == msg.id
    assert restored.from_agent == "planner"
    assert restored.payload["steps"][0]["step_id"] == "s1"


def test_research_completed_round_trip():
    msg = AgentMessage(
        from_agent="researcher",
        to_agent="reviewer",
        type="research_completed",
        payload={
            "findings": [
                {
                    "topic": "Rate limits",
                    "summary": "Free tier allows 15 RPM per key.",
                    "source": "internal_config",
                    "confidence": 0.9,
                }
            ],
            "open_questions": [],
            "tool_calls_used": 1,
        },
        reasoning="Collected rate-limit constraints for reviewer validation.",
        risk_level="low",
        parent_id="msg_parent1",
    )
    restored = AgentMessage.model_validate(msg.model_dump())
    assert restored.parent_id == "msg_parent1"
    assert restored.payload["tool_calls_used"] == 1


def test_review_high_risk_requires_hitl():
    with pytest.raises(ValidationError, match="requires_hitl=True"):
        AgentMessage(
            from_agent="reviewer",
            to_agent="executor",
            type="review_completed",
            payload={
                "approved": True,
                "requires_hitl": False,
                "risk_level": "high",
                "concerns": ["Deletes old index"],
                "proposed_action": "Drop and rebuild production search index",
            },
            reasoning="Attempted auto-approve on high-risk action.",
            risk_level="high",
        )


def test_gate_decision_edit_requires_text():
    with pytest.raises(ValidationError, match="edited_action"):
        GateDecisionPayload(
            gate_id="gate_1",
            decision="edit",
            decided_by="human_operator",
            proposed_action="Send report to all users",
            edited_action="   ",
        )


def test_execution_and_degraded_payloads():
    exec_msg = AgentMessage(
        from_agent="executor",
        to_agent="orchestrator",
        type="execution_completed",
        payload={
            "request_id": "req_001",
            "action_executed": "Write release summary",
            "status": "succeeded",
            "result_summary": "Summary saved to artifact store.",
            "idempotent": True,
            "artifacts": ["summary.md"],
        },
        reasoning="Executed approved release summary step idempotently.",
        risk_level="low",
    )
    assert ExecutionCompletedPayload.model_validate(exec_msg.payload).idempotent is True

    deg = DegradedFallbackPayload(
        failed_agent="researcher",
        reason="Schema invalid after retry",
        attempts=2,
        safe_action="flag_for_human_review",
    )
    assert deg.safe_action == "flag_for_human_review"


def test_rejects_malformed_envelope():
    with pytest.raises(ValidationError):
        AgentMessage(
            from_agent="unknown_agent",  # type: ignore[arg-type]
            to_agent="reviewer",
            type="plan_proposed",
            payload={},
            reasoning="bad",
            risk_level="low",
        )

    with pytest.raises(ValidationError):
        AgentMessage(
            from_agent="planner",
            to_agent="researcher",
            type="goal_submitted",
            payload={},
            reasoning="   ",
            risk_level="low",
        )


def test_event_log_append_and_replay():
    log = EventLog()
    log.append(run_id="r1", event_type="run_started", agent="orchestrator", message="Run 1 started")
    log.append(run_id="r2", event_type="run_started", agent="orchestrator", message="Run 2 started")
    log.append(run_id="r1", event_type="model_call", agent="planner", message="Planner called model")

    r1_events = log.get_by_run("r1")
    assert [e.seq for e in r1_events] == [1, 2]
    assert len(log.get_by_run("r1", event_type="model_call")) == 1
    assert log.run_ids() == ["r1", "r2"]
    assert len(log.replay("r1")) == 2


def test_state_store_single_writer():
    store = StateStore()
    state = store.create_run("Verify single-writer guard", run_id="run_test")
    assert state.status == "running"
    with pytest.raises(PermissionError):
        store.update("run_test", writer="planner", status="completed")
    updated = store.update("run_test", writer="orchestrator", status="completed")
    assert updated.status == "completed"


def test_budget_guards_trip_cleanly():
    now = [0.0]
    guard = BudgetGuard(
        RunBudgets(max_steps=2, max_tool_calls_per_agent=1, wall_clock_timeout_s=5.0),
        clock=lambda: now[0],
    )
    assert guard.consume_step() == 1
    assert guard.consume_step() == 2
    with pytest.raises(BudgetExceeded) as exc:
        guard.consume_step()
    assert exc.value.guard == "max_steps"

    assert guard.consume_tool_call("researcher") == 1
    with pytest.raises(BudgetExceeded) as exc2:
        guard.consume_tool_call("researcher")
    assert exc2.value.guard == "max_tool_calls_per_agent"

    now[0] = 6.0
    with pytest.raises(BudgetExceeded) as exc3:
        guard.check_timeout()
    assert exc3.value.guard == "wall_clock_timeout_s"
