"""FastAPI backend exposing Syntra runs, SSE event log, FlowDefinition, collapsed health, and on-demand PDF."""

from __future__ import annotations

import asyncio
import json
import logging
import os
from pathlib import Path
from typing import Any, Literal

from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from sse_starlette.sse import EventSourceResponse

from syntra.auth import require_clerk_user
from syntra.cost import UsageTracker
from syntra.db import NeonDatabase, load_database_url, load_unpooled_database_url
from syntra.event_log import EventLog
from syntra.flow import FlowDefinition, FlowValidationError, default_flow_definition, validate_flow
from syntra.gemini_client import GeminiClient, RateLimitError, load_gemini_keys
from syntra.hitl import GateContext, HITLGateEngine
from syntra.observability import configure_structured_logging, format_run_replay
from syntra.orchestrator import Orchestrator
from syntra.pdf_report import render_run_pdf_bytes
from syntra.search_tool import SearchTool, load_tavily_key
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
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.middleware("http")
async def secret_scrubbing_middleware(request: Request, call_next):
    response = await call_next(request)
    content_type = response.headers.get("content-type", "")
    if "application/json" in content_type and not request.url.path.endswith("/stream"):
        chunks: list[bytes] = []
        async for chunk in response.body_iterator:
            chunks.append(chunk)
        raw = b"".join(chunks).decode("utf-8", errors="ignore")
        scrubbed = scrub_secrets_from_text(raw)
        return Response(
            content=scrubbed,
            status_code=response.status_code,
            media_type="application/json",
        )
    return response


class StartRunRequest(BaseModel):
    goal: str = Field(..., min_length=3, max_length=2000)
    mode: Literal["auto", "demo", "live"] = "auto"
    risk_profile: Literal["low", "high"] = "high"


class GateDecisionRequest(BaseModel):
    decision: Literal["approve", "reject", "edit", "send_back"]
    decided_by: str = "operator"
    edited_action: str | None = None
    feedback: str = ""
    rerun_from: str | None = None
    notes: str = ""


