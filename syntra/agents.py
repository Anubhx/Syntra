"""Four Syntra agents with versioned prompts, schema validation, retry, and safe degradation."""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from syntra.contracts import (
    AgentMessage,
    AgentName,
    DegradedFallbackPayload,
    MessageType,
    RiskLevel,
)
from syntra.event_log import EventLog
from syntra.gemini_client import GeminiClient
from syntra.security import fence_evidence, scrub_secrets_from_text

PROMPTS_DIR = Path(__file__).resolve().parent.parent / "prompts"


def load_prompt_template(agent: str, version: str = "v1") -> str:
    path = PROMPTS_DIR / agent / f"{version}.md"
    if not path.exists():
        raise FileNotFoundError(f"Prompt template not found: {path}")
    return path.read_text(encoding="utf-8")


def extract_json_object(raw_text: str) -> dict[str, Any]:
    """Extract a JSON object from model text, tolerating optional markdown code fences."""
    cleaned = raw_text.strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned)
        cleaned = re.sub(r"\s*```$", "", cleaned)
    try:
        parsed = json.loads(cleaned)
    except json.JSONDecodeError:
        match = re.search(r"\{.*\}", cleaned, flags=re.DOTALL)
        if not match:
            raise ValueError("Model output did not contain a valid JSON object.")
        parsed = json.loads(match.group(0))
    if not isinstance(parsed, dict):
        raise ValueError("Parsed JSON root must be an object.")
    return parsed


class SyntraAgent:
    """Base agent enforcing contract validation, one corrective retry, and safe degradation."""

    name: AgentName
    prompt_version: str = "v1"

    def __init__(
        self,
        client: GeminiClient,
        *,
        event_log: EventLog | None = None,
        prompt_version: str = "v1",
    ) -> None:
        self.client = client
        self.event_log = event_log
        self.prompt_version = prompt_version
        self.system_prompt = load_prompt_template(self.name, self.prompt_version)

    def _log(
        self,
        run_id: str,
        event_type: str,
        message: str,
        data: dict[str, Any] | None = None,
    ) -> None:
        if self.event_log is not None:
            self.event_log.append(
                run_id=run_id,
                event_type=event_type,  # type: ignore[arg-type]
                agent=self.name,
                message=message,
                data=data or {},
            )

    async def invoke_contract(
        self,
        *,
        run_id: str,
        to_agent: AgentName,
        msg_type: MessageType,
        prompt: str,
        parent_id: str | None = None,
        default_risk_level: RiskLevel = "medium",
    ) -> AgentMessage:
        current_prompt = prompt
        last_error = ""

        for attempt in (1, 2):
            result = await self.client.generate(
                current_prompt,
                system_instruction=self.system_prompt,
                run_id=run_id,
                agent=self.name,
                response_mime_type="application/json",
            )
            raw_text = str(result.get("text", ""))
            try:
                envelope = extract_json_object(raw_text)
                reasoning = str(envelope.get("reasoning", "")).strip()
                risk_level = envelope.get("risk_level", default_risk_level)
                payload = envelope.get("payload", envelope)
                msg = AgentMessage(
                    from_agent=self.name,
                    to_agent=to_agent,
                    type=msg_type,
                    payload=payload,
                    reasoning=reasoning,
                    risk_level=risk_level,
                    parent_id=parent_id,
                )
                return msg
            except (ValueError, ValidationError) as exc:
                last_error = scrub_secrets_from_text(str(exc))
                self._log(
                    run_id,
                    "schema_validation_failed",
                    f"{self.name} output failed schema validation (attempt {attempt}/2)",
                    {"attempt": attempt, "error": last_error[:300]},
                )
                if attempt == 1:
                    current_prompt = (
                        f"{prompt}\n\n"
                        f"CORRECTIVE RETRY: Your previous response failed schema validation with:\n"
                        f"{last_error}\n"
                        f"Return ONLY a valid JSON object matching the required schema."
                    )

        # Graceful degradation: never pass invalid data downstream
        degraded_payload = DegradedFallbackPayload(
            failed_agent=self.name,
            reason=f"{self.name} output failed schema validation after corrective retry.",
            attempts=2,
            safe_action="flag_for_human_review",
            raw_error=last_error[:300],
        )
        self._log(
            run_id,
            "degraded_fallback",
            f"{self.name} degraded safely to flag_for_human_review after 2 invalid attempts",
            {"reason": degraded_payload.reason, "safe_action": degraded_payload.safe_action},
        )
        return AgentMessage(
            from_agent=self.name,
            to_agent="orchestrator",
            type="degraded_fallback",
            payload=degraded_payload.model_dump(),
            reasoning=degraded_payload.reason,
            risk_level="high",
            parent_id=parent_id,
        )


