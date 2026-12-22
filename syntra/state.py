"""Single-writer Shared State store for Syntra runs and versioned per-session flows."""

from __future__ import annotations

from datetime import datetime
from threading import Lock
from typing import TYPE_CHECKING, Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from syntra.contracts import AgentMessage, RiskLevel, new_id, utc_now

if TYPE_CHECKING:
    from syntra.db import NeonDatabase

RunStatus = Literal[
    "pending",
    "running",
    "awaiting_hitl",
    "completed",
    "rejected",
    "stopped_budget",
    "degraded",
    "failed",
]


class RunState(BaseModel):
    model_config = ConfigDict(extra="forbid")

    run_id: str = Field(default_factory=lambda: new_id("run"))
    user_id: str | None = None
    goal: str = Field(..., min_length=1)
    status: RunStatus = "pending"
    active_agent: str | None = None
    risk_level: RiskLevel = "low"
    steps_taken: int = 0
    tool_calls_by_agent: dict[str, int] = Field(default_factory=dict)
    flow_definition: dict[str, Any] | None = None
    plan: dict[str, Any] | None = None
    research: dict[str, Any] | None = None
    raw_evidence: list[dict[str, Any]] = Field(default_factory=list)
    grounded: bool = True
    review: dict[str, Any] | None = None
    verification: dict[str, Any] | None = None
    execution: dict[str, Any] | None = None
    pending_gate: dict[str, Any] | None = None
    revisions: list[dict[str, Any]] = Field(default_factory=list)
    messages: list[AgentMessage] = Field(default_factory=list)
    created_at: datetime = Field(default_factory=utc_now)
    updated_at: datetime = Field(default_factory=utc_now)
    stop_reason: str | None = None


class FlowConflict(Exception):
    """The workflow was saved by someone else after this copy was loaded."""


class StateStore:
    """Only the Orchestrator may mutate state; agents read immutable snapshots."""

    def __init__(self, *, db: "NeonDatabase | None" = None) -> None:
        self._db = db
        self._runs: dict[str, RunState] = {}
        self._flows: dict[str, dict[str, Any]] = {}
        self._claim_lock = Lock()
        self._flow_lock = Lock()
        if self._db is not None:
            for raw in self._db.list_runs():
                state = RunState.model_validate(raw)
                self._runs[state.run_id] = state

    def save_flow(
        self,
        session_id: str,
        flow_dict: dict[str, Any],
        *,
        base_version: int | None,
        writer: str = "orchestrator",
    ) -> dict[str, Any]:
        """Save on top of `base_version` (None: create). Raises FlowConflict if it is no longer current."""
        self._assert_orchestrator(writer)
        stored = {**flow_dict, "version": 1 if base_version is None else base_version + 1}
        if self._db is not None:
            if not self._db.save_flow(session_id, stored, base_version=base_version):
                raise FlowConflict(session_id)
            return stored
        with self._flow_lock:
            current = self._flows.get(session_id)
            if (current["version"] if current else None) != base_version:
                raise FlowConflict(session_id)
            self._flows[session_id] = stored
        return dict(stored)

    def get_flow(self, session_id: str) -> dict[str, Any] | None:
        # Always ask the database: another instance may have saved since this one last looked.
        raw = self._db.get_flow(session_id) if self._db is not None else self._flows.get(session_id)
        return dict(raw) if raw is not None else None

    def create_run(
        self,
        goal: str,
        run_id: str | None = None,
        *,
        user_id: str | None = None,
        flow_definition: dict[str, Any] | None = None,
        writer: str = "orchestrator",
    ) -> RunState:
        self._assert_orchestrator(writer)
        state = RunState(
            run_id=run_id or new_id("run"),
            user_id=user_id,
            goal=goal,
            status="running",
            flow_definition=flow_definition,
        )
        self._runs[state.run_id] = state
        if self._db is not None:
            self._db.upsert_run(state.model_dump(mode="json"))
        return state.model_copy(deep=True)

    def get(self, run_id: str) -> RunState:
        if run_id not in self._runs and self._db is not None:
            raw = self._db.get_run(run_id)
            if raw is not None:
                self._runs[run_id] = RunState.model_validate(raw)
        if run_id not in self._runs:
            raise KeyError(f"Unknown run_id: {run_id}")
        return self._runs[run_id].model_copy(deep=True)

    def list_runs(self, *, user_id: str | None = None) -> list[RunState]:
        if self._db is not None:
            rows = self._db.list_runs(user_id=user_id)
            for raw in rows:
                state = RunState.model_validate(raw)
                self._runs[state.run_id] = state
            return [RunState.model_validate(r) for r in rows]
        runs = list(self._runs.values())
        if user_id is not None:
            runs = [s for s in runs if s.user_id == user_id]
        return [s.model_copy(deep=True) for s in runs]

    def update(self, run_id: str, *, writer: str = "orchestrator", **changes: Any) -> RunState:
        self._assert_orchestrator(writer)
        current = self.get(run_id)
        updated = current.model_copy(update={**changes, "updated_at": utc_now()})
        self._runs[run_id] = updated
        if self._db is not None:
            self._db.upsert_run(updated.model_dump(mode="json"))
        return updated.model_copy(deep=True)

    def claim_gate(self, run_id: str, gate_id: str) -> bool:
        """Atomically take a pending gate. Only one caller wins, across instances when a DB is set."""
        if self._db is not None:
            raw = self._db.claim_gate(run_id, gate_id)
            if raw is None:
                return False
            self._runs[run_id] = RunState.model_validate(raw)
            return True
        with self._claim_lock:
            state = self._runs.get(run_id)
            if state is None or state.status != "awaiting_hitl":
                return False
            if (state.pending_gate or {}).get("gate_id") != gate_id:
                return False
            self._runs[run_id] = state.model_copy(
                update={"status": "running", "pending_gate": None, "updated_at": utc_now()}
            )
            return True

    def append_message(self, run_id: str, message: AgentMessage, *, writer: str = "orchestrator") -> RunState:
        self._assert_orchestrator(writer)
        current = self.get(run_id)
        messages = [*current.messages, message]
        updated = current.model_copy(update={"messages": messages, "updated_at": utc_now()})
        self._runs[run_id] = updated
        if self._db is not None:
            self._db.upsert_run(updated.model_dump(mode="json"))
        return updated.model_copy(deep=True)

    @staticmethod
    def _assert_orchestrator(writer: str) -> None:
        if writer != "orchestrator":
            raise PermissionError(
                f"Only the orchestrator may write to Shared State (got writer={writer!r})."
            )
