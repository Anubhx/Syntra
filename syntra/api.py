"""FastAPI backend exposing Syntra runs, SSE event log, FlowDefinition, collapsed health, and on-demand PDF."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import time
from collections import Counter
from pathlib import Path
from threading import Lock
from typing import Any, Literal

import psycopg
from fastapi import Depends, FastAPI, HTTPException, Query, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from sse_starlette.sse import EventSourceResponse

from syntra.auth import auth_configured, require_clerk_user
from syntra.config import allowed_origins, is_deployed, run_seconds, runs_per_day
from syntra.cost import UsageTracker
from syntra.db import NeonDatabase, load_database_url, load_unpooled_database_url
from syntra.event_log import EventLog
from syntra.flow import FlowDefinition, FlowValidationError, default_flow_definition, validate_flow
from syntra.gemini_client import GeminiClient, RateLimitError, load_gemini_keys
from syntra.guards import RunBudgets, RunLimitReached, RunLimits
from syntra.hitl import GateContext, HITLGateEngine
from syntra.link_check import LinkChecker
from syntra.observability import configure_structured_logging, format_run_replay
from syntra.orchestrator import Orchestrator
from syntra.pdf_report import render_run_pdf_bytes
from syntra.search_tool import SearchResponse, SearchTool, load_tavily_key
from syntra.security import (
    ExecutionRateLimiter,
    detect_prompt_injection,
    scrub_secrets_from_text,
    validate_user_goal,
    wrap_untrusted_data,
)
from syntra.state import FlowConflict, StateStore
from syntra.verification import ClaimVerifier

configure_structured_logging(os.getenv("SYNTRA_LOG_LEVEL", "INFO"))

app = FastAPI(title="Syntra Control Plane API", version="0.2.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=allowed_origins(),
    allow_credentials=False,
    allow_methods=["GET", "POST", "PUT", "DELETE"],
    allow_headers=["Authorization", "Content-Type"],
)


@app.exception_handler(psycopg.OperationalError)
@app.exception_handler(psycopg.InterfaceError)
async def database_unavailable(_request: Request, exc: Exception) -> JSONResponse:
    logging.getLogger("syntra.db").error("Database request failed: %s", scrub_secrets_from_text(str(exc)))
    return JSONResponse(status_code=503, content={"detail": STORAGE_DOWN})


@app.exception_handler(RunLimitReached)
async def limit_reached(_request: Request, exc: RunLimitReached) -> JSONResponse:
    detail = {
        "minute": "Rate limit exceeded. Please wait before starting another run.",
        "running": "Other runs are using every slot. Try again when one finishes. A run waiting for you stays waiting.",
        "day": f"You have started {runs_per_day()} runs today, which is the limit. Try again tomorrow.",
    }[exc.kind]
    return JSONResponse(status_code=429, content={"detail": detail})


@app.middleware("http")
async def protect_responses(request: Request, call_next):
    """API answers are private and pass a last filter for anything shaped like a secret."""
    response = await call_next(request)
    if request.url.path.startswith("/api/"):
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
    if "application/json" in response.headers.get("content-type", "") and not request.url.path.endswith("/stream"):
        body = b"".join([chunk async for chunk in response.body_iterator])
        scrubbed = scrub_secrets_from_text(body.decode("utf-8", errors="ignore")).encode()
        headers = {k: v for k, v in response.headers.items() if k.lower() != "content-length"}
        return Response(content=scrubbed, status_code=response.status_code, headers=headers)
    return response


class LimitBody:
    """Refuses large requests while they arrive, whether or not they admit their size."""

    def __init__(self, app: Any, max_bytes: int) -> None:
        self.app, self.max_bytes = app, max_bytes

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        too_large = JSONResponse(status_code=413, content={"detail": "That request is too large."})
        declared = dict(scope["headers"]).get(b"content-length", b"0")
        if not declared.isdigit() or int(declared) > self.max_bytes:
            return await too_large(scope, receive, send)
        messages, size = [], 0
        while True:
            message = await receive()
            messages.append(message)
            size += len(message.get("body", b""))
            if size > self.max_bytes:
                return await too_large(scope, receive, send)
            if message["type"] != "http.request" or not message.get("more_body"):
                break

        async def replay() -> Any:
            return messages.pop(0) if messages else await receive()

        await self.app(scope, replay, send)


app.add_middleware(LimitBody, max_bytes=256 * 1024)


STORAGE_DOWN = "Syntra can't reach its database, so nothing was started or saved. Try again in a moment."
AI_DOWN = "The AI service isn't set up on this deployment, so runs can't start."


class DemoSearch:
    """Demo runs never touch the network, and never claim to have found a source."""

    async def search(self, query: str, run_id: str | None = None) -> SearchResponse:
        return SearchResponse(query=query, results=[], grounded=False)


class StartRunRequest(BaseModel):
    goal: str = Field(..., min_length=3, max_length=2000)
    mode: Literal["auto", "demo", "live"] = "auto"
    risk_profile: Literal["low", "high"] = "high"
    workflow_id: str | None = Field(default=None, max_length=200)


class MemberRequest(BaseModel):
    user_id: str = Field(..., pattern=r"^[A-Za-z0-9_-]{3,64}$")
    role: Literal["editor", "viewer"]


class GateDecisionRequest(BaseModel):
    """What was decided. Who decided it comes from the verified session, so it isn't accepted here."""

    decision: Literal["approve", "reject", "edit", "send_back"]
    edited_action: str | None = Field(default=None, max_length=4000)
    feedback: str = Field(default="", max_length=4000)
    rerun_from: str | None = Field(default=None, max_length=200)
    notes: str = Field(default="", max_length=4000)