class PlannerAgent(SyntraAgent):
    name: AgentName = "planner"

    async def run(self, *, run_id: str, goal: str, parent_id: str | None = None) -> AgentMessage:
        prompt = f"User goal:\n{goal}\n\nProduce a structured execution plan JSON."
        return await self.invoke_contract(
            run_id=run_id,
            to_agent="researcher",
            msg_type="plan_proposed",
            prompt=prompt,
            parent_id=parent_id,
        )


class ResearcherAgent(SyntraAgent):
    name: AgentName = "researcher"

    async def run(
        self,
        *,
        run_id: str,
        goal: str,
        plan_payload: dict[str, Any],
        raw_evidence: list[dict[str, Any]] | None = None,
        parent_id: str | None = None,
    ) -> AgentMessage:
        evidence_block = (
            f"\n\nREAL raw search results (ground your findings and URLs strictly in these — do NOT invent URLs):\n"
            f"{fence_evidence(raw_evidence)}\n"
            if raw_evidence
            else "\n\nNo external search results were returned.\n"
        )
        prompt = (
            f"User goal:\n{goal}\n\n"
            f"Proposed plan:\n{json.dumps(plan_payload, indent=2)}"
            f"{evidence_block}\n"
            "Return factual findings, confidence scores, source URLs, and open questions as JSON."
        )
        return await self.invoke_contract(
            run_id=run_id,
            to_agent="reviewer",
            msg_type="research_completed",
            prompt=prompt,
            parent_id=parent_id,
        )


class ReviewerAgent(SyntraAgent):
    name: AgentName = "reviewer"

    async def run(
        self,
        *,
        run_id: str,
        goal: str,
        plan_payload: dict[str, Any],
        research_payload: dict[str, Any],
        parent_id: str | None = None,
    ) -> AgentMessage:
        prompt = (
            f"User goal:\n{goal}\n\n"
            f"Plan:\n{json.dumps(plan_payload, indent=2)}\n\n"
            f"Research findings:\n{json.dumps(research_payload, indent=2)}\n\n"
            "Review constraints, set final risk_level, and decide requires_hitl as JSON."
        )
        return await self.invoke_contract(
            run_id=run_id,
            to_agent="executor",
            msg_type="review_completed",
            prompt=prompt,
            parent_id=parent_id,
        )


class ExecutorAgent(SyntraAgent):
    name: AgentName = "executor"

    @staticmethod
    def build_request_id(run_id: str, action: str) -> str:
        digest = hashlib.sha256(f"{run_id}:{action}".encode("utf-8")).hexdigest()[:10]
        return f"req_{digest}"

    async def run(
        self,
        *,
        run_id: str,
        approved_action: str,
        risk_level: RiskLevel,
        research_payload: dict[str, Any] | None = None,
        raw_evidence: list[dict[str, Any]] | None = None,
        plan_payload: dict[str, Any] | None = None,
        parent_id: str | None = None,
    ) -> AgentMessage:
        request_id = self.build_request_id(run_id, approved_action)
        dtype = (plan_payload or {}).get("deliverable_type", "summary")
        req_fields = (plan_payload or {}).get("required_item_fields") or []
        schema_hint = ""
        if dtype == "list":
            schema_hint = (
                f"\n\nDELIVERABLE REQUIREMENT: deliverable_type='list'. "
                f"Populate payload.items as a JSON array where EVERY object includes non-empty fields: {req_fields}. "
                "Copy exact real URLs from raw search results below; never invent placeholder URLs."
            )
        evidence_block = (
            f"\n\nRaw search evidence (use exact titles and URLs):\n{fence_evidence(raw_evidence)}\n"
            if raw_evidence
            else ""
        )
        context_block = (
            f"\n\nVerified Researcher findings to base your output on (do NOT invent different items):\n"
            f"{json.dumps(research_payload, indent=2)}\n"
            if research_payload
            else ""
        )
        prompt = (
            f"Approved action to execute:\n{approved_action}\n\n"
            f"Risk level: {risk_level}\n"
            f"Deterministic idempotent request_id: {request_id}"
            f"{schema_hint}"
            f"{evidence_block}"
            f"{context_block}\n\n"
            "Return ExecutionCompletedPayload JSON grounded strictly in the real evidence above."
        )
        return await self.invoke_contract(
            run_id=run_id,
            to_agent="orchestrator",
            msg_type="execution_completed",
            prompt=prompt,
            parent_id=parent_id,
            default_risk_level=risk_level,
        )
