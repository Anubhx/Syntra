"""Who may do what: approver identity, workflow roles, and honest behaviour when a service is missing."""

from __future__ import annotations

import time
from datetime import datetime

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient

import syntra.auth as auth
from syntra.api import app, runtime
from syntra.auth import require_clerk_user
from syntra.event_log import EventLog
from syntra.flow import default_flow_definition
from syntra.hitl import HITLGateEngine
from syntra.security import ExecutionRateLimiter
from syntra.state import StateStore

OWNER, EDITOR, VIEWER, STRANGER = "user_owner", "user_editor", "user_viewer", "user_stranger"


@pytest.fixture
def api(monkeypatch):
    """A clean, in-memory server. `api.sign_in(...)` sets the verified session claims."""
    log = EventLog()
    store = StateStore()
    store.save_flow("default", default_flow_definition().model_dump(mode="json"), base_version=None)
    engine = HITLGateEngine(event_log=log, state_store=store)
    engine.on_pause = runtime.free_slot
    for name, value in {
        "db": None, "database_configured": False, "live_client": None, "event_log": log, "state_store": store, "hitl": engine,
        "rate_limiter": ExecutionRateLimiter(max_requests=100, lockout_after_high_risk=100),
    }.items():
        monkeypatch.setattr(runtime, name, value)
    for var in ("VERCEL", "VERCEL_ENV", "SYNTRA_ENV"):
        monkeypatch.delenv(var, raising=False)
    claims: dict = {"sub": OWNER}
    app.dependency_overrides[require_clerk_user] = lambda: dict(claims)

    with TestClient(app) as client:
        def sign_in(sub, **extra):
            claims.clear()
            claims.update({"sub": sub, **extra})

        client.sign_in = sign_in
        yield client
    app.dependency_overrides.clear()


def _held(api) -> tuple[str, str]:
    run_id = api.post("/api/runs", json={"goal": "Rotate the signing keys"}).json()["run_id"]
    end = time.monotonic() + 15
    while time.monotonic() < end:
        state = runtime.state_store.get(run_id)
        if state.status == "awaiting_hitl":
            return run_id, state.pending_gate["gate_id"]
        time.sleep(0.05)
    raise AssertionError("run never paused")


def _decide(api, gate_id, /, **body):
    return api.post(f"/api/gates/{gate_id}/decision", json=body)


# ---- Approver identity ----


def test_approver_comes_from_the_session_not_the_request(api):
    api.sign_in(OWNER, email="owner@example.com", sid="sess_1")
    run_id, gate_id = _held(api)
    forged = {"decided_by": "ceo", "decided_by_email": "ceo@example.com", "session_id": "sess_x", "identity": "policy",
              "user_id": "user_ceo", "decided_at": "2001-01-01T00:00:00Z", "gate_id": "gate_other", "run_id": "run_other"}
    assert _decide(api, gate_id, decision="approve", **forged).status_code == 200

    [record] = api.get(f"/api/runs/{run_id}/decisions").json()
    assert (record["decided_by"], record["decided_by_email"], record["session_id"], record["identity"]) == (
        OWNER, "owner@example.com", "sess_1", "verified_session")
    assert (record["gate_id"], record["run_id"]) == (gate_id, run_id)
    assert datetime.fromisoformat(record["decided_at"]).year > 2001
    assert "ceo" not in str(runtime.event_log.replay(run_id))


def test_only_the_run_owner_can_decide_or_see_the_record(api):
    run_id, gate_id = _held(api)
    api.sign_in(STRANGER)
    for decision in ({"decision": "approve"}, {"decision": "reject", "notes": "no"}):
        assert _decide(api, gate_id, **decision).status_code == 403
    assert api.get(f"/api/runs/{run_id}/decisions").status_code == 403
    assert api.get("/api/gates").json() == []
    assert runtime.state_store.get(run_id).status == "awaiting_hitl"
    assert runtime.state_store.list_decisions(run_id) == []


def test_being_an_editor_of_the_workflow_does_not_let_you_approve_its_runs(api):
    api.put("/api/flow/members", json={"user_id": EDITOR, "role": "editor"})
    _run_id, gate_id = _held(api)
    api.sign_in(EDITOR)
    assert _decide(api, gate_id, decision="approve").status_code == 403


