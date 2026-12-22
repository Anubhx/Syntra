"""A run always reaches an end: it stops itself in time, and one whose server died is closed."""

from __future__ import annotations

import asyncio
import time
from datetime import timedelta

import pytest

from syntra.config import run_seconds
from syntra.contracts import utc_now
from syntra.event_log import EventLog
from syntra.gemini_client import GeminiClient, RateLimitError
from syntra.guards import RunBudgets
from syntra.orchestrator import Orchestrator
from syntra.security import scrub_secrets_from_text
from syntra.state import ABANDONED_AFTER, StateStore


def _orchestrator(transport, seconds: float = 0.4) -> Orchestrator:
    log = EventLog()
    client = GeminiClient(keys=["key_a", "key_b"], event_log=log, transport=transport, base_backoff_s=0.01)
    return Orchestrator(client, event_log=log, budgets=RunBudgets(wall_clock_timeout_s=seconds))


@pytest.mark.parametrize("kind", ["hangs", "keeps retrying"])
async def test_a_stuck_model_call_is_cut_off_in_time(kind):
    async def transport(*_args):
        if kind == "hangs":
            await asyncio.sleep(3600)
        await asyncio.sleep(0.02)
        raise RateLimitError("HTTP 429")

    orch = _orchestrator(transport)
    orch.client.max_retries = 10_000
    orch.client.max_backoff_s = 0.01
    started = time.monotonic()
    state = await asyncio.wait_for(orch.run("Compare two options"), 5)
    assert time.monotonic() - started < 2
    assert state.status in ("stopped_budget", "degraded") and state.active_agent is None
    if kind == "hangs":
        assert state.status == "stopped_budget" and "took too long" in state.stop_reason
        assert orch.event_log.get_by_run(state.run_id)[-1].event_type == "budget_exceeded"


async def test_a_timeout_inside_a_tool_is_not_mistaken_for_the_run_limit():
    async def transport(*_args):
        raise TimeoutError("socket")

    state = await _orchestrator(transport, seconds=30).run("Compare two options")
    assert state.status != "stopped_budget"


def test_vercel_runs_stop_before_the_platform_does(monkeypatch):
    monkeypatch.setenv("VERCEL", "1")
    assert run_seconds() <= 50  # vercel.json allows 60
    monkeypatch.delenv("VERCEL")
    assert run_seconds() == RunBudgets().wall_clock_timeout_s


def _aged(store: StateStore, status: str, age: timedelta) -> str:
    run = store.create_run("Old run", user_id="user_a", writer="orchestrator")
    store.update(run.run_id, status=status, active_agent="executor")
    store._runs[run.run_id] = store._runs[run.run_id].model_copy(update={"updated_at": utc_now() - age})
    return run.run_id


def test_only_silent_working_runs_are_closed():
    store = StateStore()
    long_ago, just_now = ABANDONED_AFTER + timedelta(minutes=1), timedelta(seconds=50)
    dead = _aged(store, "running", long_ago)
    alive = _aged(store, "running", just_now)
    waiting = _aged(store, "awaiting_hitl", timedelta(days=30))
    done = _aged(store, "completed", long_ago)

    assert store.close_abandoned() == [dead]
    state = store.get(dead)
    assert state.status == "failed" and state.active_agent is None and "interrupted" in state.stop_reason
    assert [store.get(r).status for r in (alive, waiting, done)] == ["running", "awaiting_hitl", "completed"]
    assert store.close_abandoned() == []


@pytest.mark.parametrize("tail", ["7_Cw", "a-9Z", "Ab12"])
def test_key_endings_never_reach_the_log(tail):
    assert tail not in scrub_secrets_from_text(f"Calling gemini using key ****{tail} (attempt 3)")


def test_opening_the_run_list_closes_a_dead_run(monkeypatch):
    from fastapi.testclient import TestClient

    from syntra.api import app, runtime
    from syntra.auth import require_clerk_user

    store, log = StateStore(), EventLog()
    for name, value in {"db": None, "state_store": store, "event_log": log, "_swept_at": float("-inf")}.items():
        monkeypatch.setattr(runtime, name, value)
    monkeypatch.setitem(app.dependency_overrides, require_clerk_user, lambda: {"sub": "user_a"})
    dead = _aged(store, "running", ABANDONED_AFTER + timedelta(minutes=1))
    [run] = TestClient(app).get("/api/runs").json()
    assert (run["run_id"], run["status"]) == (dead, "failed")
    assert [e.event_type for e in log.get_by_run(dead)] == ["run_failed"]
