"""Typed Pydantic v2 message contracts for all inter-agent handoffs in Syntra."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

AgentName = Literal["planner", "researcher", "reviewer", "executor", "orchestrator"]
RiskLevel = Literal["low", "medium", "high"]
MessageType = Literal[
    "goal_submitted",
    "plan_proposed",
    "research_completed",
    "review_completed",
    "gate_requested",
    "gate_decision",
    "execution_completed",
    "degraded_fallback",
    "run_completed",
    "run_stopped",
]


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def new_id(prefix: str = "msg") -> str:
    return f"{prefix}_{uuid4().hex[:12]}"


class PlanStep(BaseModel):
    model_config = ConfigDict(extra="forbid")

    step_id: str = Field(..., min_length=1)
    title: str = Field(..., min_length=1)
    description: str = Field(..., min_length=1)
    risk_level: RiskLevel
    tool_hint: str | None = None


DeliverableType = Literal["list", "summary", "yes_no", "comparison"]


class PlanProposedPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    goal: str = Field(..., min_length=1)
    steps: list[PlanStep] = Field(..., min_length=1)
    assumptions: list[str] = Field(default_factory=list)
    overall_risk_level: RiskLevel
    deliverable_type: DeliverableType = "summary"
    required_item_fields: list[str] = Field(default_factory=list)


class ResearchFinding(BaseModel):
    model_config = ConfigDict(extra="forbid")

    topic: str = Field(..., min_length=1)
    summary: str = Field(..., min_length=1)
    source: str = Field(..., min_length=1)
    confidence: float = Field(..., ge=0.0, le=1.0)


class ResearchCompletedPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    findings: list[ResearchFinding] = Field(..., min_length=1)
    open_questions: list[str] = Field(default_factory=list)
    tool_calls_used: int = Field(default=0, ge=0)


class ReviewCompletedPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    approved: bool
    requires_hitl: bool
    risk_level: RiskLevel
    concerns: list[str] = Field(default_factory=list)
    proposed_action: str = Field(..., min_length=1)
    recommended_edits: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def high_risk_must_require_hitl(self) -> "ReviewCompletedPayload":
        if self.risk_level == "high" and not self.requires_hitl:
            raise ValueError(
                "High-risk reviews must set requires_hitl=True and cannot auto-approve."
            )
        return self


class GateDecisionPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    gate_id: str = Field(..., min_length=1)
    decision: Literal["approve", "reject", "edit", "auto_pass"]
    decided_by: str = Field(..., min_length=1)
    proposed_action: str = Field(..., min_length=1)
    edited_action: str | None = None
    notes: str = ""

    @model_validator(mode="after")
    def edit_requires_edited_action(self) -> "GateDecisionPayload":
        if self.decision == "edit" and not (self.edited_action and self.edited_action.strip()):
            raise ValueError("decision='edit' requires a non-empty edited_action.")
        return self


class ExecutionCompletedPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    request_id: str = Field(..., min_length=1)
    action_executed: str = Field(..., min_length=1)
    status: Literal["succeeded", "skipped", "failed"]
    result_summary: str = Field(..., min_length=1)
    idempotent: bool = True
    artifacts: list[str] = Field(default_factory=list)
    items: list[dict[str, Any]] = Field(default_factory=list)
    grounded: bool = True


def validate_deliverable_shape(plan_payload: dict[str, Any], exec_payload: dict[str, Any]) -> None:
    """Hard-boundary check: reject Executor output that fails Planner's declared deliverable shape."""
    dtype = plan_payload.get("deliverable_type", "summary")
    required_fields = plan_payload.get("required_item_fields") or []
    if dtype == "list":
        items = exec_payload.get("items") or []
        if not isinstance(items, list) or len(items) == 0:
            raise ValueError(
                "Deliverable shape mismatch: deliverable_type='list' requires non-empty items."
            )
        for idx, item in enumerate(items):
            if not isinstance(item, dict):
                raise ValueError(f"Deliverable list item #{idx} must be an object.")
            for field in required_fields:
                val = item.get(field)
                if val is None or not str(val).strip():
                    raise ValueError(
                        f"Deliverable list item #{idx} is missing required field '{field}'."
                    )


class DegradedFallbackPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    failed_agent: AgentName
    reason: str = Field(..., min_length=1)
    attempts: int = Field(..., ge=1)
    safe_action: Literal["flag_for_human_review", "halt_run"] = "flag_for_human_review"
    raw_error: str | None = None


PAYLOAD_MODELS: dict[str, type[BaseModel]] = {
    "plan_proposed": PlanProposedPayload,
    "research_completed": ResearchCompletedPayload,
    "review_completed": ReviewCompletedPayload,
    "gate_decision": GateDecisionPayload,
    "execution_completed": ExecutionCompletedPayload,
    "degraded_fallback": DegradedFallbackPayload,
}


class AgentMessage(BaseModel):
    """Canonical typed envelope for every message exchanged in Syntra."""

    model_config = ConfigDict(extra="forbid")

    id: str = Field(default_factory=lambda: new_id("msg"), min_length=1)
    from_agent: AgentName
    to_agent: AgentName
    type: MessageType
    payload: dict[str, Any]
    reasoning: str = Field(..., min_length=1)
    risk_level: RiskLevel
    timestamp: datetime = Field(default_factory=utc_now)
    parent_id: str | None = None

    @field_validator("reasoning")
    @classmethod
    def reasoning_not_blank(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("reasoning must be non-empty human-readable text.")
        return stripped

    @model_validator(mode="after")
    def validate_typed_payload(self) -> "AgentMessage":
        schema = PAYLOAD_MODELS.get(self.type)
        if schema is not None:
            validated = schema.model_validate(self.payload)
            self.payload = validated.model_dump()
        return self
