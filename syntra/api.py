"""FastAPI backend exposing Syntra runs, SSE event log, FlowDefinition, collapsed health, and on-demand PDF."""

from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
from typing import Any, Literal

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from sse_starlette.sse import EventSourceResponse

from syntra.cost import UsageTracker
from syntra.event_log import EventLog
from syntra.flow import FlowDefinition, FlowValidationError, default_flow_definition, validate_flow
from syntra.gemini_client import GeminiClient, RateLimitError, load_gemini_keys
from syntra.hitl import HITLGateEngine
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
from syntra.state import StateStore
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
        self.event_log = EventLog()
        self.state_store = StateStore()
        self.usage = UsageTracker()
        self.hitl = HITLGateEngine(event_log=self.event_log, state_store=self.state_store)
        self.verifier = ClaimVerifier(event_log=self.event_log, annotate_unverified=True)
        self.search_tool = SearchTool(event_log=self.event_log)
        self.rate_limiter = ExecutionRateLimiter()
        self.tavily_configured = bool(load_tavily_key())
        self.event_log.append(
            run_id="system_startup",
            event_type="state_transition",
            agent="orchestrator",
            message=f"Startup config: tavily_configured={self.tavily_configured}",
            data={"tavily_configured": self.tavily_configured},
        )
        self._tasks: dict[str, asyncio.Task[Any]] = {}

        # Initialize default versioned FlowDefinition per session
        self.state_store.set_flow(
            "default",
            default_flow_definition().model_dump(mode="json"),
            writer="orchestrator",
        )

        real_keys = load_gemini_keys()
        if real_keys:
            self.live_client: GeminiClient | None = GeminiClient(
                keys=real_keys, event_log=self.event_log
            )
        else:
            self.live_client = None

        self.demo_client = self._build_demo_client(risk_profile="high")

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
async def get_flow(session_id: str = "default") -> dict[str, Any]:
    flow = runtime.state_store.get_flow(session_id)
    if flow is None:
        flow = default_flow_definition().model_dump(mode="json")
    return flow


@app.put("/api/flow")
async def update_flow(flow: FlowDefinition, session_id: str = "default") -> dict[str, Any]:
    try:
        validate_flow(flow)
    except FlowValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return runtime.state_store.set_flow(
        session_id,
        flow.model_dump(mode="json"),
        writer="orchestrator",
    )


@app.get("/api/runs")
async def list_runs() -> list[dict[str, Any]]:
    return [r.model_dump(mode="json") for r in runtime.state_store.list_runs()]


@app.get("/api/runs/{run_id}")
async def get_run(run_id: str) -> dict[str, Any]:
    try:
        return runtime.state_store.get(run_id).model_dump(mode="json")
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@app.get("/api/runs/{run_id}/events")
async def get_run_events(run_id: str) -> list[dict[str, Any]]:
    return runtime.event_log.replay(run_id)


@app.get("/api/runs/{run_id}/replay")
async def replay_run(run_id: str) -> dict[str, str]:
    return {"run_id": run_id, "transcript": format_run_replay(runtime.event_log, run_id)}


@app.get("/api/runs/{run_id}/report.pdf")
async def download_run_report(
    run_id: str,
    type: Literal["results", "technical"] = "results",
) -> Response:
    try:
        state = runtime.state_store.get(run_id).model_dump(mode="json")
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    pdf_bytes = await asyncio.to_thread(render_run_pdf_bytes, state, report_type=type)
    suffix = "technical-trace" if type == "technical" else "results"
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="syntra-{run_id}-{suffix}.pdf"'},
    )


@app.post("/api/runs")
async def start_run(req: StartRunRequest, request: Request) -> dict[str, Any]:
    client_ip = request.client.host if request.client else "local"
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
        flow_definition=flow_dict,
        writer="orchestrator",
    )
    run_id = run_state.run_id

    async def _runner() -> None:
        try:
            await orch.run(
                delimited_goal,
                run_id=run_id,
                flow=active_flow,
                untrusted_flagged=flagged,
            )
            # Restore clean human-readable goal text for display/reports
            runtime.state_store.update(run_id, writer="orchestrator", goal=cleaned_goal)
        finally:
            runtime.rate_limiter.release(client_ip)

    task = asyncio.create_task(_runner())
    runtime._tasks[run_id] = task
    return {
        "run_id": run_id,
        "status": "started",
        "untrusted_flagged": flagged,
    }


@app.get("/api/gates")
async def list_pending_gates() -> list[dict[str, Any]]:
    return [g.model_dump(mode="json") for g in runtime.hitl.pending_gates()]


@app.post("/api/gates/{gate_id}/decision")
async def submit_gate_decision(gate_id: str, req: GateDecisionRequest) -> dict[str, Any]:
    try:
        ok = runtime.hitl.submit_decision(
            gate_id=gate_id,
            decision=req.decision,
            decided_by=req.decided_by,
            edited_action=req.edited_action,
            feedback=req.feedback,
            rerun_from=req.rerun_from,
            notes=req.notes,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if not ok:
        raise HTTPException(status_code=404, detail=f"Gate {gate_id} is not pending or already decided.")
    return {"gate_id": gate_id, "accepted": True, "decision": req.decision}


@app.get("/api/events/stream")
async def stream_events(run_id: str | None = None):
    queue = runtime.event_log.subscribe(run_id=run_id)

    async def event_gen():
        try:
            existing = (
                runtime.event_log.get_by_run(run_id)
                if run_id
                else runtime.event_log.all_events()[-50:]
            )
            for item in existing:
                yield {"event": "syntra_event", "data": item.model_dump_json()}
            while True:
                entry = await queue.get()
                yield {"event": "syntra_event", "data": entry.model_dump_json()}
        finally:
            runtime.event_log.unsubscribe(queue)

    return EventSourceResponse(event_gen())


UI_DIST = Path(__file__).resolve().parent.parent / "ui" / "dist"
if UI_DIST.exists():
    app.mount("/assets", StaticFiles(directory=UI_DIST / "assets"), name="assets")

    @app.get("/")
    async def serve_index():
        return FileResponse(UI_DIST / "index.html")
