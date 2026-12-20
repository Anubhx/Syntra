"""Tests for Stage 5: configurable HITL gate engine and scripted human responder."""

from __future__ import annotations

import asyncio
import json

from syntra.event_log import EventLog
from syntra.gemini_client import GeminiClient
from syntra.hitl import GatePolicyConfig, HITLGateEngine, ScriptedHumanResponder
from syntra.orchestrator import Orchestrator
from syntra.state import StateStore


def _make_mock_orchestrator(
    *,
    risk_level: str,
    proposed_action: str,
    requires_hitl: bool,
    executed_actions_sink: list[str],
    config: GatePolicyConfig | None = None,
):
    log = EventLog()
    store = StateStore()
    engine = HITLGateEngine(config=config, event_log=log, state_store=store)

    async def transport(api_key: str, model: str, prompt: str, meta):
        sys_prompt = (meta or {}).get("system_instruction", "")
        if "Planner Agent" in sys_prompt:
            payload = {
                "reasoning": "Planned goal.",
                "risk_level": risk_level,
                "payload": {
                    "goal": "Test HITL goal",
                    "steps": [
                        {
                            "step_id": "s1",
                            "title": "Proposed action",
                            "description": proposed_action,
                            "risk_level": risk_level,
                        }
                    ],
                    "assumptions": [],
                    "overall_risk_level": risk_level,
                },
            }
        elif "Researcher Agent" in sys_prompt:
            payload = {
                "reasoning": "Checked context.",
                "risk_level": risk_level,
                "payload": {
                    "findings": [
                        {
                            "topic": "Safety",
                            "summary": "Verified blast radius",
                            "source": "policy",
                            "confidence": 0.9,
                        }
                    ],
                    "open_questions": [],
                    "tool_calls_used": 1,
                },
            }
        elif "Reviewer Agent" in sys_prompt:
            payload = {
                "reasoning": f"Evaluated as {risk_level} risk.",
                "risk_level": risk_level,
                "payload": {
                    "approved": not requires_hitl,
                    "requires_hitl": requires_hitl,
                    "risk_level": risk_level,
                    "concerns": ["High impact"] if risk_level == "high" else [],
                    "proposed_action": proposed_action,
                    "recommended_edits": [],
                },
            }
        else:
            # Capture the action text actually handed to Executor
            executed_actions_sink.append(prompt)
            payload = {
                "reasoning": "Executed approved action.",
                "risk_level": risk_level,
                "payload": {
                    "request_id": "req_hitl_1",
                    "action_executed": proposed_action,
                    "status": "succeeded",
                    "result_summary": "Action completed.",
                    "idempotent": True,
                    "artifacts": [],
                },
            }
        return {"text": json.dumps(payload), "usage": {"prompt_tokens": 15, "completion_tokens": 15}}

    client = GeminiClient(keys=["fake_hitl_1"], event_log=log, transport=transport)
    orch = Orchestrator(client, event_log=log, state_store=store, hitl_engine=engine)
    return orch, engine, log, store


async def test_low_risk_auto_passes_and_logs():
    seen: list[str] = []
    orch, _, log, _ = _make_mock_orchestrator(
        risk_level="low",
        proposed_action="Write local summary",
        requires_hitl=False,
        executed_actions_sink=seen,
    )
    state = await orch.run("Summarize locally", run_id="r_auto")
    assert state.status == "completed"
    assert len(seen) == 1
    assert any(e.event_type == "hitl_gate_auto_passed" for e in log.get_by_run("r_auto"))


async def test_approve_allows_executor_to_run():
    seen: list[str] = []
    orch, _, log, _ = _make_mock_orchestrator(
        risk_level="high",
        proposed_action="Deploy patch v1.2",
        requires_hitl=True,
        executed_actions_sink=seen,
    )
    responder = ScriptedHumanResponder(decision="approve", decided_by="alice", notes="Approved after check")
    state = await orch.run("Deploy patch", run_id="r_approve", hitl_responder=responder)
    assert state.status == "completed"
    assert len(seen) == 1
    assert "Deploy patch v1.2" in seen[0]
    assert any(e.event_type == "hitl_gate_decision" for e in log.get_by_run("r_approve"))


async def test_reject_blocks_executor_and_logs_reasoning():
    seen: list[str] = []
    orch, _, log, _ = _make_mock_orchestrator(
        risk_level="high",
        proposed_action="Delete archive bucket",
        requires_hitl=True,
        executed_actions_sink=seen,
    )
    responder = ScriptedHumanResponder(
        decision="reject",
        decided_by="bob",
        notes="Retention policy forbids deletion before Q1.",
    )
    state = await orch.run("Delete archive", run_id="r_reject", hitl_responder=responder)
    assert state.status == "rejected"
    assert seen == [], "Rejected action must NEVER reach the Executor"
    rejected_events = log.get_by_run("r_reject", event_type="run_rejected")
    assert len(rejected_events) == 1
    assert "Retention policy" in rejected_events[0].data["notes"]


async def test_edit_changes_action_received_by_executor():
    seen: list[str] = []
    orch, _, _, _ = _make_mock_orchestrator(
        risk_level="medium",
        proposed_action="Notify all customers via email",
        requires_hitl=False,
        executed_actions_sink=seen,
    )
    responder = ScriptedHumanResponder(
        decision="edit",
        decided_by="carol",
        edited_action="Notify internal QA mailing list only",
        notes="Narrowed blast radius before execution",
    )
    state = await orch.run("Notify users", run_id="r_edit", hitl_responder=responder)
    assert state.status == "completed"
    assert len(seen) == 1
    assert "Notify internal QA mailing list only" in seen[0]
    assert "Notify all customers via email" not in seen[0]


async def test_live_async_submit_decision_unblocks_paused_run():
    seen: list[str] = []
    orch, engine, _, store = _make_mock_orchestrator(
        risk_level="high",
        proposed_action="Rotate staging webhook secret",
        requires_hitl=True,
        executed_actions_sink=seen,
    )
    task = asyncio.create_task(orch.run("Rotate secret", run_id="r_live"))
    await asyncio.sleep(0.05)
    pending = engine.pending_gates()
    assert len(pending) == 1
    assert store.get("r_live").status == "awaiting_hitl"

    ok = engine.submit_decision(
        gate_id=pending[0].gate_id,
        decision="approve",
        decided_by="ui_operator",
        notes="Confirmed via control plane",
    )
    assert ok is True
    state = await task
    assert state.status == "completed"
    assert len(seen) == 1