def test_runs_without_an_owner_are_not_open_to_everyone(api):
    run = runtime.state_store.create_run("Old run", user_id=None)
    assert api.get(f"/api/runs/{run.run_id}").status_code == 403


def test_rejecting_needs_a_reason_on_the_server_too(api):
    run_id, gate_id = _held(api)
    assert _decide(api, gate_id, decision="reject", notes="  ").status_code == 400
    assert runtime.state_store.get(run_id).status == "awaiting_hitl"
    assert _decide(api, gate_id, decision="reject", notes="Too risky").status_code == 200
    assert [d["notes"] for d in runtime.state_store.list_decisions(run_id)] == ["Too risky"]


def test_a_second_decision_cannot_replace_the_first(api):
    run_id, gate_id = _held(api)
    assert _decide(api, gate_id, decision="reject", notes="No").status_code == 200
    assert _decide(api, gate_id, decision="approve").status_code in (404, 409)
    assert [d["decision"] for d in runtime.state_store.list_decisions(run_id)] == ["reject"]


def test_records_handed_out_cannot_be_used_to_change_the_stored_one(api):
    run_id, gate_id = _held(api)
    _decide(api, gate_id, decision="reject", notes="No")
    runtime.state_store.list_decisions(run_id)[0]["decided_by"] = "someone_else"
    assert runtime.state_store.list_decisions(run_id)[0]["decided_by"] == OWNER


# ---- Session tokens ----


@pytest.fixture
def token(monkeypatch):
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    monkeypatch.setenv("CLERK_ISSUER", "https://clerk.test")
    monkeypatch.setattr(auth, "_get_jwk_client", lambda _url: type("K", (), {
        "get_signing_key_from_jwt": staticmethod(lambda _t: type("S", (), {"key": key.public_key()})())})())
    now = int(time.time())

    def make(signer=key, drop=(), **over):
        claims = {"sub": OWNER, "iss": "https://clerk.test", "iat": now, "exp": now + 60, "azp": "https://syntra.test", **over}
        return jwt.encode({k: v for k, v in claims.items() if k not in drop}, signer, algorithm="RS256")

    return make


def _status(value: str | None, url: str = "/api/runs") -> int:
    return TestClient(app).get(url, headers={"Authorization": f"Bearer {value}"} if value else {}).status_code


def test_tokens_are_verified(token, monkeypatch):
    other = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    assert _status(token()) == 200
    assert _status(token(signer=other)) == 401
    assert _status(token(exp=int(time.time()) - 60)) == 401
    assert _status(token(iss="https://evil.test")) == 401
    assert _status(token(drop=("exp",))) == 401
    assert _status(token(drop=("sub",))) == 401
    assert _status(jwt.encode({"sub": OWNER}, None, algorithm="none")) == 401
    monkeypatch.setenv("CLERK_AUTHORIZED_PARTIES", "https://syntra.test")
    assert _status(token()) == 200
    assert _status(token(azp="https://other.test")) == 401


def test_a_token_in_the_url_is_not_accepted(token):
    run = runtime.state_store.create_run("x", user_id=OWNER)
    assert _status(None, f"/api/runs/{run.run_id}/report.pdf?token={token()}") == 401
    assert _status(None, f"/api/events/stream?token={token()}") == 401


@pytest.mark.parametrize("method,path", [
    ("GET", "/api/runs"), ("POST", "/api/runs"), ("GET", "/api/runs/x"), ("GET", "/api/runs/x/events"), ("GET", "/api/runs/x/replay"),
    ("GET", "/api/runs/x/decisions"), ("GET", "/api/runs/x/report.pdf"), ("GET", "/api/gates"), ("POST", "/api/gates/x/decision"),
    ("GET", "/api/flow"), ("PUT", "/api/flow"), ("GET", "/api/flow/members"), ("PUT", "/api/flow/members"),
    ("DELETE", "/api/flow/members?user_id=user_x"), ("GET", "/api/workflows"), ("GET", "/api/system/mode"), ("GET", "/api/events/stream"),
])
def test_every_endpoint_needs_a_session(method, path):
    assert TestClient(app).request(method, path, json={} if method in ("POST", "PUT") else None).status_code == 401