_reconnect = Lock()  # requests run in threads; only one may rebuild the runtime


class SyntraRuntime:
    def __init__(self) -> None:
        self.db: NeonDatabase | None = None
        self.database_configured = False
        self._connected_at = time.monotonic()
        dsn = load_database_url()
        migration_dsn = load_unpooled_database_url()
        if dsn:
            self.database_configured = True
            try:
                candidate = NeonDatabase(dsn, migration_dsn=migration_dsn)
                candidate.init_schema()
                self.db = candidate
            except Exception as exc:
                logging.getLogger("syntra.db").error(
                    "Database unavailable at startup (%s). %s",
                    scrub_secrets_from_text(str(exc)),
                    "Refusing requests until it is back." if is_deployed() else "Runs are kept in memory only.",
                )

        self.event_log = EventLog(db=self.db)
        self.state_store = StateStore(db=self.db)
        self.usage = UsageTracker()
        self.hitl = HITLGateEngine(
            event_log=self.event_log,
            state_store=self.state_store,
            db=self.db,
        )
        self.verifier = ClaimVerifier(event_log=self.event_log, annotate_unverified=True)
        self.search_tool = SearchTool(event_log=self.event_log)
        self.link_checker = LinkChecker(event_log=self.event_log)
        self.rate_limiter = ExecutionRateLimiter()
        # run_id -> user, for every run that is executing right now. Waiting runs are not in here.
        self._slots: dict[str, str] = {}
        self.hitl.on_pause = self.free_slot
        self.tavily_configured = bool(load_tavily_key())
        self.event_log.append(
            run_id="system_startup",
            event_type="state_transition",
            agent="orchestrator",
            message=f"Startup config: tavily_configured={self.tavily_configured}, db_connected={self.db is not None}",
            data={"tavily_configured": self.tavily_configured, "db_connected": self.db is not None},
        )
        self._tasks: dict[str, asyncio.Task[Any]] = {}
        self._swept_at = float("-inf")

        # Initialize default versioned FlowDefinition per session only if not already persisted
        if self.state_store.get_flow("default") is None:
            try:
                self.state_store.save_flow(
                    "default",  # the template every new workflow starts from
                    default_flow_definition().model_dump(mode="json"),
                    base_version=None,
                )
            except FlowConflict:
                pass  # another instance created it first

        real_keys = load_gemini_keys()
        if real_keys:
            self.live_client: GeminiClient | None = GeminiClient(
                keys=real_keys, event_log=self.event_log
            )
        else:
            self.live_client = None

        self.demo_client = self._build_demo_client(risk_profile="high")

    @property
    def storage(self) -> Literal["database", "memory", "unavailable"]:
        if self.db is not None:
            return "database"
        return "unavailable" if is_deployed() else "memory"

    @property
    def ai(self) -> Literal["live", "demo", "unavailable"]:
        """What a new run would use. A deployment never swaps in the simulation by itself."""
        if self.live_client is not None:
            return "live"
        return "unavailable" if is_deployed() else "demo"

    def storage_ready(self) -> bool:
        """On a deployment, retry a lost database every few seconds. Nothing has run without it, so starting over is safe."""
        if self.storage == "unavailable" and self.database_configured and _reconnect.acquire(blocking=False):
            try:
                if self.storage == "unavailable" and time.monotonic() - self._connected_at > 10:
                    self.__init__()  # type: ignore[misc]
            finally:
                _reconnect.release()
        return self.storage != "unavailable"

    def client_for(self, ai_mode: str | None, risk_profile: Literal["low", "high"] = "high") -> tuple[GeminiClient, Any, str] | None:
        """(client, search tool, mode) for a run, or None when a real AI is needed and missing."""
        if ai_mode is None:
            ai_mode = "live" if self.ai == "unavailable" else self.ai
        if ai_mode == "demo":
            return self._build_demo_client(risk_profile=risk_profile), DemoSearch(), "demo"
        if self.live_client is None:
            return None
        return self.live_client, self.search_tool, "live"

    def close_abandoned(self) -> None:
        """At most once a minute per instance, whenever someone looks at their runs."""
        if time.monotonic() - self._swept_at < 60:
            return
        self._swept_at = time.monotonic()
        for run_id in self.state_store.close_abandoned():
            self.event_log.append(
                run_id=run_id, event_type="run_failed", agent="orchestrator",
                message="Closed: the server stopped while this run was working.",
            )

    def limits(self) -> RunLimits:
        return RunLimits(self.rate_limiter.max_requests, self.rate_limiter.max_concurrent, runs_per_day())

    def track(self, run_id: str, task: asyncio.Task[Any]) -> None:
        """Remember a run's task while it works; free its slot and forget it when it ends, however it ends."""

        def done(_task: asyncio.Task[Any]) -> None:
            self.free_slot(run_id)
            if self._tasks.get(run_id) is task:
                del self._tasks[run_id]

        self._tasks[run_id] = task
        task.add_done_callback(done)

    def hold_slot(self, run_id: str, client_key: str) -> bool | None:
        """True if a slot was taken, False if the run already has one, None if all are busy."""
        if run_id in self._slots:
            return False
        if not self.rate_limiter.try_hold(client_key):
            return None
        self._slots[run_id] = client_key
        return True

    def free_slot(self, run_id: str) -> None:
        client_key = self._slots.pop(run_id, None)
        if client_key is not None:
            self.rate_limiter.release(client_key)

    def _build_demo_client(self, *, risk_profile: Literal["low", "high"] = "high") -> GeminiClient:
        rotated_once = [False]

        async def demo_transport(api_key: str, model: str, prompt: str, meta: dict[str, Any] | None):
            await asyncio.sleep(0.3)
            sys_prompt = (meta or {}).get("system_instruction", "")
            if "Planner Agent" in sys_prompt and not rotated_once[0] and api_key.endswith("1001"):
                rotated_once[0] = True
                raise RateLimitError("HTTP 429 RESOURCE_EXHAUSTED (simulated demo rotation)")

            if "Planner Agent" in sys_prompt:
                agent = "planner"
                data = {
                    "reasoning": "Planned risk-tagged steps for requested goal.",
                    "risk_level": risk_profile,
                    "payload": {
                        "goal": prompt[:120],
                        "steps": [
                            {
                                "step_id": "s1",
                                "title": "Inspect context",
                                "description": "Collect relevant constraints and evidence.",
                                "risk_level": "low",
                                "tool_hint": "inspect",
                            }
                        ],
                        "assumptions": [],
                        "overall_risk_level": risk_profile,
                    },
                }
            elif "Researcher Agent" in sys_prompt:
                agent = "researcher"
                data = {
                    "reasoning": "Collected supporting evidence items.",
                    "risk_level": risk_profile,
                    "payload": {
                        "findings": [
                            {
                                "topic": "System Status",
                                "summary": "Orchestrator verified all pipeline stages and safety gates.",
                                "source": "runtime_state",
                                "confidence": 0.94,
                            }
                        ],
                        "open_questions": [],
                        "tool_calls_used": 1,
                    },
                }
            elif "Reviewer Agent" in sys_prompt:
                agent = "reviewer"
                requires_hitl = risk_profile == "high"
                data = {
                    "reasoning": (
                        "High-risk action pauses at HITL approval gate."
                        if requires_hitl
                        else "Read-only low-risk plan."
                    ),
                    "risk_level": risk_profile,
                    "payload": {
                        "approved": not requires_hitl,
                        "requires_hitl": requires_hitl,
                        "risk_level": risk_profile,
                        "concerns": ["Needs operator verification"] if requires_hitl else [],
                        "proposed_action": "Orchestrator verified all pipeline stages and safety gates.",
                        "recommended_edits": [],
                    },
                }
            else:
                agent = "executor"
                data = {
                    "reasoning": "Executed approved action idempotently.",
                    "risk_level": risk_profile,
                    "payload": {
                        "request_id": "req_demo_001",
                        "action_executed": "Execute verified plan",
                        "status": "succeeded",
                        "result_summary": "Orchestrator verified all pipeline stages and safety gates.",
                        "idempotent": True,
                        "artifacts": [],
                    },
                }

            usage = {"prompt_tokens": 110, "completion_tokens": 85}
            self.usage.record(
                run_id="aggregate",
                agent=agent,
                prompt_tokens=usage["prompt_tokens"],
                completion_tokens=usage["completion_tokens"],
            )
            return {"text": json.dumps(data), "usage": usage, "model": model}

        return GeminiClient(
            keys=["demo_key_1001", "demo_key_2002"],
            model="simulated-demo",  # shows in the activity log, so it must not name a real model
            event_log=self.event_log,
            base_backoff_s=4.0,
            transport=demo_transport,
        )


