# Stage 11 Summary — UI Simplification, Flow Editor, On-Demand PDF, Security & Verification

This document summarizes every change made across Stage 11 (Parts A–F), the files created or modified, explicit assumptions made, and items intentionally deferred.

---

## Changes by Part

### Part A — Primary View Simplification (`58bfcb5`)
- **Modified:** `ui/src/App.jsx`, `ui/src/App.css`, `ui/src/App.test.jsx`
- **Created:** `ui/src/components/SystemHealthBadge.jsx`, `ui/src/components/ConfidenceBadge.jsx`
- Primary view now shows only: goal input bar, Run button, HITL approval card (**only** when a gate is actively pending), final Result card + confidence badge + `Download PDF` link.
- Agent Graph and Event Log moved behind a collapsed-by-default **`Run details`** disclosure; Key Rotation internals are no longer rendered in the user-facing UI.
- Added DOM test confirming the collapsed view hides Agent Graph, Event Log, HITL gate, and key-rotation rows.

### Part B — Drag-and-Drop Agent Flow Editor & Generic DAG Orchestrator (`29bd5e1`)
- **Created:** `syntra/flow.py`, `tests/test_flow.py`
- **Modified:** `syntra/state.py`, `syntra/orchestrator.py`, `ui/src/components/AgentGraph.jsx`, `ui/src/App.test.jsx`
- Implemented `FlowDefinition` (`version`, `nodes`, `edges`) and strict `validate_flow()` enforcing: single connected DAG, no cycles, no orphan nodes, exactly one entry node, and **every path reaching any `executor` node must pass through a `reviewer`/HITL gate upstream**.
- Refactored `Orchestrator.run()` to walk any validated `FlowDefinition` topologically (default flow = `planner → researcher → reviewer → executor`).
- Added editable ReactFlow canvas (drag nodes, connect edges) with **Radix Dialog** as the sole UI for adding/removing nodes (including removal warnings when breaking HITL invariants).
- Added unit tests for invalid flows (cycle, orphan, missing HITL, bypass edge), a custom 5-node E2E run, and modal-only add/remove verification.

### Part C — On-Demand PDF Report (`36196ae`)
- **Created:** `syntra/pdf_report.py`, `scripts/pre-commit-no-reports.sh`, `tests/test_stage11c_pdf.py`
- **Wired into:** `syntra/api.py` (`GET /api/runs/{run_id}/report.pdf`)
- Generates per-run PDFs strictly **in memory** using Playwright `page.pdf()` + `ui/src/tokens.css` (reusing the existing Playwright dependency; zero new PDF library).
- Enforces `SYNTRA_DATA_DIR` outside the repo root; never writes PDFs into the git tree.
- Installed `.git/hooks/pre-commit` from `scripts/pre-commit-no-reports.sh` to block any newly staged `reports/*.pdf` going forward.

### Part D — Hide Key-Rotation Internals
- **Modified:** `syntra/api.py`
- **Created:** `tests/test_stage11d_health.py`
- Removed `/api/keys/status` from the public API surface and replaced UI key rows with `GET /api/system/health` returning strictly `{ "status": "ok" | "degraded" | "blocked", "message"?: string }`.
- API test asserts no key identifier, count, slot, cooldown, or timestamp field leaks.

### Part E — Security Safeguards
- **Created:** `syntra/security.py`, `tests/test_stage11e_security.py`
- **Modified:** `syntra/api.py`
- Added delimited data blocks (`<user_input>...</user_input>`), heuristic prompt-injection flagging (`untrusted_flagged: true`), strict goal validation bounds, last-resort JSON response secret-scrubbing middleware, and `ExecutionRateLimiter` (per-IP request window, max concurrent runs, and rapid high-risk lockout).
- Added PDF template secret scrubbing inside `syntra/pdf_report.py`.

### Part F — Cross-Agent Claim Verification & Confidence Indicator
- **Created:** `syntra/verification.py`, `tests/test_stage11f_verification.py`
- **Wired into:** `syntra/orchestrator.py`, `syntra/api.py`, `syntra/pdf_report.py`, `ui/src/components/ConfidenceBadge.jsx`
- Added `ClaimVerifier` checking discrete factual claims against Researcher's evidence set, defaulting to annotating unverified claims (`[Unverified]`) with an option to drop them (`annotate_unverified=False`).
- Computes `confidence = verified_claims / total_claims`, logged to Event Log, rendered as color+icon+text badge in the Result card, and included in the Reviewer section of the on-demand PDF report.

---

## Explicit Assumptions
- **`FlowDefinition` model:** `{ nodes: [{ id, agent_type, position: {x,y}, config }], edges: [{ id, source, target }] }`, versioned per session in `StateStore`, recorded on every `RunState`.
- **Agent registry:** Fixed registry (`planner | researcher | reviewer | executor`). Users compose and connect existing agent types rather than authoring custom code in the UI.
- **PDF library reuse:** Reused Playwright `page.pdf()` + `ui/src/tokens.css` instead of adding WeasyPrint/ReportLab/pandoc.
- **In-memory rate limiter:** Implemented `ExecutionRateLimiter` directly with stdlib locking instead of adding `slowapi`, keeping the dependency surface minimal while delivering per-client RPM, concurrency cap, and high-risk lockout.

## Deferred Items
- **Persistent database backing** (`SQLite`/`Postgres`) for `StateStore`, `EventLog`, and per-session `FlowDefinition` versioning across restarts (currently in-memory).
- **Live web-search tool** for Researcher so claims about real-time hours/prices/openings cite live URLs instead of model knowledge.
- **LLM-as-judge secondary claim re-derivation** (current `ClaimVerifier` uses deterministic lexical overlap to stay zero-extra-quota on the free tier).
