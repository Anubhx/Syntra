# Syntra

**Synchronized intelligence working together.**

Syntra is a multi-agent orchestration system with four specialized agents collaborating through typed Pydantic message contracts, an append-only event log, configurable human-in-the-loop (HITL) approval gates, and client-side Gemini API key rotation built for free-tier limits.

## Demo

![Syntra walkthrough: centered hero input, HITL approval gate, live event log, agent graph, and execution history](./assets/demo/syntra-demo.gif)

*Captured from a real `3840x2160` Chromium session (25 fps source, authenticated via Clerk with mocked demo transport — zero API quota spent) with a custom teal cursor + click-ripple overlay and eased Loom-style camera zooms into the HITL gate, Result card, and Event Log. Converted via two-pass `ffmpeg` (`palettegen` + `paletteuse`). Shipped at **1600x900, 15 fps, 128-color palette, 7.91 MB** (`22.87s`) to stay within the `<= 8 MB` repo budget (4K -> 54.46 MB, 1440p -> 27.58 MB, 1080p/192 -> 15.75 MB).*

## Architecture

```mermaid
flowchart LR
    U[User / UI] --> O[Orchestrator]
    O --> P[Planner]
    P --> R[Researcher]
    R --> Rv[Reviewer]
    Rv -->|low risk: auto| E[Executor]
    Rv -->|medium / high: gate| H{HITL Gate}
    H -->|approve| E
    H -->|edit| E
    H -->|reject| O
    E --> O
    O --> S[(Shared State<br/>single-writer)]
    O --> L[(Event Log<br/>append-only)]
    P -.-> G[Gemini Client<br/>key rotation + cache + queue]
    R -.-> G
    Rv -.-> G
    E -.-> G
```

## Components

| Component | Module | Responsibility |
| --- | --- | --- |
| Typed Message Contracts | `syntra/contracts.py` | Pydantic v2 `AgentMessage` envelope and per-type payloads (`plan_proposed`, `research_completed`, `review_completed`, `gate_decision`, `execution_completed`, `degraded_fallback`). |
| Event Log | `syntra/event_log.py` | Thread-safe append-only log queryable by `run_id`, SSE-streamable, and replayable. |
| Shared State | `syntra/state.py` | Immutable snapshot reads; mutations restricted to `writer="orchestrator"`. |
| Budget Guards | `syntra/guards.py` | Hard caps for `max_steps`, `max_tool_calls_per_agent`, and `wall_clock_timeout_s`. |
| Gemini Client | `syntra/gemini_client.py` | Round-robin key rotation, exponential backoff on HTTP 429, TTL SHA-256 response cache, client-side RPM window queue, and masked key status (`****<last4>`). |
| Agents & Prompts | `syntra/agents.py`, `prompts/*/v1.md` | Planner, Researcher, Reviewer, Executor with versioned prompts, 1 corrective retry on schema failure, and safe degradation to `flag_for_human_review`. |
| Orchestrator | `syntra/orchestrator.py` | Routes messages `Planner -> Researcher -> Reviewer -> HITL -> Executor` and records every handoff. |
| HITL Gate Engine | `syntra/hitl.py`, `config/hitl_gates.yaml` | Risk-tier policy (`low: auto`, `medium: gate`, `high: gate`); pauses only the affected run for `approve`, `reject`, or `edit`. |
| Cost & Observability | `syntra/cost.py`, `syntra/observability.py` | Per-agent token/call tracking, structured JSON logging, and replay transcript formatter. |
| API & Web UI | `syntra/api.py`, `ui/` | FastAPI backend + React/Vite/TypeScript app: runs, approval gate, evidence, activity log, workflow editor. The UI polls with a Clerk bearer token. |

## Setup & Running Locally

### 1. Configure Gemini keys

Copy `.env.example` to `.env.local` (or `.env`) and add your free-tier keys. Real keys are git-ignored and never printed or logged:

```bash
cp .env.example .env.local
```

```env
GEMINI_KEY_1=your_key_here
GEMINI_KEY_2=your_key_here
GEMINI_KEY_3=your_key_here
GEMINI_KEY_4=your_key_here

GEMINI_MODEL=gemini-3.5-flash-lite
GEMINI_RPM_PER_KEY=15
GEMINI_TPM_PER_KEY=250000
GEMINI_RPD_PER_KEY=500
```

### 2. Python environment & tests

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/pytest -v tests/
```

### 3. Build & run the Web UI

```bash
cd ui
npm install
npm run typecheck
npm test
npm run build
```

Then start the FastAPI server from the repo root:

```bash
.venv/bin/uvicorn syntra.api:app --reload --port 8000
```

Open `http://127.0.0.1:8000`. In development, run `npm run dev` inside `ui/` for Vite hot reload (proxies `/api` to port `8000`).

## HITL Gate Design

Gate behavior is configured in `config/hitl_gates.yaml`, not hardcoded:

```yaml
checkpoint: before_executor
policies:
  low: auto
  medium: gate
  high: gate
require_notes_on_reject: true
```

- When a gate fires, **only that individual run** pauses on an `asyncio.Future`. Other runs and the server stay responsive.
- Operators see the **proposed action**, **agent reasoning**, **risk level**, and **budget state**, and can **Approve**, **Edit & Approve**, or **Reject**.
- Rejected actions never reach the Executor. Every decision — including `auto_pass` — is recorded in the Event Log with full decision-time context.

## Design Decisions

- **Typed contracts over free-form dicts:** LLMs fail unpredictably at boundaries. Validating every inter-agent handoff with Pydantic v2 (including domain invariants like `risk_level="high"` requiring `requires_hitl=True`) converts silent semantic bugs into explicit, retryable schema failures.
- **Per-risk-tier HITL gates:** A global "ask before every step" switch causes operator fatigue; a global "never ask" switch is unsafe. Risk-tiered policy lets low-risk actions auto-pass with audit logging while forcing review on medium/high-risk actions.
- **Isolated key-rotation client:** Putting round-robin selection, exponential backoff, TTL caching, and RPM windowing inside `GeminiClient` keeps agent code clean and ensures every model call gets uniform resilience and safe masking.
- **Single-writer state + append-only event log:** Only the Orchestrator writes to `RunState`, and every transition is appended to `EventLog`. This keeps concurrent runs predictable and enables exact post-hoc replay.

## Open Problems & Trade-offs

- **Agent loop termination:** Syntra guarantees termination via hard step, tool-call, and wall-clock caps in `BudgetGuard` rather than trusting the model to decide when to stop. This prevents runaway loops, but can cut off a legitimately long task. Smarter progress-based stopping is not implemented yet.
- **Evaluating agent trajectories:** The eval harness (`syntra/evals.py`) verifies schema validity and concrete invariants (e.g., high-risk reviews always require HITL). It does *not* score overall plan quality or research completeness — doing that reliably requires human grading or a dedicated judge model outside the free-tier budget.
- **Safe tool use:** Idempotent `request_id`s and HITL gates cover double-execution and unreviewed high-risk actions. However, the Executor currently trusts the Reviewer's `risk_level` label; there is no post-execution side-effect verifier comparing actual tool mutations against the approved action text.
- **In-memory persistence:** `EventLog` and `StateStore` currently live in memory. Restarting the API clears historical runs; moving to SQLite/Postgres is the obvious next step for durable operations.