runtime = SyntraRuntime()


@app.get("/api/system/health")
def system_health() -> dict[str, Any]:
    """Collapsed system health: NEVER exposes key count, IDs, active slot, or cooldown timestamps."""
    if not auth_configured() or not runtime.storage_ready() or runtime.ai == "unavailable":
        return {"status": "blocked", "message": "This deployment is missing a service it needs, so runs can't start."}
    client = runtime.live_client or runtime.demo_client
    snap = client.status_snapshot()
    keys = snap.get("keys", [])
    if not keys:
        return {"status": "blocked", "message": "Service temporarily unavailable."}
    available = sum(1 for k in keys if k.get("status") == "available")
    if available == 0:
        return {"status": "blocked", "message": "Service temporarily unavailable."}
    if available < len(keys):
        return {"status": "degraded", "message": "Running at reduced capacity."}
    return {"status": "ok"}


@app.get("/api/health")
def health() -> dict[str, Any]:
    # Backwards-compatible alias delegating to collapsed health
    return system_health()


def ready_user(user: dict[str, Any] = Depends(require_clerk_user)) -> dict[str, Any]:
    """A signed-in user, on a server that can keep what they do."""
    if not runtime.storage_ready():
        raise HTTPException(status_code=503, detail=STORAGE_DOWN)
    return user


