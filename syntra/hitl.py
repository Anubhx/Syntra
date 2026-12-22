"""Configurable Human-in-the-Loop (HITL) Gate Engine with manual checkpoints & send-back."""

from __future__ import annotations

import asyncio
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable, Literal, Protocol

import yaml
from pydantic import BaseModel, ConfigDict, Field

from syntra.contracts import RiskLevel, new_id, utc_now
from syntra.event_log import EventLog
from syntra.state import StateStore

if TYPE_CHECKING:
    from syntra.db import NeonDatabase

GateMode = Literal["auto", "gate"]
GateDecisionType = Literal["approve", "reject", "edit", "send_back", "auto_pass"]

DEFAULT_CONFIG_PATH = Path(__file__).resolve().parent.parent / "config" / "hitl_gates.yaml"


class GatePolicyConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    checkpoint: str = "before_executor"
    policies: dict[RiskLevel, GateMode] = Field(
        default_factory=lambda: {"low": "auto", "medium": "gate", "high": "gate"}
    )
    require_notes_on_reject: bool = True

    @classmethod
    def from_yaml(cls, path: Path = DEFAULT_CONFIG_PATH) -> "GatePolicyConfig":
        if not path.exists():
            return cls()
        raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        return cls.model_validate(raw)


class GateContext(BaseModel):
    model_config = ConfigDict(extra="forbid")

    gate_id: str = Field(default_factory=lambda: new_id("gate"))
    run_id: str
    checkpoint: str
    node_id: str | None = None
    manual_checkpoint: bool = False
    upstream_nodes: list[str] = Field(default_factory=list)
    risk_level: RiskLevel
    proposed_action: str
    reasoning: str
    budget_state: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime = Field(default_factory=utc_now)


class GateOutcome(BaseModel):
    model_config = ConfigDict(extra="forbid")

    gate_id: str
    run_id: str
    decision: GateDecisionType
    decided_by: str
    # From the verified session, when the session carries them. Never from the request body.
    decided_by_email: str | None = None
    session_id: str | None = None
    identity: Literal["verified_session", "policy"] | None = None
    edited_action: str | None = None
    feedback: str = ""
    rerun_from: str | None = None
    notes: str = ""
    decided_at: datetime = Field(default_factory=utc_now)
    context: GateContext


class HumanResponder(Protocol):
    async def decide(self, context: GateContext) -> dict[str, Any]:
        """Return dict with decision, decided_by, optional edited_action, feedback, rerun_from, notes."""


class ScriptedHumanResponder:
    """Headless test double supporting approve/reject/edit/send_back decisions."""

    def __init__(
        self,
        *,
        decision: Literal["approve", "reject", "edit", "send_back"],
        decided_by: str = "scripted_human",
        edited_action: str | None = None,
        feedback: str = "",
        rerun_from: str | None = None,
        notes: str = "",
    ) -> None:
        self.decision = decision
        self.decided_by = decided_by
        self.edited_action = edited_action
        self.feedback = feedback
        self.rerun_from = rerun_from
        self.notes = notes
        self.seen_contexts: list[GateContext] = []

    async def decide(self, context: GateContext) -> dict[str, Any]:
        self.seen_contexts.append(context)
        return {
            "decision": self.decision,
            "decided_by": self.decided_by,
            "edited_action": self.edited_action,
            "feedback": self.feedback,
            "rerun_from": self.rerun_from,
            "notes": self.notes,
        }


