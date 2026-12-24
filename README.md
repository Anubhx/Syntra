# Syntra

**Synchronized intelligence working together.**

Syntra is a multi-agent orchestration system with four specialized agents collaborating through typed Pydantic message contracts, an append-only event log, configurable human-in-the-loop (HITL) approval gates, and client-side Gemini API key rotation built for free-tier limits.

## Launch video

[![Syntra launch video. Opens the portfolio page with the player.](media/brag.jpg)](https://anubhx.runs-on.dev/#/works/syntra)

Watch it on [my portfolio](https://anubhx.runs-on.dev/#/works/syntra) or download [media/brag.mp4](media/brag.mp4). About 20 seconds, with sound.

## Demo

<p align="center">
  <em>Recorded with deterministic sample data on the Living Workflow UI — every tile shows its live progression, amber HITL pause, and resolution motion.</em>
</p>

<table width="100%">
  <tr>
    <td width="52%" align="center" valign="top">
      <img src="assets/demo/bento/living-workflow.gif" alt="Living workflow hero graph pausing at human approval" width="100%" />
      <br />
      <sub><strong>01 · Living Workflow</strong> — Curved strands flow across agents &amp; pause at approval</sub>
    </td>
    <td width="48%" align="center" valign="top">
      <img src="assets/demo/bento/gate-rail.gif" alt="Live GateRail progress and append-only event log" width="100%" />
      <br />
      <sub><strong>02 · Gate Rail &amp; Event Log</strong> — Station status &amp; append-only run log</sub>
    </td>
  </tr>
</table>

<table width="100%">
  <tr>
    <td width="50%" align="center" valign="top">
      <img src="assets/demo/bento/hitl-fork.gif" alt="Human-in-the-loop approval fork transition" width="100%" />
      <br />
      <sub><strong>03 · HITL Decision Fork</strong> — Approve, edit, or reject before Executor runs</sub>
    </td>
    <td width="50%" align="center" valign="top">
      <img src="assets/demo/bento/agent-river.gif" alt="Four agents passing typed Pydantic v2 contracts" width="100%" />
      <br />
      <sub><strong>04 · Agent River</strong> — Typed Pydantic v2 handoffs across all 4 roles</sub>
    </td>
  </tr>
</table>

<table width="100%">
  <tr>
    <td width="56%" align="center" valign="top">
      <img src="assets/demo/bento/trace-lanes.gif" alt="Execution trace timeline and latency lanes" width="100%" />
      <br />
      <sub><strong>05 · Trace Lanes</strong> — Per-agent &amp; human-wait duration timeline</sub>
    </td>
    <td width="44%" align="center" valign="top">
      <img src="assets/demo/bento/run-receipt.gif" alt="Signed audit receipt with human approval timestamp" width="100%" />
      <br />
      <sub><strong>06 · Audit Receipt</strong> — Immutable decision &amp; claim-verification record</sub>
    </td>
  </tr>
</table>

<details>
  <summary>Full walkthrough GIF &amp; approval screenshot</summary>
  <br />
  <ul>
    <li><strong>Landing sample walkthrough:</strong> <a href="assets/demo/syntra-demo.gif">assets/demo/syntra-demo.gif</a> (recorded via <code>scripts/record_demo.py</code>)</li>
    <li><strong>In-app approval gate screen:</strong> <a href="assets/demo/approval.png">assets/demo/approval.png</a></li>
  </ul>
</details>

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

## What is real, and what isn't

| | On a deployment | On your machine |
| --- | --- | --- |
| No Gemini keys | Runs are refused with a clear message | Runs use fixed sample answers, labelled **Demo** everywhere, including reports |
| No database, or it can't be reached | Every request that needs it is refused | Runs are kept in memory, labelled **Temporary** |
| No Clerk key | Sign-in is refused | A shared test instance is used |

- Each run records which AI answered it. A run started with Gemini is never finished by the simulation.
- **Links are opened before you see them.** For lists with links (jobs, companies, places), plain code in `syntra/link_check.py` opens every page. Closed, expired, wrong-place and too-senior openings are left out, with the reason shown. The model can't add a link that wasn't checked. Sites that block automatic checks are marked "Not confirmed".
- **The Executor has no tools.** It writes a result; it can't deploy, send or change anything outside Syntra, and the app says so on every answer.

## Identity and permissions

- **Approver:** taken from the verified Clerk session. The request can't name anyone. Only the person who started a run can decide on it.
- **Approval record:** written in the same transaction that takes the decision. A database trigger refuses updates, deletes and truncation. Someone who administers the database can still disable that trigger.
- **Workflows:** everyone owns one. The owner can let others view or edit it, by Syntra ID (their Clerk user ID).

| Role | See and run it | Change it | Manage access | Approve someone else's run |
| --- | --- | --- | --- | --- |
| Owner | Yes | Yes | Yes | No |
| Editor | Yes | Yes | No | No |
| Viewer | Yes | No | No | No |

A save must name the version it edited, and is refused if someone else saved first.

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
.venv/bin/pip install -r requirements-dev.txt
.venv/bin/playwright install chromium
(cd ui && npm install)
.venv/bin/pytest tests/
```

The tests read `.env.local`, so run them in a checkout without one to stay off your real keys and database. To include the Postgres tests, point them at a throwaway database:

```bash
SYNTRA_TEST_PG="postgresql://localhost/syntra_test" .venv/bin/pytest tests/test_postgres.py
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

## Deploying

Set these for **Production**. Without the first four, Syntra refuses to work rather than pretend.

| Variable | Needed | Notes |
| --- | --- | --- |
| `GEMINI_KEY_1` to `_N` | Yes | |
| `DATABASE_URL` | Yes | Pooled. Tables are created and updated at startup |
| `DATABASE_URL_UNPOOLED` | Recommended | Used for schema changes |
| `NEXT_PUBLIC_CLERK_PUBLISHABLE_KEY` | Yes | Use a `pk_live_` key: test instances are for development |
| `CLERK_AUTHORIZED_PARTIES` | Recommended | Your site's origin, for example `https://syntra.example.com`. Sessions made for other sites are refused |
| `SYNTRA_ALLOWED_ORIGINS` | No | Other sites whose pages may call the API. None by default |
| `SYNTRA_RUNS_PER_DAY` | No | New runs per account in 24 hours. 50 by default. Each account can also start 8 a minute and have 3 working at once, counted across all servers |
| `SYNTRA_ENV=production` | Outside Vercel | Turns on the strict behaviour above. Vercel is detected |

`regions` in `vercel.json` is `sin1` because the database is in Singapore (`ap-southeast-1`). Keep the two together: every run makes dozens of database calls.

Vercel previews are strict too: give Preview its own variables and its own database branch, or runs there are refused.

## Approval gates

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
- Operators see the **proposed action**, **agent reasoning**, **risk level**, and **budget state**, and can **Approve**, **Edit**, **Send back** or **Reject**.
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
- **Time limit on Vercel:** Vercel ends a request at 60 seconds (`maxDuration` in `vercel.json`), so agents stop themselves at 45 and the run says so. A run whose server died anyway is closed after five silent minutes. If your plan allows longer requests, raise `maxDuration` and `run_seconds()` in `syntra/config.py` together.
- **Runs work inside a web request.** That keeps the system small, but Vercel's request limit caps how long agents can work. Longer jobs need a queue with separate workers.
- **There is no way to delete a run yet.** Runs and approval records are kept until someone removes them from the database.
- **Approving your own run:** the person who starts a run is the one who approves it. Requiring a second person would need a team model.
