"""Single-writer Shared State store for Syntra runs and versioned per-session flows."""

from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timedelta
from threading import Lock
from typing import TYPE_CHECKING, Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from syntra.contracts import AgentMessage, RiskLevel, new_id, utc_now
from syntra.guards import RunLimitReached, RunLimits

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


# Agents work for at most a minute at a time, so a longer silence means the server running them is gone.
ABANDONED_AFTER = timedelta(minutes=5)
INTERRUPTED = "This run was interrupted before it finished. Nothing more will happen to it. You can run it again."

FlowRole = Literal["owner", "editor", "viewer"]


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
    # Which AI answered: real Gemini or the built-in simulation. None on runs made before this was recorded.
    ai_mode: Literal["live", "demo"] | None = None
    workflow_id: str | None = None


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
        self._decisions: list[dict[str, Any]] = []
        self._members: dict[str, dict[str, str]] = {}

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
        ai_mode: Literal["live", "demo"] | None = None,
        workflow_id: str | None = None,
        limits: RunLimits | None = None,
        writer: str = "orchestrator",
    ) -> RunState:
        """With `limits`, raises RunLimitReached instead of creating a run the account has no room for."""
        self._assert_orchestrator(writer)
        state = RunState(
            run_id=run_id or new_id("run"),
            user_id=user_id,
            goal=goal,
            status="running",
            flow_definition=flow_definition,
            ai_mode=ai_mode,
            workflow_id=workflow_id,
        )
        if self._db is not None:
            raw = state.model_dump(mode="json")
            if limits is not None:
                self._db.admit_run(raw, limits)
            else:
                self._db.upsert_run(raw)
        elif limits is not None:
            # In one process the rate limiter covers the short windows; the day needs counting here.
            since = utc_now() - timedelta(days=1)
            if sum(r.user_id == user_id and r.created_at > since for r in self._runs.values()) >= limits.per_day:
                raise RunLimitReached("day")
        self._runs[state.run_id] = state
        self._forget_finished()
        return state.model_copy(deep=True)

    def get(self, run_id: str) -> RunState:
        if run_id not in self._runs and self._db is not None:
            raw = self._db.get_run(run_id)
            if raw is not None:
                self._runs[run_id] = RunState.model_validate(raw)
        if run_id not in self._runs:
            raise KeyError(f"Unknown run_id: {run_id}")
        return self._runs[run_id].model_copy(deep=True)

    def _forget_finished(self, keep: int = 200) -> None:
        """The database has every run; memory only needs the ones in use."""
        if self._db is None or len(self._runs) <= keep:
            return
        done = [r for r, s in self._runs.items() if s.status not in ("pending", "running")]
        for run_id in done[: len(self._runs) - keep]:
            self._runs.pop(run_id, None)

    def run_summaries(self, user_id: str) -> list[dict[str, Any]]:
        """The user's newest runs, oldest first, with every run that waits for them included."""
        if self._db is not None:
            return self._db.run_summaries(user_id)
        mine = [s for s in self._runs.values() if s.user_id == user_id]
        mine.sort(key=lambda s: (s.status == "awaiting_hitl", s.created_at), reverse=True)
        fields = {"run_id", "user_id", "goal", "status", "active_agent", "risk_level", "grounded", "stop_reason", "ai_mode", "workflow_id", "created_at", "updated_at"}
        return [s.model_dump(include=fields) for s in sorted(mine[:100], key=lambda s: s.created_at)]

    def waiting_runs(self, user_id: str, gate_id: str | None = None) -> list[RunState]:
        if self._db is not None:
            found = [RunState.model_validate(raw) for raw in self._db.waiting_runs(user_id, gate_id)]
            self._runs.update({s.run_id: s for s in found})
            return found
        return [
            s.model_copy(deep=True)
            for s in self._runs.values()
            if s.user_id == user_id and s.status == "awaiting_hitl" and gate_id in (None, (s.pending_gate or {}).get("gate_id"))
        ]

    def fresh(self, run_id: str) -> RunState:
        """Like get, but asks the database first: another instance may have moved the run on."""
        if self._db is not None:
            raw = self._db.get_run(run_id)
            if raw is not None:
                self._runs[run_id] = RunState.model_validate(raw)
        return self.get(run_id)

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

    def close_abandoned(self) -> list[str]:
        """Mark runs whose server died mid-work as failed. Runs waiting for a person are never touched."""
        if self._db is not None:
            closed = self._db.close_abandoned(ABANDONED_AFTER, INTERRUPTED)
            for raw in closed:
                self._runs[raw["run_id"]] = RunState.model_validate(raw)
            return [raw["run_id"] for raw in closed]
        cutoff = utc_now() - ABANDONED_AFTER
        dead = [r for r, s in self._runs.items() if s.status in ("pending", "running") and s.updated_at < cutoff]
        for run_id in dead:
            self.update(run_id, status="failed", active_agent=None, stop_reason=INTERRUPTED)
        return dead

    def claim_gate(
        self, run_id: str, gate_id: str, outcome: dict[str, Any] | None = None, *, max_running: int | None = None
    ) -> bool:
        """Atomically take a pending gate and write its approval record. Only one caller ever wins."""
        if self._db is not None:
            raw = self._db.claim_gate(run_id, gate_id, outcome, max_running=max_running)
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
            if outcome is not None:
                self._decisions.append(deepcopy(outcome))
            return True

    def record_outcome(self, outcome: dict[str, Any]) -> None:
        """Keep an outcome that didn't come through claim_gate (policy passes, scripted tests)."""
        if self._db is not None:
            self._db.insert_hitl_outcome(outcome)
        elif not any(d["gate_id"] == outcome["gate_id"] for d in self._decisions):
            self._decisions.append(deepcopy(outcome))

    def list_decisions(self, run_id: str) -> list[dict[str, Any]]:
        if self._db is not None:
            return self._db.list_hitl_outcomes(run_id)
        return [deepcopy(d) for d in self._decisions if d["run_id"] == run_id]

    # ---- Workflows: everyone owns one, and can let others view or edit it ----

    @staticmethod
    def own_flow_id(user_id: str) -> str:
        return f"user:{user_id}"

    def flow_role(self, flow_id: str, user_id: str) -> FlowRole | None:
        """None means no access. Ownership comes from the id itself, so it can't be reassigned."""
        if flow_id == self.own_flow_id(user_id):
            return "owner"
        return next((m["role"] for m in self.flow_members(flow_id) if m["user_id"] == user_id), None)

    def own_flow(self, user_id: str) -> dict[str, Any]:
        """The user's workflow, created on first use from the starting template ("default")."""
        flow_id = self.own_flow_id(user_id)
        found = self.get_flow(flow_id)
        if found is None:
            template = self.get_flow("default")
            if template is None:
                raise KeyError("No starting workflow.")
            try:
                found = self.save_flow(flow_id, template, base_version=None)
            except FlowConflict:
                found = self.get_flow(flow_id)  # created by another request a moment ago
        assert found is not None
        return found

    def flow_members(self, flow_id: str) -> list[dict[str, str]]:
        if self._db is not None:
            return self._db.list_flow_members(flow_id)
        return [{"user_id": u, "role": r} for u, r in self._members.get(flow_id, {}).items()]

    def shared_flows(self, user_id: str) -> list[dict[str, str]]:
        if self._db is not None:
            return self._db.list_shared_flows(user_id)
        return [{"session_id": f, "role": m[user_id]} for f, m in self._members.items() if user_id in m]

    def set_flow_member(self, flow_id: str, user_id: str, role: str | None, *, by: str) -> None:
        if self._db is not None:
            self._db.set_flow_member(flow_id, user_id, role, by=by)
        elif role is None:
            self._members.get(flow_id, {}).pop(user_id, None)
        else:
            self._members.setdefault(flow_id, {})[user_id] = role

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