@app.get("/api/system/mode")
def system_mode(_user: dict[str, Any] = Depends(require_clerk_user)) -> dict[str, Any]:
    """Whether answers are real or simulated, and whether runs are kept."""
    runtime.storage_ready()
    return {"ai": runtime.ai, "storage": runtime.storage}


def _flow_access(workflow_id: str | None, user: dict[str, Any], *, need: Literal["view", "edit", "own"]) -> tuple[str, str]:
    """(workflow id, role), or refuse. A workflow the user can't see looks the same as one that doesn't exist."""
    uid = user["sub"]
    flow_id = workflow_id or runtime.state_store.own_flow_id(uid)
    role = runtime.state_store.flow_role(flow_id, uid)
    if role is None:
        raise HTTPException(status_code=404, detail="Workflow not found.")
    if need == "own" and role != "owner":
        raise HTTPException(status_code=403, detail="Only the owner can change who has access.")
    if need == "edit" and role == "viewer":
        raise HTTPException(status_code=403, detail="You can view this workflow but not change it. Ask its owner for edit access.")
    return flow_id, role


def _load_flow(flow_id: str, user: dict[str, Any]) -> dict[str, Any]:
    if flow_id == runtime.state_store.own_flow_id(user["sub"]):
        return runtime.state_store.own_flow(user["sub"])
    flow = runtime.state_store.get_flow(flow_id)
    if flow is None:
        raise HTTPException(status_code=404, detail="Workflow not found.")
    return flow


