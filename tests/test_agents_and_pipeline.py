"""Tests for Stage 4: versioned prompts, four agents, eval harness, graceful degradation, and full pipeline."""

from __future__ import annotations

import json

from syntra.agents import PlannerAgent
from syntra.evals import run_eval_suite
from syntra.event_log import EventLog
from syntra.gemini_client import GeminiClient
from syntra.orchestrator import Orchestrator


def _pipeline_transport(system_responses: dict[str, list[str]]):
    call_idx: dict[str, int] = {}

    async def transport(api_key: str, model: str, prompt: str, meta):
        sys_prompt = (meta or {}).get("system_instruction", "")
        role = "planner"
        for candidate in ("Researcher Agent", "Reviewer Agent", "Executor Agent", "Planner Agent"):
            if candidate in sys_prompt:
                role = candidate.split()[0].lower()
                break
        seq = call_idx.get(role, 0)
        call_idx[role] = seq + 1
        options = system_responses[role]
        text = options[min(seq, len(options) - 1)]
        return {"text": text, "usage": {"prompt_tokens": 25, "completion_tokens": 20}}

    return transport


async def test_eval_suite_passes_100_percent():
    summary = await run_eval_suite()
    assert summary["failed"] == 0
    assert summary["pass_rate"] == 100.0
    assert summary["total"] == 4


async def test_agent_corrective_retry_recovers_from_bad_json():
    log = EventLog()
    responses = [
        "not valid json at all",
        json.dumps(
            {
                "reasoning": "Recovered plan after retry.",
                "risk_level": "low",
                "payload": {
                    "goal": "List files",
                    "steps": [
                        {
                            "step_id": "s1",
                            "title": "Read directory",
                            "description": "Inspect workspace files",
                            "risk_level": "low",
                        }
                    ],
                    "assumptions": [],
                    "overall_risk_level": "low",
                },
            }
        ),
    ]
    idx = [0]

    async def transport(api_key: str, model: str, prompt: str, meta):
        out = responses[idx[0]]
        idx[0] += 1
        return {"text": out, "usage": {"prompt_tokens": 10, "completion_tokens": 10}}

    client = GeminiClient(keys=["fake_key_r1"], event_log=log, transport=transport)
    msg = await PlannerAgent(client, event_log=log).run(run_id="run_retry", goal="List files")
    assert msg.type == "plan_proposed"
    assert any(e.event_type == "schema_validation_failed" for e in log.get_by_run("run_retry"))


async def test_agent_degrades_safely_after_two_invalid_outputs():
    log = EventLog()

    async def bad_transport(api_key: str, model: str, prompt: str, meta):
        return {"text": "{bad json", "usage": {"prompt_tokens": 5, "completion_tokens": 5}}

    client = GeminiClient(keys=["fake_key_d1"], event_log=log, transport=bad_transport)
    msg = await PlannerAgent(client, event_log=log).run(run_id="run_deg", goal="Impossible task")
    assert msg.type == "degraded_fallback"
    assert msg.payload["safe_action"] == "flag_for_human_review"
    assert any(e.event_type == "degraded_fallback" for e in log.get_by_run("run_deg"))


async def test_full_mocked_pipeline_end_to_end_ordered_trace():
    log = EventLog()
    responses = {
        "planner": [
            json.dumps(
                {
                    "reasoning": "Simple low-risk summary.",
                    "risk_level": "low",
                    "payload": {
                        "goal": "Summarize changelog",
                        "steps": [
                            {
                                "step_id": "s1",
                                "title": "Read commits",
                                "description": "Collect recent git commits",
                                "risk_level": "low",
                            }
                        ],
                        "assumptions": ["Git repo available"],
                        "overall_risk_level": "low",
                    },
                }
            )
        ],
        "researcher": [
            json.dumps(
                {
                    "reasoning": "Collected commit metadata.",
                    "risk_level": "low",
                    "payload": {
                        "findings": [
                            {
                                "topic": "Commits",
                                "summary": "3 stage commits found",
                                "source": "git",
                                "confidence": 0.99,
                            }
                        ],
                        "open_questions": [],
                        "tool_calls_used": 1,
                    },
                }
            )
        ],
        "reviewer": [
            json.dumps(
                {
                    "reasoning": "No destructive actions.",
                    "risk_level": "low",
                    "payload": {
                        "approved": True,
                        "requires_hitl": False,
                        "risk_level": "low",
                        "concerns": [],
                        "proposed_action": "Write changelog summary",
                        "recommended_edits": [],
                    },
                }
            )
        ],
        "executor": [
            json.dumps(
                {
                    "reasoning": "Executed approved summary write.",
                    "risk_level": "low",
                    "payload": {
                        "request_id": "req_e2e_1",
                        "action_executed": "Write changelog summary",
                        "status": "succeeded",
                        "result_summary": "Wrote 3-line changelog summary.",
                        "idempotent": True,
                        "artifacts": ["changelog-summary.md"],
                    },
                }
            )
        ],
    }

    client = GeminiClient(keys=["fake_pipe_1"], event_log=log, transport=_pipeline_transport(responses))
    orch = Orchestrator(client, event_log=log)
    state = await orch.run("Summarize changelog", run_id="run_e2e")
    assert state.status == "completed"
    assert [m.type for m in state.messages] == [
        "plan_proposed",
        "research_completed",
        "review_completed",
        "execution_completed",
    ]
    seqs = [e.seq for e in log.get_by_run("run_e2e")]
    assert seqs == list(range(1, len(seqs) + 1))
