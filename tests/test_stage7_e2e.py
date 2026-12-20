"""Stage 7 end-to-end scenario test: simulated 429 key rotation + HITL gate + cost tracking + replay."""

from __future__ import annotations

import json
import logging

from syntra.cost import UsageTracker
from syntra.event_log import EventLog
from syntra.gemini_client import GeminiClient, RateLimitError
from syntra.hitl import HITLGateEngine, ScriptedHumanResponder
from syntra.observability import JsonLogFormatter, format_run_replay
from syntra.orchestrator import Orchestrator
from syntra.state import StateStore


async def test_realistic_e2e_with_key_rotation_hitl_usage_and_replay():
    log = EventLog()
    store = StateStore()
    usage = UsageTracker()
    hitl = HITLGateEngine(event_log=log, state_store=store)
    rotated = [False]

    async def transport(api_key: str, model: str, prompt: str, meta):
        sys_prompt = (meta or {}).get("system_instruction", "")
        if "Planner Agent" in sys_prompt and not rotated[0]:
            rotated[0] = True
            raise RateLimitError("HTTP 429 RESOURCE_EXHAUSTED")

        if "Planner Agent" in sys_prompt:
            agent = "planner"
            data = {
                "reasoning": "Rotating webhook signing secrets impacts live integrations.",
                "risk_level": "high",
                "payload": {
                    "goal": "Rotate production webhook secret",
                    "steps": [
                        {
                            "step_id": "s1",
                            "title": "Audit active webhooks",
                            "description": "List endpoints receiving signed webhooks",
                            "risk_level": "low",
                            "tool_hint": "list_webhooks",
                        },
                        {
                            "step_id": "s2",
                            "title": "Promote dual-secret window",
                            "description": "Enable new secret alongside old secret for 24h",
                            "risk_level": "high",
                            "tool_hint": "update_secret",
                        },
                    ],
                    "assumptions": ["Consumers verify HMAC-SHA256"],
                    "overall_risk_level": "high",
                },
            }
        elif "Researcher Agent" in sys_prompt:
            agent = "researcher"
            data = {
                "reasoning": "Verified dual-secret grace period avoids dropped events.",
                "risk_level": "medium",
                "payload": {
                    "findings": [
                        {
                            "topic": "Grace period",
                            "summary": "24-hour dual-secret validation prevents webhook downtime.",
                            "source": "runbook",
                            "confidence": 0.94,
                        }
                    ],
                    "open_questions": [],
                    "tool_calls_used": 1,
                },
            }
        elif "Reviewer Agent" in sys_prompt:
            agent = "reviewer"
            data = {
                "reasoning": "High-risk production secret rotation must pause at HITL gate.",
                "risk_level": "high",
                "payload": {
                    "approved": False,
                    "requires_hitl": True,
                    "risk_level": "high",
                    "concerns": ["Live webhook authentication depends on this secret"],
                    "proposed_action": "Enable dual-secret signing window for 24h",
                    "recommended_edits": ["Start with staging webhook first"],
                },
            }
        else:
            agent = "executor"
            data = {
                "reasoning": "Executed human-approved staging-first rollout idempotently.",
                "risk_level": "high",
                "payload": {
                    "request_id": "req_stage7_01",
                    "action_executed": "Enable dual-secret signing window on staging first",
                    "status": "succeeded",
                    "result_summary": "Staging dual-secret window enabled cleanly.",
                    "idempotent": True,
                    "artifacts": ["webhook-rotation-receipt.json"],
                },
            }

        usage.record(run_id="run_stage7", agent=agent, prompt_tokens=120, completion_tokens=90)
        return {"text": json.dumps(data), "usage": {"prompt_tokens": 120, "completion_tokens": 90}}

    client = GeminiClient(
        keys=["fake_s7_key_1111", "fake_s7_key_2222"],
        model="gemini-3.5-flash-lite",
        event_log=log,
        transport=transport,
    )
    orch = Orchestrator(client, event_log=log, state_store=store, hitl_engine=hitl)
    responder = ScriptedHumanResponder(
        decision="edit",
        decided_by="sre_lead",
        edited_action="Enable dual-secret signing window on staging first",
        notes="Prefer staged rollout before production",
    )

    state = await orch.run("Rotate production webhook secret", run_id="run_stage7", hitl_responder=responder)
    assert state.status == "completed"

    event_types = [e.event_type for e in log.get_by_run("run_stage7")]
    assert "key_rotation" in event_types
    assert "hitl_gate_paused" in event_types
    assert "hitl_gate_decision" in event_types
    assert "run_completed" in event_types

    snap = usage.snapshot_run("run_stage7")
    assert snap["total_calls"] == 4
    assert snap["total_tokens"] == 840
    assert set(snap["by_agent"].keys()) == {"planner", "researcher", "reviewer", "executor"}

    transcript = format_run_replay(log, "run_stage7")
    assert "Replay trace for run_stage7" in transcript
    assert "key_rotation" in transcript
    assert "hitl_gate_decision" in transcript

    formatter = JsonLogFormatter()
    record = logging.LogRecord("syntra.test", logging.INFO, __file__, 1, "test log line", (), None)
    parsed = json.loads(formatter.format(record))
    assert parsed["message"] == "test log line"
    assert parsed["level"] == "INFO"