@app.get("/api/workflows")
def list_workflows(user: dict[str, Any] = Depends(ready_user)) -> list[dict[str, str]]:
    uid = user["sub"]
    shared = [
        {"workflow_id": s["session_id"], "role": s["role"], "owner": s["session_id"].removeprefix("user:")}
        for s in runtime.state_store.shared_flows(uid)
    ]
    return [{"workflow_id": runtime.state_store.own_flow_id(uid), "role": "owner", "owner": uid}, *shared]


@app.get("/api/flow")
def get_flow(workflow_id: str | None = Query(default=None, max_length=200), user: dict[str, Any] = Depends(ready_user)) -> dict[str, Any]:
    flow_id, _role = _flow_access(workflow_id, user, need="view")
    return _load_flow(flow_id, user)


@app.put("/api/flow")
def update_flow(flow: FlowDefinition, workflow_id: str | None = Query(default=None, max_length=200), user: dict[str, Any] = Depends(ready_user)) -> dict[str, Any]:
    flow_id, _role = _flow_access(workflow_id, user, need="edit")
    try:
        validate_flow(flow)
    except FlowValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if "version" not in flow.model_fields_set:
        raise HTTPException(status_code=400, detail="Send the version of the workflow you edited.")
    _load_flow(flow_id, user)  # creates the user's own workflow on first use
    try:
        return runtime.state_store.save_flow(flow_id, flow.model_dump(mode="json"), base_version=flow.version)
    except FlowConflict:
        raise HTTPException(
            status_code=409,
            detail="Someone else saved this workflow after you opened it. Your changes were not saved.",
        ) from None


@app.get("/api/flow/members")
def list_members(workflow_id: str | None = Query(default=None, max_length=200), user: dict[str, Any] = Depends(ready_user)) -> list[dict[str, str]]:
    flow_id, _role = _flow_access(workflow_id, user, need="view")
    return runtime.state_store.flow_members(flow_id)


@app.put("/api/flow/members")
def set_member(member: MemberRequest, workflow_id: str | None = Query(default=None, max_length=200), user: dict[str, Any] = Depends(ready_user)) -> list[dict[str, str]]:
    flow_id, _role = _flow_access(workflow_id, user, need="own")
    if member.user_id == user["sub"]:
        raise HTTPException(status_code=400, detail="You already own this workflow.")
    if len(runtime.state_store.flow_members(flow_id)) >= 50:
        raise HTTPException(status_code=400, detail="A workflow can be shared with 50 people at most.")
    runtime.state_store.own_flow(user["sub"])
    runtime.state_store.set_flow_member(flow_id, member.user_id, member.role, by=user["sub"])
    return runtime.state_store.flow_members(flow_id)


@app.delete("/api/flow/members")
def remove_member(user_id: str = Query(max_length=64), workflow_id: str | None = Query(default=None, max_length=200), user: dict[str, Any] = Depends(ready_user)) -> dict[str, bool]:
    """The owner can remove anyone; a member can remove themself."""
    flow_id, _role = _flow_access(workflow_id, user, need="view" if user_id == user["sub"] else "own")
    runtime.state_store.set_flow_member(flow_id, user_id, None, by=user["sub"])
    return {"removed": True}


def _get_owned_run_or_403(run_id: str, user: dict[str, Any]):
    try:
        state = runtime.state_store.fresh(run_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="Run not found.") from exc
    if state.user_id != user["sub"]:
        raise HTTPException(status_code=403, detail="This run belongs to another account.")
    return state


def _run_view(state: Any) -> dict[str, Any]:
    return {**state.model_dump(mode="json"), "storage": runtime.storage}


