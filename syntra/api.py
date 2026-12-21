"""FastAPI backend exposing Syntra runs, SSE event log streaming, HITL decisions, and key status."""

from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
from typing import Any, Literal

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from sse_starlette.sse import EventSourceResponse

from syntra.cost import UsageTracker
from syntra.event_log import EventLog
from syntra.gemini_client import GeminiClient, RateLimitError, load_gemini_keys
from syntra.hitl import HITLGateEngine
from syntra.observability import configure_structured_logging, format_run_replay
from syntra.orchestrator import Orchestrator
from syntra.state import StateStore

configure_structured_logging(os.getenv("SYNTRA_LOG_LEVEL", "INFO"))

app = FastAPI(title="Syntra Control Plane API", version="0.1.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)


class StartRunRequest(BaseModel):
    goal: str = Field(..., min_length=3, max_length=500)
    mode: Literal["auto", "demo", "live"] = "auto"
    risk_profile: Literal["low", "high"] = "high"


class GateDecisionRequest(BaseModel):
    decision: Literal["approve", "reject", "edit"]
    decided_by: str = "operator"
    edited_action: str | None = None
    notes: str = ""


class SyntraRuntime:
    def __init__(self) -> None:
        self.event_log = EventLog()
        self.state_store = StateStore()
        self.usage = UsageTracker()
        self.hitl = HITLGateEngine(event_log=self.event_log, state_store=self.state_store)
        self._tasks: dict[str, asyncio.Task[Any]] = {}

        real_keys = load_gemini_keys()
        if real_keys:
            self.live_client: GeminiClient | None = GeminiClient(
                keys=real_keys, event_log=self.event_log
            )
        else:
            self.live_client = None

        # Safe demo client simulating multi-key rotation without spending quota
        self.demo_client = self._build_demo_client(risk_profile="high")

    def _build_demo_client(self, *, risk_profile: Literal["low", "high"] = "high") -> GeminiClient:
        rotated_once = [False]

        async def demo_transport(api_key: str, model: str, prompt: str, meta: dict[str, Any] | None):
            await asyncio.sleep(0.35)
            sys_prompt = (meta or {}).get("system_instruction", "")
            if "Planner Agent" in sys_prompt and not rotated_once[0] and api_key.endswith("1001"):
                rotated_once[0] = True
                raise RateLimitError("HTTP 429 RESOURCE_EXHAUSTED (simulated demo rotation)")

            if "Planner Agent" in sys_prompt:
                agent = "planner"
                data = {
                    "reasoning": (
                        "Production policy update affects live traffic; tagging high risk so "
                        "the Reviewer and HITL gate inspect the exact change."
                        if risk_profile == "high"
                        else "Read-only summary with zero side effects."
                    ),
                    "risk_level": risk_profile,
                    "payload": {
                        "goal": prompt.splitlines()[1] if "\n" in prompt else prompt,
                        "steps": [
                            {
                                "step_id": "s1",
                                "title": "Inspect current configuration",
                                "description": "Read active runtime limits and key-pool health.",
                                "risk_level": "low",
                                "tool_hint": "inspect_config",
                            },
                            {
                                "step_id": "s2",
                                "title": "Prepare proposed change" if risk_profile == "high" else "Draft summary",
                                "description": (
                                    "Stage updated rate-limit routing table for approval."
                                    if risk_profile == "high"
                                    else "Compile concise status summary from local trace."
                                ),
                                "risk_level": risk_profile,
                                "tool_hint": "stage_change" if risk_profile == "high" else "write_summary",
                            },
                        ],
                        "assumptions": ["Fallback keys are available in rotation pool"],
                        "overall_risk_level": risk_profile,
                    },
                }
            elif "Researcher Agent" in sys_prompt:
                agent = "researcher"
                data = {
                    "reasoning": "Cross-checked free-tier quotas across the 4-key rotation pool.",
                    "risk_level": risk_profile,
                    "payload": {
                        "findings": [
                            {
                                "topic": "Per-key Free-Tier Limits",
                                "summary": "Gemini 3.5 Flash Lite allows 15 RPM, 250K TPM, and 500 RPD per key.",
                                "source": "runtime_config",
                                "confidence": 0.96,
                            },
                            {
                                "topic": "Rotation Resilience",
                                "summary": "Round-robin selection with exponential backoff avoided request loss on 429.",
                                "source": "event_log",
                                "confidence": 0.93,
                            },
                        ],
                        "open_questions": ["Confirm whether peak traffic exceeds 60 RPM aggregate"],
                        "tool_calls_used": 1,
                    },
                }
            elif "Reviewer Agent" in sys_prompt:
                agent = "reviewer"
                requires_hitl = risk_profile == "high"
                data = {
                    "reasoning": (
                        "Proposed routing update modifies production fallback behavior; "
                        "human operator must approve, edit, or reject before Executor acts."
                        if requires_hitl
                        else "Read-only summary verified with no external writes."
                    ),
                    "risk_level": risk_profile,
                    "payload": {
                        "approved": not requires_hitl,
                        "requires_hitl": requires_hitl,
                        "risk_level": risk_profile,
                        "concerns": (
                            ["Production traffic routing change requires operator verification"]
                            if requires_hitl
                            else []
                        ),
                        "proposed_action": (
                            "Promote updated 4-key rate-limit policy to active routing table"
                            if requires_hitl
                            else "Write local summary report from verified run trace"
                        ),
                        "recommended_edits": (
                            ["Apply to canary pool first before full fleet rollout"]
                            if requires_hitl
                            else []
                        ),
                    },
                }
            else:
                agent = "executor"
                action_line = "Executed approved action"
                for line in prompt.splitlines():
                    if line.startswith("Approved action to execute:"):
                        continue
                    if line.strip() and action_line == "Executed approved action":
                        action_line = line.strip()
                        break
                data = {
                    "reasoning": "Executed only the approved/edited action with idempotent request_id.",
                    "risk_level": risk_profile,
                    "payload": {
                        "request_id": "req_demo_001",
                        "action_executed": action_line,
                        "status": "succeeded",
                        "result_summary": f"Completed cleanly: {action_line}",
                        "idempotent": True,
                        "artifacts": ["syntra-run-summary.json"],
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
            keys=["demo_key_1001", "demo_key_2002", "demo_key_3003", "demo_key_4004"],
            model="gemini-3.5-flash-lite",
            event_log=self.event_log,
            base_backoff_s=8.0,
            transport=demo_transport,
        )


runtime = SyntraRuntime()


@app.get("/api/health")
async def health() -> dict[str, Any]:
    return {
        "status": "ok",
        "live_keys_configured": runtime.live_client is not None,
        "model": (runtime.live_client or runtime.demo_client).model,
    }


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


@app.post("/api/runs")
async def start_run(req: StartRunRequest) -> dict[str, Any]:
    use_live = (
        (req.mode == "live" and runtime.live_client is not None)
        or (req.mode == "auto" and runtime.live_client is not None)
    )
    if use_live and runtime.live_client is not None:
        client = runtime.live_client
    else:
        client = runtime._build_demo_client(risk_profile=req.risk_profile)
        runtime.demo_client = client

    orch = Orchestrator(
        client,
        event_log=runtime.event_log,
        state_store=runtime.state_store,
        hitl_engine=runtime.hitl,
    )
    run_state = runtime.state_store.create_run(req.goal, writer="orchestrator")
    run_id = run_state.run_id

    async def _runner() -> None:
        final_state = await orch.run(req.goal, run_id=run_id)
        if use_live:
            runtime.usage.record(
                run_id=run_id,
                agent="live_pipeline",
                prompt_tokens=max(1, len(final_state.goal) // 2),
                completion_tokens=max(1, len(str(final_state.execution or "")) // 4),
            )

    task = asyncio.create_task(_runner())
    runtime._tasks[run_id] = task
    return {"run_id": run_id, "status": "started", "mode": "live" if use_live else "demo"}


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
            notes=req.notes,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if not ok:
        raise HTTPException(status_code=404, detail=f"Gate {gate_id} is not pending or already decided.")
    return {"gate_id": gate_id, "accepted": True, "decision": req.decision}


@app.get("/api/keys/status")
async def keys_status() -> dict[str, Any]:
    client = runtime.live_client or runtime.demo_client
    snap = client.status_snapshot()
    snap["live_keys_configured"] = runtime.live_client is not None
    snap["usage"] = runtime.usage.snapshot_all()
    return snap


@app.get("/api/events/stream")
async def stream_events(run_id: str | None = None):
    queue = runtime.event_log.subscribe(run_id=run_id)

    async def event_gen():
        try:
            # Send existing snapshot first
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


# Serve built UI when dist/ exists
UI_DIST = Path(__file__).resolve().parent.parent / "ui" / "dist"
if UI_DIST.exists():
    app.mount("/assets", StaticFiles(directory=UI_DIST / "assets"), name="assets")

    @app.get("/")
    async def serve_index():
        return FileResponse(UI_DIST / "index.html")
