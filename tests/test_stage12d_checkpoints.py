"""Tests for Stage 12d: manual checkpoints, feedback-driven send-back reruns, revision history, and cap."""

from __future__ import annotations

import json

from syntra.event_log import EventLog
from syntra.flow import FlowDefinition, FlowEdge, FlowNode
from syntra.gemini_client import GeminiClient
from syntra.guards import RunBudgets
from syntra.hitl import HITLGateEngine
from syntra.orchestrator import Orchestrator
from syntra.pdf_report import build_results_report_html, build_run_report_html
from syntra.state import StateStore


def _make_flow(*, researcher_cp: bool = False, reviewer_cp: bool = False) -> FlowDefinition:
    return FlowDefinition(
        version=1,
        nodes=[
            FlowNode(id="planner", agent_type="planner"),
            FlowNode(id="researcher", agent_type="researcher", manual_checkpoint=researcher_cp),
            FlowNode(id="reviewer", agent_type="reviewer", manual_checkpoint=reviewer_cp),
            FlowNode(id="executor", agent_type="executor"),
        ],
        edges=[
            FlowEdge(id="e1", source="planner", target="researcher"),
            FlowEdge(id="e2", source="researcher", target="reviewer"),
            FlowEdge(id="e3", source="reviewer", target="executor"),
        ],
    )


def _mock_transport(counts: dict[str, int], seen_prompts: list[str]):
    async def transport(api_key: str, model: str, prompt: str, meta):
        sys_p = (meta or {}).get("system_instruction", "")
        seen_prompts.append(prompt)
        if "Planner Agent" in sys_p:
            counts["planner"] = counts.get("planner", 0) + 1
            body = {
                "reasoning": "Planned.",
                "risk_level": "low",
                "payload": {
                    "goal": "Test",
                    "steps": [{"step_id": "s1", "title": "Check", "description": "Check", "risk_level": "low"}],
                    "assumptions": [],
                    "overall_risk_level": "low",
                },
            }
        elif "Researcher Agent" in sys_p:
            counts["researcher"] = counts.get("researcher", 0) + 1
            body = {
                "reasoning": "Researched.",
                "risk_level": "low",
                "payload": {
                    "findings": [{"topic": "Finding", "summary": f"Run #{counts['researcher']}", "source": "internal", "confidence": 0.9}],
                    "open_questions": [],
                    "tool_calls_used": 1,
                },
            }
        elif "Reviewer Agent" in sys_p:
            counts["reviewer"] = counts.get("reviewer", 0) + 1
            body = {
                "reasoning": "Low risk review.",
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
            counts["executor"] = counts.get("executor", 0) + 1
            body = {
                "reasoning": "Executed.",
                "risk_level": "low",
                "payload": {
                    "request_id": f"req_{counts['executor']}",
                    "action_executed": "Publish summary",
                    "status": "succeeded",
                    "result_summary": "Published summary cleanly.",
                    "idempotent": True,
                    "artifacts": [],
                },
            }
        return {"text": json.dumps(body), "usage": {"prompt_tokens": 10, "completion_tokens": 10}}

    return transport


async def test_manual_checkpoint_pauses_low_risk_non_executor_node():
    log = EventLog()
    store = StateStore()
    hitl = HITLGateEngine(event_log=log, state_store=store)
    counts: dict[str, int] = {}
    prompts: list[str] = []

    class ApproveOnce:
        def __init__(self):
            self.seen_nodes = []

        async def decide(self, ctx):
            self.seen_nodes.append(ctx.node_id)
            return {"decision": "approve", "decided_by": "user"}

    responder = ApproveOnce()
    client = GeminiClient(keys=["fake_cp_1"], event_log=log, transport=_mock_transport(counts, prompts))
    orch = Orchestrator(client, event_log=log, state_store=store, hitl_engine=hitl)
    state = await orch.run("Check checkpoint", run_id="r_cp", flow=_make_flow(researcher_cp=True), hitl_responder=responder)
    assert state.status == "completed"
    assert "researcher" in responder.seen_nodes
    assert any(e.event_type == "hitl_gate_paused" and e.data.get("manual_checkpoint") is True for e in log.get_by_run("r_cp"))


async def test_send_back_reruns_selected_node_and_downstream_only():
    log = EventLog()
    store = StateStore()
    hitl = HITLGateEngine(event_log=log, state_store=store)
    counts: dict[str, int] = {}
    prompts: list[str] = []

    class SendBackOnce:
        def __init__(self):
            self.sent = False

        async def decide(self, ctx):
            if not self.sent and ctx.node_id == "reviewer":
                self.sent = True
                return {
                    "decision": "send_back",
                    "decided_by": "user",
                    "feedback": "Include recent benchmark figures",
                    "rerun_from": "researcher",
                }
            return {"decision": "approve", "decided_by": "user"}

    client = GeminiClient(keys=["fake_sb_1"], event_log=log, transport=_mock_transport(counts, prompts))
    orch = Orchestrator(client, event_log=log, state_store=store, hitl_engine=hitl)
    state = await orch.run("Check send back", run_id="r_sb", flow=_make_flow(reviewer_cp=True), hitl_responder=SendBackOnce())
    assert state.status == "completed"
    # Planner ran ONCE (untouched); Researcher & Reviewer reran!
    assert counts["planner"] == 1
    assert counts["researcher"] == 2
    assert counts["reviewer"] == 2
    assert any("<human_feedback>" in p and "Include recent benchmark figures" in p for p in prompts)

    # Superseded events exist in EventLog
    assert any("superseded_by" in e.data for e in log.get_by_run("r_sb"))

    # Revision History appears in Technical Trace, NEVER in plain-language Results report
    tech_html = build_run_report_html(state.model_dump(mode="json"))
    results_html = build_results_report_html(state.model_dump(mode="json"))
    assert "Revision History" in tech_html
    assert "Revision 2" in tech_html
    assert "Revision History" not in results_html
    assert "superseded" not in results_html.lower()


async def test_max_reruns_per_node_stops_infinite_loop():
    log = EventLog()
    store = StateStore()
    hitl = HITLGateEngine(event_log=log, state_store=store)
    counts: dict[str, int] = {}
    prompts: list[str] = []

    class AlwaysSendBack:
        async def decide(self, ctx):
            return {
                "decision": "send_back",
                "decided_by": "user",
                "feedback": "Try again please",
                "rerun_from": "researcher",
            }

    client = GeminiClient(keys=["fake_loop_1"], event_log=log, transport=_mock_transport(counts, prompts))
    orch = Orchestrator(
        client,
        event_log=log,
        state_store=store,
        hitl_engine=hitl,
        budgets=RunBudgets(max_steps=20, max_reruns_per_node=2),
    )
    state = await orch.run("Infinite loop test", run_id="r_loop", flow=_make_flow(reviewer_cp=True), hitl_responder=AlwaysSendBack())
    assert state.status == "stopped_budget"
    assert "revised the maximum number of times" in (state.stop_reason or "")