@app.get("/api/runs")
def list_runs(user: dict[str, Any] = Depends(ready_user)) -> list[dict[str, Any]]:
    runtime.close_abandoned()
    return [{**r, "storage": runtime.storage} for r in runtime.state_store.run_summaries(user["sub"])]


@app.get("/api/runs/{run_id}")
def get_run(run_id: str, user: dict[str, Any] = Depends(ready_user)) -> dict[str, Any]:
    return _run_view(_get_owned_run_or_403(run_id, user))


@app.get("/api/runs/{run_id}/decisions")
def get_run_decisions(run_id: str, user: dict[str, Any] = Depends(ready_user)) -> list[dict[str, Any]]:
    """The approval record: who decided what, and when. Read from the append-only table."""
    _get_owned_run_or_403(run_id, user)
    return runtime.state_store.list_decisions(run_id)


@app.get("/api/runs/{run_id}/events")
def get_run_events(run_id: str, user: dict[str, Any] = Depends(ready_user)) -> list[dict[str, Any]]:
    _get_owned_run_or_403(run_id, user)
    return runtime.event_log.replay(run_id)


@app.get("/api/runs/{run_id}/replay")
def replay_run(run_id: str, user: dict[str, Any] = Depends(ready_user)) -> dict[str, str]:
    _get_owned_run_or_403(run_id, user)
    return {"run_id": run_id, "transcript": format_run_replay(runtime.event_log, run_id)}


_rendering = asyncio.Semaphore(2)  # each report starts a browser


@app.get("/api/runs/{run_id}/report.pdf")
async def download_run_report(
    run_id: str,
    type: Literal["results", "technical"] = "results",
    user: dict[str, Any] = Depends(ready_user),
) -> Response:
    state = (await asyncio.to_thread(_get_owned_run_or_403, run_id, user)).model_dump(mode="json")
    state["decisions"] = await asyncio.to_thread(runtime.state_store.list_decisions, run_id)

    async with _rendering:
        pdf_bytes = await asyncio.to_thread(render_run_pdf_bytes, state, report_type=type)
    suffix = "technical-trace" if type == "technical" else "results"
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="syntra-{run_id}-{suffix}.pdf"'},
    )


@app.post("/api/runs")
async def start_run(req: StartRunRequest, user: dict[str, Any] = Depends(ready_user)) -> dict[str, Any]:
    client_ip = user["sub"]
    chosen = runtime.client_for(None if req.mode == "auto" else req.mode, req.risk_profile)
    if chosen is None:
        raise HTTPException(status_code=503, detail=AI_DOWN)
    client, search_tool, ai_mode = chosen
    flow_id, _role = _flow_access(req.workflow_id, user, need="view")
    allowed, reason = runtime.rate_limiter.check_and_acquire(
        client_ip,
        is_high_risk=(req.risk_profile == "high"),
    )
    if not allowed:
        return JSONResponse(status_code=429, content={"detail": reason})

    try:
        cleaned_goal = validate_user_goal(req.goal)
    except ValueError as exc:
        runtime.rate_limiter.release(client_ip)
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    try:
        flagged, _hits = detect_prompt_injection(cleaned_goal)
        delimited_goal = wrap_untrusted_data("user_input", cleaned_goal)

        flow_dict = _load_flow(flow_id, user)
        active_flow = FlowDefinition.model_validate(flow_dict)

        orch = Orchestrator(
            client,
            event_log=runtime.event_log,
            state_store=runtime.state_store,
            hitl_engine=runtime.hitl,
            verifier=runtime.verifier,
            search_tool=search_tool,
            link_checker=runtime.link_checker,
            budgets=RunBudgets(wall_clock_timeout_s=run_seconds()),
        )
        run_state = runtime.state_store.create_run(
            cleaned_goal,
            user_id=user.get("sub"),
            flow_definition=flow_dict,
            ai_mode=ai_mode,
            workflow_id=flow_id,
            limits=runtime.limits(),
            writer="orchestrator",
        )
        run_id = run_state.run_id
    except BaseException:
        runtime.rate_limiter.release(client_ip)
        raise
    runtime._slots[run_id] = client_ip

    async def _runner() -> None:
        await orch.run(
            delimited_goal,
            run_id=run_id,
            flow=active_flow,
            untrusted_flagged=flagged,
        )
        # Restore clean human-readable goal text for display/reports
        runtime.state_store.update(run_id, writer="orchestrator", goal=cleaned_goal)

    task = asyncio.create_task(_runner())
    runtime.track(run_id, task)
    if os.getenv("VERCEL") == "1":
        # Serverless functions freeze after response returns; wait for completion or HITL pause.
        await _wait_until_done_or_paused(task, run_id)
        cur = runtime.state_store.get(run_id)
        return {
            "run_id": run_id,
            "status": cur.status,
            "ai_mode": ai_mode,
            "untrusted_flagged": flagged,
        }
    return {
        "run_id": run_id,
        "status": "started",
        "ai_mode": ai_mode,
        "untrusted_flagged": flagged,
    }


