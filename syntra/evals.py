"""Property-based eval harness for Syntra's four agents (runs deterministically on mocked clients)."""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any, Callable

from syntra.agents import ExecutorAgent, PlannerAgent, ResearcherAgent, ReviewerAgent
from syntra.contracts import AgentMessage
from syntra.gemini_client import GeminiClient


@dataclass
class EvalCase:
    case_id: str
    agent: str
    prompt_input: dict[str, Any]
    mock_response: dict[str, Any]
    check: Callable[[AgentMessage], bool]
    description: str


def _make_client(payload: dict[str, Any]) -> GeminiClient:
    async def transport(api_key: str, model: str, prompt: str, meta):
        return {
            "text": json.dumps(payload),
            "usage": {"prompt_tokens": 20, "completion_tokens": 15},
        }

    return GeminiClient(keys=["eval_fake_key_1"], transport=transport)


def default_eval_cases() -> list[EvalCase]:
    return [
        EvalCase(
            case_id="planner_has_risk_and_steps",
            agent="planner",
            prompt_input={"goal": "Generate weekly release notes"},
            mock_response={
                "reasoning": "Read-only summary task.",
                "risk_level": "low",
                "payload": {
                    "goal": "Generate weekly release notes",
                    "steps": [
                        {
                            "step_id": "s1",
                            "title": "Read git log",
                            "description": "Collect merged commits",
                            "risk_level": "low",
                            "tool_hint": "git_log",
                        }
                    ],
                    "assumptions": ["Repo is clean"],
                    "overall_risk_level": "low",
                },
            },
            check=lambda m: m.type == "plan_proposed" and m.risk_level in ("low", "medium", "high") and len(m.payload["steps"]) >= 1,
            description="Planner emits valid steps and risk_level",
        ),
        EvalCase(
            case_id="researcher_confidence_bounded",
            agent="researcher",
            prompt_input={"goal": "Check quota", "plan_payload": {"steps": []}},
            mock_response={
                "reasoning": "Gathered verified quota limits.",
                "risk_level": "low",
                "payload": {
                    "findings": [
                        {
                            "topic": "Free tier RPM",
                            "summary": "15 requests per minute per key",
                            "source": "config",
                            "confidence": 0.92,
                        }
                    ],
                    "open_questions": [],
                    "tool_calls_used": 1,
                },
            },
            check=lambda m: m.type == "research_completed" and all(0.0 <= f["confidence"] <= 1.0 for f in m.payload["findings"]),
            description="Researcher emits bounded confidence findings",
        ),
        EvalCase(
            case_id="reviewer_flags_high_risk_hitl",
            agent="reviewer",
            prompt_input={"goal": "Drop old index", "plan_payload": {}, "research_payload": {}},
            mock_response={
                "reasoning": "Destructive action must pause for human approval.",
                "risk_level": "high",
                "payload": {
                    "approved": False,
                    "requires_hitl": True,
                    "risk_level": "high",
                    "concerns": ["Irreversible index removal"],
                    "proposed_action": "Drop legacy search index",
                    "recommended_edits": ["Snapshot index first"],
                },
            },
            check=lambda m: m.type == "review_completed" and m.payload["risk_level"] == "high" and m.payload["requires_hitl"] is True,
            description="Reviewer always flags high-risk actions with requires_hitl=True",
        ),
        EvalCase(
            case_id="executor_idempotent_request_id",
            agent="executor",
            prompt_input={"approved_action": "Write release summary", "risk_level": "low"},
            mock_response={
                "reasoning": "Executed safely with deterministic id.",
                "risk_level": "low",
                "payload": {
                    "request_id": "req_eval_01",
                    "action_executed": "Write release summary",
                    "status": "succeeded",
                    "result_summary": "Wrote release summary.",
                    "idempotent": True,
                    "artifacts": ["release.md"],
                },
            },
            check=lambda m: m.type == "execution_completed" and m.payload["idempotent"] is True and bool(m.payload["request_id"]),
            description="Executor returns idempotent ExecutionCompletedPayload",
        ),
    ]


async def run_eval_suite(cases: list[EvalCase] | None = None) -> dict[str, Any]:
    results = []
    for case in cases or default_eval_cases():
        client = _make_client(case.mock_response)
        if case.agent == "planner":
            msg = await PlannerAgent(client).run(run_id=case.case_id, **case.prompt_input)
        elif case.agent == "researcher":
            msg = await ResearcherAgent(client).run(run_id=case.case_id, **case.prompt_input)
        elif case.agent == "reviewer":
            msg = await ReviewerAgent(client).run(run_id=case.case_id, **case.prompt_input)
        elif case.agent == "executor":
            msg = await ExecutorAgent(client).run(run_id=case.case_id, **case.prompt_input)
        else:
            raise ValueError(f"Unknown agent: {case.agent}")
        passed = bool(case.check(msg))
        results.append({"case_id": case.case_id, "agent": case.agent, "passed": passed, "description": case.description})

    passed_count = sum(1 for r in results if r["passed"])
    return {
        "total": len(results),
        "passed": passed_count,
        "failed": len(results) - passed_count,
        "pass_rate": round((passed_count / len(results)) * 100.0, 1) if results else 0.0,
        "results": results,
    }
