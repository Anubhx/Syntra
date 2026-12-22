"""Decisions on a saved gate (restart or another serverless instance) with no in-memory waiter."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient

from syntra.api import app, runtime
from syntra.auth import require_clerk_user

USER = {"sub": "user_resume"}


@pytest.fixture
def client(monkeypatch):
    # Never touch live Gemini, Tavily or Neon from these tests.
    monkeypatch.setattr(runtime, "live_client", None)
    monkeypatch.setattr(runtime, "db", None)
    monkeypatch.setattr(runtime.state_store, "_db", None)
    monkeypatch.setattr(runtime.event_log, "_db", None)
    monkeypatch.setattr(runtime.hitl, "_db", None)
    monkeypatch.setattr(runtime.search_tool, "search", _no_results)
    app.dependency_overrides[require_clerk_user] = lambda: USER
    yield TestClient(app)
    app.dependency_overrides.clear()


async def _no_results(goal, run_id=None):
    from syntra.search_tool import SearchResponse

    return SearchResponse(query=goal, results=[], grounded=False)


def _saved_gate(gate_id: str, **extra) -> str:
    run = runtime.state_store.create_run("Saved gate", user_id=USER["sub"], writer="orchestrator")
    runtime.state_store.update(
        run.run_id,
        writer="orchestrator",
        status="awaiting_hitl",
        risk_level="high",
        pending_gate={
            "gate_id": gate_id,
            "run_id": run.run_id,
            "checkpoint": "before_executor",
            "node_id": "reviewer",
            "risk_level": "high",
            "proposed_action": "Execute verified plan",
            "reasoning": "Needs approval",
            "budget_state": {},
            **extra,
        },
    )
    return run.run_id


def _decide(client, gate_id, **body):
    return client.post(f"/api/gates/{gate_id}/decision", json=body)


def test_send_back_reruns_and_pauses_again_without_executing(client):
    run_id = _saved_gate("gate_sb")
    res = _decide(client, "gate_sb", decision="send_back", feedback="Do not do this")
    assert res.status_code == 200, res.text
    state = runtime.state_store.get(run_id)
    assert state.execution is None
    assert state.status == "awaiting_hitl"
    assert state.pending_gate["gate_id"] != "gate_sb"
    assert state.revisions[-1]["feedback"] == "Do not do this"


def test_send_back_without_feedback_is_refused_and_gate_stays_open(client):
    run_id = _saved_gate("gate_nofb")
    res = _decide(client, "gate_nofb", decision="send_back")
    assert res.status_code == 400
    state = runtime.state_store.get(run_id)
    assert state.status == "awaiting_hitl"
    assert state.execution is None


def test_second_decision_on_same_gate_does_not_execute_again(client):
    run_id = _saved_gate("gate_twice")
    assert _decide(client, "gate_twice", decision="approve").status_code == 200
    second = _decide(client, "gate_twice", decision="approve")
    assert second.status_code in (404, 409)
    executed = [e for e in runtime.event_log.get_by_run(run_id) if e.event_type == "run_completed"]
    assert len(executed) == 1


def test_only_one_concurrent_claim_wins(client):
    run_id = _saved_gate("gate_race")
    with ThreadPoolExecutor(max_workers=8) as pool:
        wins = list(pool.map(lambda _: runtime.state_store.claim_gate(run_id, "gate_race"), range(8)))
    assert wins.count(True) == 1


def test_approving_an_executor_checkpoint_does_not_execute_twice(client):
    run_id = _saved_gate("gate_after_exec", node_id="executor", manual_checkpoint=True)
    runtime.state_store.update(run_id, writer="orchestrator", execution={"request_id": "req_original"})
    assert _decide(client, "gate_after_exec", decision="approve").status_code == 200
    state = runtime.state_store.get(run_id)
    assert state.status == "completed"
    assert state.execution == {"request_id": "req_original"}