async def _wait_until_done_or_paused(task: asyncio.Task[Any], run_id: str) -> None:
    while not task.done():
        if runtime.state_store.get(run_id).status == "awaiting_hitl":
            return
        await asyncio.sleep(0.05)
    task.result()


@app.get("/api/gates")
def list_pending_gates(user: dict[str, Any] = Depends(ready_user)) -> list[dict[str, Any]]:
    return [s.pending_gate for s in runtime.state_store.waiting_runs(user["sub"]) if s.pending_gate]


@app.post("/api/gates/{gate_id}/decision")
async def submit_gate_decision(gate_id: str, req: GateDecisionRequest, user: dict[str, Any] = Depends(ready_user)) -> dict[str, Any]:
    if req.decision == "edit" and not (req.edited_action and req.edited_action.strip()):
        raise HTTPException(status_code=400, detail="edited_action must be non-empty when decision='edit'.")
    if req.decision == "send_back" and not req.feedback.strip():
        raise HTTPException(status_code=400, detail="feedback is mandatory when decision='send_back'.")

    if req.decision == "reject" and runtime.hitl.config.require_notes_on_reject and not req.notes.strip():
        raise HTTPException(status_code=400, detail="Give a reason for rejecting. It is kept with the run.")

    # Only the run's owner can decide. The stored run is the authority, not anything in the request.
    uid = user["sub"]
    state = next(iter(runtime.state_store.waiting_runs(uid, gate_id)), None)
    if state is None:
        held = next((g.run_id for g in runtime.hitl.pending_gates() if g.gate_id == gate_id), None)
        if held is not None:
            _get_owned_run_or_403(held, user)
        raise HTTPException(status_code=404, detail="This approval isn't waiting any more. It may already have been decided.")
    run_id = state.run_id

    # A run keeps the kind of AI it started with: a real run is never finished by the simulation.
    chosen = runtime.client_for(state.ai_mode)
    if chosen is None and req.decision != "reject":
        raise HTTPException(status_code=503, detail="The AI service isn't available, so this run can't continue yet. It is still waiting for you.")
    client, search_tool, ai_mode = chosen or (runtime.demo_client, DemoSearch(), state.ai_mode)

    email = user.get("email")
    outcome = runtime.hitl.make_outcome(
        context=GateContext.model_validate(state.pending_gate),
        decision=req.decision,
        decided_by=uid,
        decided_by_email=email[:200] if isinstance(email, str) else None,
        session_id=user.get("sid") if isinstance(user.get("sid"), str) else None,
        identity="verified_session",
        edited_action=req.edited_action.strip() if req.edited_action else None,
        feedback=req.feedback,
        rerun_from=req.rerun_from,
        notes=req.notes.strip(),
    )

    # Approving, editing or sending back resumes the run, so it needs a slot again.
    took_slot: bool | None = False
    if req.decision != "reject":
        took_slot = runtime.hold_slot(run_id, uid)
        if took_slot is None:
            raise HTTPException(
                status_code=429,
                detail="Other runs are using every slot. This one is still waiting for you: try again when one finishes.",
            )

    # Claim and record in one step, before acting: a gate is decided once, and never without a record.
    try:
        claimed = runtime.state_store.claim_gate(
            run_id, gate_id, outcome.model_dump(mode="json"),
            max_running=runtime.rate_limiter.max_concurrent if req.decision != "reject" else None,
        )
    except BaseException:
        if took_slot:
            runtime.free_slot(run_id)
        raise
    if not claimed:
        if took_slot:
            runtime.free_slot(run_id)
        raise HTTPException(status_code=409, detail="This approval was already decided.")
    runtime.hitl.log_decision(outcome)

    accepted = {"gate_id": gate_id, "accepted": True, "decision": req.decision}
    if runtime.hitl.deliver(outcome):
        if os.getenv("VERCEL") == "1":
            # The function freezes once it answers, so let the run get to its next stop first.
            task = runtime._tasks.get(run_id)
            if task is not None:
                await _wait_until_done_or_paused(task, run_id)
        return accepted

    # No waiter here (restart or another serverless instance): resume the saved run.
    try:
        if ai_mode is not None and state.ai_mode is None:
            runtime.state_store.update(run_id, writer="orchestrator", ai_mode=ai_mode)
        orch = Orchestrator(
            client,
            event_log=runtime.event_log,
            state_store=runtime.state_store,
            hitl_engine=runtime.hitl,
            verifier=runtime.verifier,
            search_tool=search_tool,
            link_checker=runtime.link_checker,
            budgets=RunBudgets(wall_clock_timeout_s=run_seconds()),
        )
        task = asyncio.create_task(
            orch.run(
                wrap_untrusted_data("user_input", state.goal),
                run_id=run_id,
                flow=FlowDefinition.model_validate(
                    state.flow_definition or default_flow_definition().model_dump(mode="json")
                ),
                resume_outcome=outcome,
            )
        )
    except BaseException:
        runtime.free_slot(run_id)
        raise
    runtime.track(run_id, task)
    await _wait_until_done_or_paused(task, run_id)
    return accepted