class SyntraRuntime:
    def __init__(self) -> None:
        self.db: NeonDatabase | None = None
        dsn = load_database_url()
        migration_dsn = load_unpooled_database_url()
        if dsn:
            try:
                candidate = NeonDatabase(dsn, migration_dsn=migration_dsn)
                candidate.init_schema()
                self.db = candidate
            except Exception as exc:
                logging.getLogger("syntra.db").warning(
                    "Neon Postgres unavailable at startup (%s); falling back to memory.",
                    scrub_secrets_from_text(str(exc)),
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

        # Initialize default versioned FlowDefinition per session only if not already persisted
        if self.state_store.get_flow("default") is None:
            try:
                self.state_store.save_flow(
                    "default",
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
            model="gemini-3.5-flash-lite",
            event_log=self.event_log,
            base_backoff_s=4.0,
            transport=demo_transport,
        )


runtime = SyntraRuntime()


@app.get("/api/system/health")
async def system_health() -> dict[str, Any]:
    """Collapsed system health: NEVER exposes key count, IDs, active slot, or cooldown timestamps."""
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
async def health() -> dict[str, Any]:
    # Backwards-compatible alias delegating to collapsed health
    return await system_health()


@app.get("/api/flow")
async def get_flow(session_id: str = "default", _user: dict[str, Any] = Depends(require_clerk_user)) -> dict[str, Any]:
    flow = runtime.state_store.get_flow(session_id)
    if flow is None:
        flow = default_flow_definition().model_dump(mode="json")
    return flow


@app.put("/api/flow")
async def update_flow(flow: FlowDefinition, session_id: str = "default", _user: dict[str, Any] = Depends(require_clerk_user)) -> dict[str, Any]:
    try:
        validate_flow(flow)
    except FlowValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if "version" not in flow.model_fields_set:
        raise HTTPException(status_code=400, detail="Send the version of the workflow you edited.")
    exists = runtime.state_store.get_flow(session_id) is not None
    try:
        return runtime.state_store.save_flow(
            session_id,
            flow.model_dump(mode="json"),
            base_version=flow.version if exists else None,
        )
    except FlowConflict:
        raise HTTPException(
            status_code=409,
            detail="Someone else saved this workflow after you opened it. Your changes were not saved.",
        ) from None


def _get_owned_run_or_403(run_id: str, user: dict[str, Any]):
    try:
        state = runtime.state_store.get(run_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    if state.user_id and state.user_id != user.get("sub"):
        raise HTTPException(status_code=403, detail="Forbidden")
    return state


@app.get("/api/runs")
async def list_runs(user: dict[str, Any] = Depends(require_clerk_user)) -> list[dict[str, Any]]:
    runs = runtime.state_store.list_runs(user_id=user.get("sub"))
    return [r.model_dump(mode="json") for r in runs]


@app.get("/api/runs/{run_id}")
async def get_run(run_id: str, user: dict[str, Any] = Depends(require_clerk_user)) -> dict[str, Any]:
    return _get_owned_run_or_403(run_id, user).model_dump(mode="json")


@app.get("/api/runs/{run_id}/events")
async def get_run_events(run_id: str, user: dict[str, Any] = Depends(require_clerk_user)) -> list[dict[str, Any]]:
    _get_owned_run_or_403(run_id, user)
    return runtime.event_log.replay(run_id)


@app.get("/api/runs/{run_id}/replay")
async def replay_run(run_id: str, user: dict[str, Any] = Depends(require_clerk_user)) -> dict[str, str]:
    _get_owned_run_or_403(run_id, user)
    return {"run_id": run_id, "transcript": format_run_replay(runtime.event_log, run_id)}


@app.get("/api/runs/{run_id}/report.pdf")
async def download_run_report(
    run_id: str,
    type: Literal["results", "technical"] = "results",
    user: dict[str, Any] = Depends(require_clerk_user),
) -> Response:
    state = _get_owned_run_or_403(run_id, user).model_dump(mode="json")

    pdf_bytes = await asyncio.to_thread(render_run_pdf_bytes, state, report_type=type)
    suffix = "technical-trace" if type == "technical" else "results"
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="syntra-{run_id}-{suffix}.pdf"'},
    )


@app.post("/api/runs")
async def start_run(req: StartRunRequest, request: Request, user: dict[str, Any] = Depends(require_clerk_user)) -> dict[str, Any]:
    client_ip = user.get("sub") or (request.client.host if request.client else "local")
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

        use_live = (
            (req.mode == "live" and runtime.live_client is not None)
            or (req.mode == "auto" and runtime.live_client is not None)
        )
        client = runtime.live_client if (use_live and runtime.live_client is not None) else runtime._build_demo_client(risk_profile=req.risk_profile)

        flow_dict = runtime.state_store.get_flow("default") or default_flow_definition().model_dump(mode="json")
        active_flow = FlowDefinition.model_validate(flow_dict)

        orch = Orchestrator(
            client,
            event_log=runtime.event_log,
            state_store=runtime.state_store,
            hitl_engine=runtime.hitl,
            verifier=runtime.verifier,
            search_tool=runtime.search_tool,
        )
        run_state = runtime.state_store.create_run(
            cleaned_goal,
            user_id=user.get("sub"),
            flow_definition=flow_dict,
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
    # A done callback also fires for a task cancelled before it ever started.
    task.add_done_callback(lambda _task: runtime.free_slot(run_id))
    runtime._tasks[run_id] = task
    if os.getenv("VERCEL") == "1":
        # Serverless functions freeze after response returns; wait for completion or HITL pause.
        await _wait_until_done_or_paused(task, run_id)
        cur = runtime.state_store.get(run_id)
        return {
            "run_id": run_id,
            "status": cur.status,
            "untrusted_flagged": flagged,
        }
    return {
        "run_id": run_id,
        "status": "started",
        "untrusted_flagged": flagged,
    }


async def _wait_until_done_or_paused(task: asyncio.Task[Any], run_id: str) -> None:
    while not task.done():
        if runtime.state_store.get(run_id).status == "awaiting_hitl":
            return
        await asyncio.sleep(0.05)
    task.result()


@app.get("/api/gates")
async def list_pending_gates(user: dict[str, Any] = Depends(require_clerk_user)) -> list[dict[str, Any]]:
    uid = user.get("sub")
    owned: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    for gate in runtime.hitl.pending_gates():
        try:
            state = runtime.state_store.get(gate.run_id)
            if state.user_id and state.user_id != uid:
                continue
        except KeyError:
            pass
        seen_ids.add(gate.gate_id)
        owned.append(gate.model_dump(mode="json"))

    # Also surface awaiting_hitl gates persisted in StateStore/Neon across stateless lambdas.
    for state in runtime.state_store.list_runs(user_id=uid):
        if state.status == "awaiting_hitl" and state.pending_gate:
            gid = state.pending_gate.get("gate_id")
            if gid and gid not in seen_ids:
                seen_ids.add(gid)
                owned.append(state.pending_gate)
    return owned


@app.post("/api/gates/{gate_id}/decision")
async def submit_gate_decision(gate_id: str, req: GateDecisionRequest, user: dict[str, Any] = Depends(require_clerk_user)) -> dict[str, Any]:
    if req.decision == "edit" and not (req.edited_action and req.edited_action.strip()):
        raise HTTPException(status_code=400, detail="edited_action must be non-empty when decision='edit'.")
    if req.decision == "send_back" and not req.feedback.strip():
        raise HTTPException(status_code=400, detail="feedback is mandatory when decision='send_back'.")

    # A waiter on this instance knows its run; otherwise look for the gate in persisted state.
    uid = user.get("sub")
    run_id = next((g.run_id for g in runtime.hitl.pending_gates() if g.gate_id == gate_id), None)
    if run_id is not None:
        _get_owned_run_or_403(run_id, user)
    gate_ctx: dict[str, Any] | None = None
    for s in runtime.state_store.list_runs(user_id=uid):
        if s.status == "awaiting_hitl" and (s.pending_gate or {}).get("gate_id") == gate_id:
            run_id, gate_ctx = s.run_id, s.pending_gate
            break
    if run_id is None:
        raise HTTPException(status_code=404, detail=f"Gate {gate_id} is not pending or already decided.")

    # Approving, editing or sending back resumes the run, so it needs a slot again.
    took_slot: bool | None = False
    if req.decision != "reject":
        took_slot = runtime.hold_slot(run_id, uid)
        if took_slot is None:
            raise HTTPException(
                status_code=429,
                detail="Other runs are using every slot. This one is still waiting for you: try again when one finishes.",
            )

    # Claim before acting so a gate is decided exactly once.
    if not runtime.state_store.claim_gate(run_id, gate_id):
        if took_slot:
            runtime.free_slot(run_id)
        raise HTTPException(status_code=409, detail=f"Gate {gate_id} was already decided.")

    decision = {
        "decision": req.decision,
        "decided_by": req.decided_by,
        "edited_action": req.edited_action.strip() if req.edited_action else None,
        "feedback": req.feedback,
        "rerun_from": req.rerun_from,
        "notes": req.notes,
    }
    accepted = {"gate_id": gate_id, "accepted": True, "decision": req.decision}
    if runtime.hitl.submit_decision(gate_id=gate_id, **decision):
        return accepted
    if gate_ctx is None:
        runtime.free_slot(run_id)
        raise HTTPException(status_code=409, detail=f"Gate {gate_id} was already decided.")

    # No waiter here (restart or another serverless instance): resume the saved run.
    try:
        state = runtime.state_store.get(run_id)
        outcome = runtime.hitl.record_decision(context=GateContext.model_validate(gate_ctx), **decision)
        orch = Orchestrator(
            runtime.live_client or runtime._build_demo_client(risk_profile="high"),
            event_log=runtime.event_log,
            state_store=runtime.state_store,
            hitl_engine=runtime.hitl,
            verifier=runtime.verifier,
            search_tool=runtime.search_tool,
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
    task.add_done_callback(lambda _task: runtime.free_slot(run_id))
    runtime._tasks[run_id] = task
    await _wait_until_done_or_paused(task, run_id)
    return accepted


@app.get("/api/events/stream")
async def stream_events(run_id: str | None = None, user: dict[str, Any] = Depends(require_clerk_user)):
    uid = user.get("sub")
    if run_id is not None:
        _get_owned_run_or_403(run_id, user)
    queue = runtime.event_log.subscribe(run_id=run_id)

    def _is_owned_event(entry_run_id: str) -> bool:
        if entry_run_id == "system_startup":
            return False
        try:
            state = runtime.state_store.get(entry_run_id)
            return not state.user_id or state.user_id == uid
        except KeyError:
            return False

    async def event_gen():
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
