"""The concurrent-run cap counts runs that are executing, not runs waiting for a person."""

from __future__ import annotations

import asyncio
import time

import pytest
from fastapi.testclient import TestClient

import syntra.orchestrator as orchestrator_module
from syntra.api import app, runtime
from syntra.auth import require_clerk_user
from syntra.guards import BudgetGuard
from syntra.security import ExecutionRateLimiter

USER = {"sub": "user_slots"}


async def _no_results(goal, run_id=None):
    from syntra.search_tool import SearchResponse

    return SearchResponse(query=goal, results=[], grounded=False)


@pytest.fixture
def client(monkeypatch):
    # Never touch live Gemini, Tavily or Neon from these tests.
    monkeypatch.setattr(runtime, "live_client", None)
    monkeypatch.setattr(runtime, "db", None)
    monkeypatch.setattr(runtime.state_store, "_db", None)
    monkeypatch.setattr(runtime.event_log, "_db", None)
    monkeypatch.setattr(runtime.hitl, "_db", None)
    monkeypatch.setattr(runtime.search_tool, "search", _no_results)
    monkeypatch.setattr(runtime, "rate_limiter", ExecutionRateLimiter(max_requests=100, lockout_after_high_risk=100))
    app.dependency_overrides[require_clerk_user] = lambda: USER
    # The context manager keeps one event loop alive, so background runs keep going between requests.
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()


def _active() -> int:
    return runtime.rate_limiter._active[USER["sub"]]


def _wait(predicate, seconds: float = 15.0) -> None:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if predicate():
            return
        time.sleep(0.05)
    raise AssertionError("timed out")


def _start(client, goal="Rotate the signing keys", risk="high") -> str:
    res = client.post("/api/runs", json={"goal": goal, "risk_profile": risk})
    assert res.status_code == 200, res.text
    return res.json()["run_id"]


def _status(run_id: str) -> str:
    return runtime.state_store.get(run_id).status


def _gate(run_id: str) -> str:
    _wait(lambda: _status(run_id) == "awaiting_hitl")
    return runtime.state_store.get(run_id).pending_gate["gate_id"]


def _decide(client, gate_id, **body):
    return client.post(f"/api/gates/{gate_id}/decision", json=body)


def test_runs_waiting_for_approval_do_not_use_slots(client):
    for _ in range(5):
        _gate(_start(client))
    _wait(lambda: _active() == 0)


@pytest.mark.parametrize("decision,final", [("approve", "completed"), ("reject", "rejected")])
def test_decided_runs_leave_no_slot_behind(client, decision, final):
    run_id = _start(client)
    assert _decide(client, _gate(run_id), decision=decision, notes="x").status_code == 200
    _wait(lambda: _status(run_id) == final)
    _wait(lambda: _active() == 0)


def test_send_back_frees_the_slot_when_it_pauses_again(client):
    run_id = _start(client)
    first = _gate(run_id)
    assert _decide(client, first, decision="send_back", feedback="Canary first").status_code == 200
    _wait(lambda: _status(run_id) == "awaiting_hitl" and runtime.state_store.get(run_id).pending_gate["gate_id"] != first)
    _wait(lambda: _active() == 0)


def test_approval_waits_when_every_slot_is_busy(client):
    run_id = _start(client)
    gate_id = _gate(run_id)
    _wait(lambda: _active() == 0)
    for n in range(3):
        assert runtime.rate_limiter.try_hold(USER["sub"])

    busy = _decide(client, gate_id, decision="approve")
    assert busy.status_code == 429
    assert _status(run_id) == "awaiting_hitl"  # still pending, nothing consumed

    runtime.rate_limiter.release(USER["sub"])
    assert _decide(client, gate_id, decision="approve").status_code == 200
    _wait(lambda: _status(run_id) == "completed")
    _wait(lambda: _active() == 2)


def test_reject_is_allowed_when_every_slot_is_busy(client):
    run_id = _start(client)
    gate_id = _gate(run_id)
    _wait(lambda: _active() == 0)
    for n in range(3):
        assert runtime.rate_limiter.try_hold(USER["sub"])
    assert _decide(client, gate_id, decision="reject", notes="no").status_code == 200
    _wait(lambda: _status(run_id) == "rejected")
    assert _active() == 3


def test_failed_run_frees_its_slot(client, monkeypatch):
    async def boom(self, *args, **kwargs):
        raise RuntimeError("model exploded")

    monkeypatch.setattr(orchestrator_module.Orchestrator, "run", boom)
    _start(client)
    _wait(lambda: _active() == 0)


def test_cancelled_run_frees_its_slot(client, monkeypatch):
    async def forever(self, *args, **kwargs):
        await asyncio.sleep(3600)

    monkeypatch.setattr(orchestrator_module.Orchestrator, "run", forever)
    run_id = _start(client)
    assert _active() == 1
    client.portal.call(runtime._tasks[run_id].cancel)
    _wait(lambda: _active() == 0)


def test_setup_failure_frees_its_slot(client, monkeypatch):
    def broken(*args, **kwargs):
        raise RuntimeError("database went away")

    monkeypatch.setattr(runtime.state_store, "create_run", broken)
    with pytest.raises(RuntimeError):
        client.post("/api/runs", json={"goal": "Anything at all"})
    assert _active() == 0


def test_time_spent_waiting_for_a_person_is_not_charged_to_the_run(client, monkeypatch):
    now = [0.0]
    monkeypatch.setattr(orchestrator_module, "BudgetGuard", lambda budgets: BudgetGuard(budgets, clock=lambda: now[0]))
    run_id = _start(client)
    gate_id = _gate(run_id)
    now[0] += 3600  # the approver comes back an hour later
    assert _decide(client, gate_id, decision="approve").status_code == 200
    _wait(lambda: _status(run_id) in ("completed", "stopped_budget"))
    assert _status(run_id) == "completed", runtime.state_store.get(run_id).stop_reason