_streams: Counter[str] = Counter()


@app.get("/api/events/stream")
async def stream_events(run_id: str | None = None, user: dict[str, Any] = Depends(ready_user)):
    uid = user.get("sub")
    if run_id is not None:
        _get_owned_run_or_403(run_id, user)
    if _streams[uid] >= 3:
        raise HTTPException(status_code=429, detail="Too many live streams are open for this account.")

    def _is_owned_event(entry_run_id: str) -> bool:
        if entry_run_id == "system_startup":
            return False
        try:
            state = runtime.state_store.get(entry_run_id)
            return state.user_id == uid
        except KeyError:
            return False

    async def event_gen():
        _streams[uid] += 1
        queue = runtime.event_log.subscribe(run_id=run_id)
        try:
            existing = (
                runtime.event_log.get_by_run(run_id)
                if run_id
                else [e for e in runtime.event_log.all_events()[-50:] if _is_owned_event(e.run_id)]
            )
            for item in existing:
                yield {"event": "syntra_event", "data": scrub_secrets_from_text(item.model_dump_json())}
            if os.getenv("VERCEL") == "1":
                return
            while True:
                entry = await queue.get()
                if run_id is None and not _is_owned_event(entry.run_id):
                    continue
                yield {"event": "syntra_event", "data": scrub_secrets_from_text(entry.model_dump_json())}
        finally:
            runtime.event_log.unsubscribe(queue)
            _streams[uid] -= 1
            if _streams[uid] <= 0:
                del _streams[uid]

    return EventSourceResponse(event_gen())


UI_DIST = Path(__file__).resolve().parent.parent / "ui" / "dist"
if UI_DIST.exists():
    app.mount("/assets", StaticFiles(directory=UI_DIST / "assets"), name="assets")

    @app.get("/")
    async def serve_index():
        return FileResponse(UI_DIST / "index.html")

    @app.get("/favicon.svg")
    async def serve_favicon():
        icon_path = UI_DIST / "favicon.svg"
        if not icon_path.exists():
            raise HTTPException(status_code=404, detail="Not found")
        return FileResponse(icon_path, media_type="image/svg+xml")

    @app.get("/og-preview.svg")
    async def serve_og_preview():
        og_path = UI_DIST / "og-preview.svg"
        if not og_path.exists():
            raise HTTPException(status_code=404, detail="Not found")
        return FileResponse(og_path, media_type="image/svg+xml")
