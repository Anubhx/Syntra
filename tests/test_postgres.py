"""Against a real, throwaway Postgres. Set SYNTRA_TEST_PG to its DSN; skipped otherwise.

Never point it at a database you care about.
"""

from __future__ import annotations

import os
from concurrent.futures import ThreadPoolExecutor

import psycopg
import pytest

from syntra.contracts import new_id
from syntra.db import NeonDatabase
from syntra.event_log import EventLog
from syntra.flow import default_flow_definition
from syntra.hitl import GateContext, HITLGateEngine
from syntra.state import FlowConflict, RunState, StateStore

DSN = os.getenv("SYNTRA_TEST_PG", "")
pytestmark = pytest.mark.skipif(not DSN, reason="SYNTRA_TEST_PG is not set")
FLOW = default_flow_definition().model_dump(mode="json")


@pytest.fixture(scope="module")
def stores():
    """Eight stores with their own connections, like eight server instances starting at once."""
    with ThreadPoolExecutor(8) as pool:
        list(pool.map(lambda _: NeonDatabase(DSN).init_schema(), range(8)))
    return [StateStore(db=NeonDatabase(DSN)) for _ in range(8)]


def _race(stores, action):
    with ThreadPoolExecutor(8) as pool:
        return list(pool.map(action, stores)).count(True)


def _held(store):
    run = store.create_run("Held", user_id="user_pg", ai_mode="demo", workflow_id="user:user_pg")
    ctx = GateContext(run_id=run.run_id, checkpoint="before_executor", risk_level="high", proposed_action="Ship", reasoning="Risky")
    store.update(run.run_id, status="awaiting_hitl", pending_gate=ctx.model_dump(mode="json"))
    return run.run_id, ctx


def _outcome(ctx, who="user_pg", decision="approve"):
    return HITLGateEngine.make_outcome(context=ctx, decision=decision, decided_by=who, identity="verified_session").model_dump(mode="json")


def test_one_decision_wins_and_exactly_one_record_is_kept(stores):
    run_id, ctx = _held(stores[0])
    names = {id(s): f"user_{i}" for i, s in enumerate(stores)}
    winners = []

    def decide(store):
        won = store.claim_gate(run_id, ctx.gate_id, _outcome(ctx, names[id(store)]))
        if won:
            winners.append(names[id(store)])
        return won

    assert _race(stores, decide) == 1
    assert [d["decided_by"] for d in stores[3].list_decisions(run_id)] == winners


def test_a_gate_is_not_decided_if_its_record_cannot_be_written(stores):
    run_id, ctx = _held(stores[0])
    bad = {**_outcome(ctx), "decided_at": "not a date"}
    with pytest.raises(psycopg.Error):
        stores[0].claim_gate(run_id, ctx.gate_id, bad)
    assert stores[1].fresh(run_id).status == "awaiting_hitl"


@pytest.mark.parametrize("sql", [
    "UPDATE syntra_hitl_outcomes SET decided_by = 'someone_else' WHERE gate_id = %s",
    "DELETE FROM syntra_hitl_outcomes WHERE gate_id = %s",
    "TRUNCATE syntra_hitl_outcomes",
])
def test_the_database_refuses_to_change_a_record(stores, sql):
    run_id, ctx = _held(stores[0])
    stores[0].claim_gate(run_id, ctx.gate_id, _outcome(ctx))
    with psycopg.connect(DSN, autocommit=True) as conn, pytest.raises(psycopg.errors.RaiseException):
        conn.execute(sql, (ctx.gate_id,) if "%s" in sql else None)
    assert stores[1].list_decisions(run_id)[0]["decided_by"] == "user_pg"


def test_one_workflow_save_wins(stores):
    flow_id = new_id("wf")

    def save(base):
        def go(store):
            try:
                store.save_flow(flow_id, FLOW, base_version=base)
                return True
            except FlowConflict:
                return False
        return go

    assert _race(stores, save(None)) == 1
    assert _race(stores, save(1)) == 1
    assert _race(stores, save(1)) == 0
    assert stores[5].get_flow(flow_id)["version"] == 2


def test_first_use_from_many_places_creates_one_workflow(stores):
    if stores[0].get_flow("default") is None:
        stores[0].save_flow("default", FLOW, base_version=None)
    user = new_id("user")
    with ThreadPoolExecutor(8) as pool:
        assert {f["version"] for f in pool.map(lambda s: s.own_flow(user), stores)} == {1}


def test_membership_is_shared_between_instances(stores):
    flow_id, user = new_id("wf"), new_id("user")
    stores[0].set_flow_member(flow_id, user, "viewer", by="user_pg")
    stores[1].set_flow_member(flow_id, user, "editor", by="user_pg")
    assert stores[2].flow_role(flow_id, user) == "editor"
    assert stores[2].shared_flows(user) == [{"session_id": flow_id, "role": "editor"}]
    stores[3].set_flow_member(flow_id, user, None, by="user_pg")
    assert stores[4].flow_role(flow_id, user) is None