class HITLGateEngine:
    """Evaluates risk-tier policies + manual checkpoints, pauses only the affected run."""

    def __init__(
        self,
        *,
        config: GatePolicyConfig | None = None,
        config_path: Path = DEFAULT_CONFIG_PATH,
        event_log: EventLog | None = None,
        state_store: StateStore | None = None,
        db: "NeonDatabase | None" = None,
    ) -> None:
        self.config = config or GatePolicyConfig.from_yaml(config_path)
        self.event_log = event_log
        self.state_store = state_store
        self._db = db
        # Called when a run stops for a person, so the caller can free whatever it holds for it.
        self.on_pause: Callable[[str], None] | None = None
        self._pending: dict[str, GateContext] = {}
        self._waiters: dict[str, asyncio.Future[dict[str, Any] | GateOutcome]] = {}

    def pending_gates(self) -> list[GateContext]:
        return list(self._pending.values())

    def submit_decision(
        self,
        *,
        gate_id: str,
        decision: Literal["approve", "reject", "edit", "send_back"],
        decided_by: str = "human_operator",
        edited_action: str | None = None,
        feedback: str = "",
        rerun_from: str | None = None,
        notes: str = "",
    ) -> bool:
        if decision == "edit" and not (edited_action and edited_action.strip()):
            raise ValueError("edited_action must be non-empty when decision='edit'.")
        if decision == "send_back" and not feedback.strip():
            raise ValueError("feedback is mandatory when decision='send_back'.")
        fut = self._waiters.get(gate_id)
        if fut is None or fut.done():
            return False
        fut.set_result(
            {
                "decision": decision,
                "decided_by": decided_by,
                "edited_action": edited_action,
                "feedback": feedback.strip(),
                "rerun_from": rerun_from,
                "notes": notes,
            }
        )
        return True

    def deliver(self, outcome: GateOutcome) -> bool:
        """Hand an already recorded decision to the run waiting for it on this instance, if any."""
        fut = self._waiters.get(outcome.gate_id)
        if fut is None or fut.done():
            return False
        fut.set_result(outcome)
        return True

    @staticmethod
    def make_outcome(
        *,
        context: GateContext,
        decision: Literal["approve", "reject", "edit", "send_back"],
        decided_by: str,
        decided_by_email: str | None = None,
        session_id: str | None = None,
        identity: Literal["verified_session"] | None = None,
        edited_action: str | None = None,
        feedback: str = "",
        rerun_from: str | None = None,
        notes: str = "",
    ) -> GateOutcome:
        feedback = feedback.strip()
        return GateOutcome(
            gate_id=context.gate_id,
            run_id=context.run_id,
            decision=decision,
            decided_by=decided_by,
            decided_by_email=decided_by_email,
            session_id=session_id,
            identity=identity,
            edited_action=edited_action,
            feedback=feedback,
            rerun_from=(rerun_from or context.node_id) if decision == "send_back" else None,
            notes=notes or feedback,
            context=context,
        )

    def log_decision(self, outcome: GateOutcome) -> None:
        self._log(
            outcome.run_id,
            "hitl_gate_decision",
            f"HITL gate decided '{outcome.decision}' by {outcome.decided_by_email or outcome.decided_by}",
            outcome.model_dump(mode="json"),
        )

    def _keep(self, outcome: GateOutcome) -> None:
        if self.state_store is not None:
            self.state_store.record_outcome(outcome.model_dump(mode="json"))
        elif self._db is not None:
            self._db.insert_hitl_outcome(outcome.model_dump(mode="json"))

    def _log(self, run_id: str, event_type: str, message: str, data: dict[str, Any]) -> None:
        if self.event_log is not None:
            self.event_log.append(
                run_id=run_id,
                event_type=event_type,  # type: ignore[arg-type]
                agent="orchestrator",
                message=message,
                data=data,
            )

    async def evaluate(
        self,
        *,
        run_id: str,
        risk_level: RiskLevel,
        proposed_action: str,
        reasoning: str,
        budget_state: dict[str, Any],
        reviewer_requires_hitl: bool = False,
        force_gate: bool = False,
        node_id: str | None = None,
        upstream_nodes: list[str] | None = None,
        responder: HumanResponder | None = None,
    ) -> GateOutcome:
        context = GateContext(
            run_id=run_id,
            checkpoint=f"manual:{node_id}" if force_gate and node_id else self.config.checkpoint,
            node_id=node_id,
            manual_checkpoint=force_gate,
            upstream_nodes=list(upstream_nodes or []),
            risk_level=risk_level,
            proposed_action=proposed_action,
            reasoning=reasoning,
            budget_state=budget_state,
        )
        mode = self.config.policies.get(risk_level, "gate")
        should_gate = reviewer_requires_hitl or force_gate or (mode == "gate")

        if not should_gate:
            outcome = GateOutcome(
                gate_id=context.gate_id,
                run_id=run_id,
                decision="auto_pass",
                decided_by="policy:auto",
                identity="policy",
                notes=f"Auto-passed per hitl_gates policy for risk_level={risk_level}.",
                context=context,
            )
            self._log(
                run_id,
                "hitl_gate_auto_passed",
                f"HITL gate auto-passed ({risk_level} risk)",
                outcome.model_dump(mode="json"),
            )
            self._keep(outcome)
            return outcome

        self._pending[context.gate_id] = context
        if self.state_store is not None:
            try:
                self.state_store.update(
                    run_id,
                    writer="orchestrator",
                    status="awaiting_hitl",
                    pending_gate=context.model_dump(mode="json"),
                )
            except KeyError:
                pass

        self._log(
            run_id,
            "hitl_gate_paused",
            f"Run paused at {'manual checkpoint' if force_gate else 'HITL gate'} ({risk_level} risk): {proposed_action}",
            context.model_dump(mode="json"),
        )

        try:
            if responder is not None:
                raw_decision = await responder.decide(context)
            else:
                loop = asyncio.get_running_loop()
                fut: asyncio.Future[dict[str, Any] | GateOutcome] = loop.create_future()
                self._waiters[context.gate_id] = fut
                if self.on_pause is not None:
                    self.on_pause(run_id)
                raw_decision = await fut
        finally:
            self._pending.pop(context.gate_id, None)
            self._waiters.pop(context.gate_id, None)

        if isinstance(raw_decision, GateOutcome):
            return raw_decision  # recorded when the gate was claimed

        decision = raw_decision["decision"]
        decided_by = raw_decision.get("decided_by", "human_operator")
        edited_action = raw_decision.get("edited_action")
        feedback = str(raw_decision.get("feedback", "")).strip()
        rerun_from = raw_decision.get("rerun_from")
        notes = raw_decision.get("notes", "")

        if decision == "edit" and not (edited_action and edited_action.strip()):
            raise ValueError("decision='edit' requires a non-empty edited_action.")
        if decision == "send_back" and not feedback:
            raise ValueError("feedback is mandatory when decision='send_back'.")

        outcome = self.make_outcome(
            context=context,
            decision=decision,
            decided_by=decided_by,
            edited_action=edited_action,
            feedback=feedback,
            rerun_from=rerun_from,
            notes=notes,
        )
        self.log_decision(outcome)
        self._keep(outcome)
        return outcome