def test_no_api_route_is_missing_from_the_list_above():
    public = {"/api/health", "/api/system/health"}
    routes = {r.path for r in app.routes if getattr(r, "path", "").startswith("/api/")} - public
    assert routes == {
        "/api/runs", "/api/runs/{run_id}", "/api/runs/{run_id}/events", "/api/runs/{run_id}/replay", "/api/runs/{run_id}/decisions",
        "/api/runs/{run_id}/report.pdf", "/api/gates", "/api/gates/{gate_id}/decision", "/api/flow", "/api/flow/members",
        "/api/workflows", "/api/system/mode", "/api/events/stream",
    }


# ---- Workflow permissions ----


def test_everyone_has_their_own_workflow(api):
    mine = api.get("/api/flow").json()
    mine["nodes"][0]["manual_checkpoint"] = True
    assert api.put("/api/flow", json=mine).status_code == 200
    api.sign_in(STRANGER)
    assert not api.get("/api/flow").json()["nodes"][0].get("manual_checkpoint")


@pytest.mark.parametrize("who,view,edit,share", [
    (OWNER, 200, 200, 200), (EDITOR, 200, 200, 403), (VIEWER, 200, 403, 403), (STRANGER, 404, 404, 404),
])
def test_roles(api, who, view, edit, share):
    flow_id = api.get("/api/workflows").json()[0]["workflow_id"]
    for user, role in ((EDITOR, "editor"), (VIEWER, "viewer")):
        assert api.put("/api/flow/members", json={"user_id": user, "role": role}).status_code == 200
    flow = api.get("/api/flow").json()

    api.sign_in(who)
    at = {"params": {"workflow_id": flow_id}}
    assert api.get("/api/flow", **at).status_code == view
    assert api.put("/api/flow", json=flow, **at).status_code == edit
    assert api.put("/api/flow/members", json={"user_id": "user_new", "role": "editor"}, **at).status_code == share
    assert api.delete("/api/flow/members", params={"workflow_id": flow_id, "user_id": EDITOR if who != EDITOR else VIEWER}).status_code == share
    started = api.post("/api/runs", json={"goal": "Use this workflow", "workflow_id": flow_id})
    assert started.status_code == view


def test_nobody_can_reach_the_template_or_guess_an_id(api):
    for flow_id in ("default", "user:user_editor", "nope"):
        assert api.get("/api/flow", params={"workflow_id": flow_id}).status_code == 404
        assert api.put("/api/flow", json=default_flow_definition().model_dump(mode="json"), params={"workflow_id": flow_id}).status_code == 404


def test_the_old_session_id_parameter_gives_no_access(api):
    api.get("/api/flow")
    api.sign_in(STRANGER)
    flow = api.get("/api/flow", params={"session_id": f"user:{OWNER}"}).json()
    flow["nodes"][0]["manual_checkpoint"] = True
    api.put("/api/flow", json=flow, params={"session_id": f"user:{OWNER}"})
    api.sign_in(OWNER)
    assert not api.get("/api/flow").json()["nodes"][0].get("manual_checkpoint")


def test_losing_access_takes_effect_at_once_and_members_can_leave(api):
    flow_id = api.get("/api/workflows").json()[0]["workflow_id"]
    for user in (EDITOR, VIEWER):
        api.put("/api/flow/members", json={"user_id": user, "role": "editor"})
    api.delete("/api/flow/members", params={"user_id": EDITOR})
    api.sign_in(EDITOR)
    assert api.get("/api/flow", params={"workflow_id": flow_id}).status_code == 404
    api.sign_in(VIEWER)
    assert api.delete("/api/flow/members", params={"workflow_id": flow_id, "user_id": VIEWER}).status_code == 200
    assert [w["role"] for w in api.get("/api/workflows").json()] == ["owner"]


def test_two_editors_cannot_overwrite_each_other(api):
    flow_id = api.get("/api/workflows").json()[0]["workflow_id"]
    api.put("/api/flow/members", json={"user_id": EDITOR, "role": "editor"})
    flow = api.get("/api/flow").json()
    api.sign_in(EDITOR)
    assert api.put("/api/flow", json=flow, params={"workflow_id": flow_id}).status_code == 200
    api.sign_in(OWNER)
    assert api.put("/api/flow", json=flow).status_code == 409


