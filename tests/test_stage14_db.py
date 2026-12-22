"""Tests for Neon Postgres persistence layer and per-user execution history isolation."""

from __future__ import annotations

from typing import Any

from fastapi.testclient import TestClient

from syntra.api import app, runtime
from syntra.auth import require_clerk_user
from syntra.event_log import EventLog
from syntra.hitl import HITLGateEngine, ScriptedHumanResponder
from syntra.state import StateStore


class FakeNeonDatabase:
    """In-memory stand-in exercising the exact NeonDatabase contract used by StateStore/EventLog/HITL."""

    def __init__(self) -> None:
        self.runs: dict[str, dict[str, Any]] = {}
        self.events: list[dict[str, Any]] = []
        self.flows: dict[str, dict[str, Any]] = {}
        self.hitl: list[dict[str, Any]] = []

    def upsert_run(self, state_dict: dict[str, Any]) -> None:
        self.runs[state_dict["run_id"]] = state_dict

    def get_run(self, run_id: str) -> dict[str, Any] | None:
        return self.runs.get(run_id)

    def list_runs(self, *, user_id: str | None = None, limit: int = 100) -> list[dict[str, Any]]:
        rows = list(self.runs.values())
        if user_id is not None:
            rows = [r for r in rows if r.get("user_id") == user_id]
        return rows[:limit]

    def insert_event(self, entry_dict: dict[str, Any]) -> None:
        self.events.append(entry_dict)

    def get_events_by_run(self, run_id: str) -> list[dict[str, Any]]:
        return [e for e in self.events if e["run_id"] == run_id]

    def get_max_seq_by_run(self) -> dict[str, int]:
        out: dict[str, int] = {}
        for e in self.events:
            out[e["run_id"]] = max(out.get(e["run_id"], 0), int(e["seq"]))
        return out

    def save_flow(self, session_id: str, flow_dict: dict[str, Any], *, base_version: int | None) -> bool:
        current = self.flows.get(session_id)
        if (current["version"] if current else None) != base_version:
            return False
        self.flows[session_id] = flow_dict
        return True

    def get_flow(self, session_id: str) -> dict[str, Any] | None:
        return self.flows.get(session_id)

    def insert_hitl_outcome(self, outcome_dict: dict[str, Any]) -> None:
        self.hitl.append(outcome_dict)


async def test_state_event_log_and_hitl_persist_and_hydrate_across_restarts():
    db = FakeNeonDatabase()
    store1 = StateStore(db=db)  # type: ignore[arg-type]
    log1 = EventLog(db=db)  # type: ignore[arg-type]
    hitl = HITLGateEngine(event_log=log1, state_store=store1, db=db)  # type: ignore[arg-type]

    run = store1.create_run("Audit DB schema", user_id="user_abc", writer="orchestrator")
    log1.append(run_id=run.run_id, event_type="run_started", agent="orchestrator", message="Started")
    outcome = await hitl.evaluate(
        run_id=run.run_id,
        risk_level="high",
        proposed_action="Apply migration",
        reasoning="Needs approval",
        budget_state={"steps_used": 1, "max_steps": 10},
        reviewer_requires_hitl=True,
        responder=ScriptedHumanResponder(decision="approve", decided_by="user_abc"),
    )
    assert outcome.decision == "approve"
    store1.update(run.run_id, writer="orchestrator", status="completed")

    # Simulate process restart with fresh StateStore + EventLog backed by the same DB
    store2 = StateStore(db=db)  # type: ignore[arg-type]
    log2 = EventLog(db=db)  # type: ignore[arg-type]

    user_runs = store2.list_runs(user_id="user_abc")
    assert len(user_runs) == 1
    assert user_runs[0].status == "completed"
    assert store2.list_runs(user_id="user_other") == []

    replayed = log2.replay(run.run_id)
    assert len(replayed) == 3
    assert replayed[0]["event_type"] == "run_started"
    assert len(db.hitl) == 1
    assert db.hitl[0]["decision"] == "approve"

    # Appending after restart continues seq monotonically
    next_evt = log2.append(run_id=run.run_id, event_type="run_completed", agent="orchestrator", message="Done")
    assert next_evt.seq == 4


def test_api_isolates_runs_per_clerk_user():
    run_a = runtime.state_store.create_run("User A task", user_id="user_a", writer="orchestrator")
    run_b = runtime.state_store.create_run("User B task", user_id="user_b", writer="orchestrator")

    app.dependency_overrides[require_clerk_user] = lambda: {"sub": "user_a"}
    try:
        client = TestClient(app)
        res_list = client.get("/api/runs")
        assert res_list.status_code == 200
        ids = {r["run_id"] for r in res_list.json()}
        assert run_a.run_id in ids
        assert run_b.run_id not in ids

        res_forbidden = client.get(f"/api/runs/{run_b.run_id}")
        assert res_forbidden.status_code == 403
    finally:
        app.dependency_overrides.clear()
        if runtime.db is not None:
            def _cleanup_ab(conn):
                with conn.cursor() as cur:
                    cur.execute("DELETE FROM syntra_runs WHERE run_id IN (%s, %s)", (run_a.run_id, run_b.run_id))
            runtime.db._execute(_cleanup_ab)


def test_stateless_hitl_decision_resumes_executor_cleanly():
    run = runtime.state_store.create_run("Stateless HITL resume", user_id="user_hitl_stateless", writer="orchestrator")
    gate_id = "gate_stateless_001"
    runtime.state_store.update(
        run.run_id,
        writer="orchestrator",
        status="awaiting_hitl",
        risk_level="high",
        plan={"goal": "Stateless HITL resume", "steps": [], "overall_risk_level": "high"},
        research={"findings": []},
        pending_gate={
            "gate_id": gate_id,
            "run_id": run.run_id,
            "checkpoint": "before_executor",
            "risk_level": "high",
            "proposed_action": "Execute verified plan",
            "reasoning": "Needs approval",
            "budget_state": {},
        },
    )
    # Swap live_client temporarily to demo_client so no external API quota is hit
    prev_live = runtime.live_client
    runtime.live_client = None
    app.dependency_overrides[require_clerk_user] = lambda: {"sub": "user_hitl_stateless"}
    try:
        client = TestClient(app)
        res = client.post(
            f"/api/gates/{gate_id}/decision",
            json={"decision": "approve", "notes": "LGTM"},
        )
        assert res.status_code == 200
        assert res.json()["accepted"] is True
        updated = runtime.state_store.get(run.run_id)
        assert updated.status == "completed"
        assert updated.execution is not None
    finally:
        runtime.live_client = prev_live
        app.dependency_overrides.clear()
        if runtime.db is not None:
            def _cleanup_hitl(conn):
                with conn.cursor() as cur:
                    cur.execute("DELETE FROM syntra_events WHERE run_id = %s", (run.run_id,))
                    cur.execute("DELETE FROM syntra_runs WHERE run_id = %s", (run.run_id,))
            runtime.db._execute(_cleanup_hitl)