def test_new_run_fields_survive_and_stay_out_of_the_shared_json(stores):
    """The version of Syntra on main refuses unknown keys in state_json, and must keep working beside this one."""
    run_id, _ctx = _held(stores[0])
    run = stores[1].fresh(run_id)
    assert (run.ai_mode, run.workflow_id) == ("demo", "user:user_pg")
    assert run_id in [r.run_id for r in stores[2].list_runs(user_id="user_pg")]
    with psycopg.connect(DSN) as conn:
        keys = set(conn.execute("SELECT state_json FROM syntra_runs WHERE run_id = %s", (run_id,)).fetchone()[0])
    assert keys == set(RunState.model_fields) - {"ai_mode", "workflow_id"}


def test_abandoned_runs_are_closed_once_and_waiting_ones_are_left(stores):
    runs = {name: stores[0].create_run(name, user_id="user_stuck").run_id for name in ("dead", "alive", "waiting")}
    stores[0].update(runs["waiting"], status="awaiting_hitl", pending_gate={"gate_id": "g"})
    with psycopg.connect(DSN, autocommit=True) as conn:
        conn.execute("UPDATE syntra_runs SET updated_at = NOW() - interval '1 day' WHERE run_id = ANY(%s)", ([runs["dead"], runs["waiting"]],))
    with ThreadPoolExecutor(8) as pool:
        closed = [r for ids in pool.map(lambda s: s.close_abandoned(), stores) for r in ids]
    assert closed.count(runs["dead"]) == 1 and runs["alive"] not in closed and runs["waiting"] not in closed
    dead = stores[4].fresh(runs["dead"])
    assert dead.status == "failed" and dead.active_agent is None and "interrupted" in dead.stop_reason
    assert stores[4].fresh(runs["waiting"]).status == "awaiting_hitl"


def test_events_keep_one_order_when_a_run_moves_between_servers(stores):
    run_id = stores[0].create_run("Moves", user_id="user_pg").run_id
    logs = [EventLog(db=s._db) for s in stores[:3]]
    for turn, log in enumerate([logs[0], logs[0], logs[1], logs[2], logs[0], logs[1]]):
        log.append(run_id=run_id, event_type="state_transition", message=f"step {turn}")
    events = logs[2].get_by_run(run_id)
    assert [e.seq for e in events] == [1, 2, 3, 4, 5, 6]
    assert [e.message for e in events] == [f"step {i}" for i in range(6)]


def test_limits_hold_across_servers(stores):
    from syntra.guards import RunLimitReached, RunLimits

    def start(user, **limits):
        def go(store):
            try:
                store.create_run("x", user_id=user, limits=RunLimits(**{"per_minute": 99, "running": 99, "per_day": 99, **limits}))
                return True
            except RunLimitReached:
                return False
        return go

    assert _race(stores, start(new_id("user"), running=3)) == 3
    assert _race(stores, start(new_id("user"), per_minute=2)) == 2
    assert _race(stores, start(new_id("user"), per_day=1)) == 1


def test_approving_waits_for_a_free_slot_on_any_server(stores):
    from syntra.guards import RunLimitReached

    user = new_id("user")
    run_id, ctx = _held(stores[0])
    with psycopg.connect(DSN, autocommit=True) as conn:
        conn.execute("UPDATE syntra_runs SET user_id = %s WHERE run_id = %s", (user, run_id))
    busy = [stores[1].create_run("busy", user_id=user) for _ in range(3)]
    with pytest.raises(RunLimitReached):
        stores[2].claim_gate(run_id, ctx.gate_id, _outcome(ctx), max_running=3)
    assert stores[3].fresh(run_id).status == "awaiting_hitl" and stores[3].list_decisions(run_id) == []
    stores[1].update(busy[0].run_id, status="completed")
    assert stores[2].claim_gate(run_id, ctx.gate_id, _outcome(ctx), max_running=3)


def test_slow_queries_do_not_queue_behind_each_other(stores):
    import time

    db = NeonDatabase(DSN)
    started = time.monotonic()
    with ThreadPoolExecutor(4) as pool:
        list(pool.map(lambda _: db._execute(lambda c: c.execute("SELECT pg_sleep(0.4)")), range(4)))
    assert time.monotonic() - started < 1.0


def test_a_dropped_connection_is_replaced(stores):
    db = NeonDatabase(DSN)
    pid = db._execute(lambda c: c.execute("SELECT pg_backend_pid() AS p").fetchone()["p"])
    with psycopg.connect(DSN, autocommit=True) as conn:
        conn.execute("SELECT pg_terminate_backend(%s)", (pid,))
    assert db._execute(lambda c: c.execute("SELECT 1 AS one").fetchone()["one"]) == 1


def test_old_waiting_runs_are_found_without_loading_everything(stores):
    user = new_id("user")
    run_id, ctx = _held(stores[0])
    with psycopg.connect(DSN, autocommit=True) as conn:
        conn.execute("UPDATE syntra_runs SET user_id = %s, created_at = NOW() - interval '1 year' WHERE run_id = %s", (user, run_id))
    for i in range(105):
        stores[0].create_run(f"n{i}", user_id=user)
    assert [r.run_id for r in stores[1].waiting_runs(user, ctx.gate_id)] == [run_id]
    rows = stores[1].run_summaries(user)
    assert len(rows) == 100 and run_id in [r["run_id"] for r in rows] and "raw_evidence" not in rows[0]