# ---- Real, simulated, or not available ----


def test_demo_runs_say_so_and_never_claim_a_source(api):
    assert api.get("/api/system/mode").json() == {"ai": "demo", "storage": "memory"}
    run_id, gate_id = _held(api)
    run = api.get(f"/api/runs/{run_id}").json()
    assert (run["ai_mode"], run["storage"], run["grounded"]) == ("demo", "memory", False)
    assert "gemini" not in str(runtime.event_log.replay(run_id)).lower()


@pytest.mark.parametrize("env", [{"SYNTRA_ENV": "production"}, {"VERCEL": "1", "VERCEL_ENV": "preview"}])
def test_a_deployment_without_services_refuses_work(api, monkeypatch, env):
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    assert api.get("/api/system/mode").json() == {"ai": "unavailable", "storage": "unavailable"}
    assert api.get("/api/system/health").json()["status"] == "blocked"
    res = api.post("/api/runs", json={"goal": "Do something"})
    assert res.status_code == 503 and "database" in res.json()["detail"]
    assert api.get("/api/runs").status_code == 503

    monkeypatch.setattr(runtime, "db", object())  # storage is back, AI is still missing
    for mode in ("auto", "live"):
        res = api.post("/api/runs", json={"goal": "Do something", "mode": mode})
        assert res.status_code == 503 and "AI service" in res.json()["detail"]


def test_asking_for_live_never_gives_a_simulation(api):
    assert api.post("/api/runs", json={"goal": "Do something", "mode": "live"}).status_code == 503


def test_a_live_run_is_never_finished_by_the_simulation(api):
    run_id, gate_id = _held(api)
    runtime.state_store.update(run_id, ai_mode="live")
    res = _decide(api, gate_id, decision="approve")
    assert res.status_code == 503 and "still waiting" in res.json()["detail"]
    assert runtime.state_store.get(run_id).status == "awaiting_hitl"
    assert _decide(api, gate_id, decision="reject", notes="Stop it").status_code == 200


def test_sign_in_fails_closed_without_a_clerk_key(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    for var in ("CLERK_ISSUER", "CLERK_PUBLISHABLE_KEY", "VITE_CLERK_PUBLISHABLE_KEY", "NEXT_PUBLIC_CLERK_PUBLISHABLE_KEY"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("SYNTRA_ENV", "production")
    assert _status("anything") == 503


def test_ai_failures_are_explained_without_internals(api, monkeypatch):
    async def boom(*_a, **_k):
        raise RuntimeError("HTTPSConnectionPool(host='generativelanguage.googleapis.com')")

    monkeypatch.setattr("syntra.agents.PlannerAgent.run", boom)
    run_id = api.post("/api/runs", json={"goal": "Fail please"}).json()["run_id"]
    end = time.monotonic() + 10
    while runtime.state_store.get(run_id).status == "running" and time.monotonic() < end:
        time.sleep(0.05)
    state = runtime.state_store.get(run_id)
    assert state.status == "failed" and state.execution is None
    assert "AI request failed" in state.stop_reason and "googleapis" not in state.stop_reason


def test_other_sites_cannot_call_the_api_from_a_browser():
    res = TestClient(app).get("/api/system/health", headers={"Origin": "https://evil.test"})
    assert "access-control-allow-origin" not in res.headers


def test_reports_say_what_is_simulated_and_who_decided(api):
    from syntra.pdf_report import DEMO_NOTE, LIVE_NOTE, build_results_report_html, build_run_report_html

    run_id, gate_id = _held(api)
    _decide(api, gate_id, decision="reject", notes="No")
    state = runtime.state_store.get(run_id).model_dump(mode="json")
    state["decisions"] = runtime.state_store.list_decisions(run_id)
    for build in (build_results_report_html, build_run_report_html):
        assert DEMO_NOTE in build(state) and f"Rejected by {OWNER}" in build(state)
        assert LIVE_NOTE in build({**state, "ai_mode": "live"})
    assert api.get(f"/api/runs/{run_id}/report.pdf").content.startswith(b"%PDF")
