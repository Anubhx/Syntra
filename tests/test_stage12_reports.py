"""Tests for Stage 12 Parts A-C: plain-language Results report vs Technical Trace report."""

from __future__ import annotations

import re

from fastapi.testclient import TestClient

from syntra.api import app, runtime
from syntra.auth import require_clerk_user
from syntra.flow import default_flow_definition
from syntra.pdf_report import build_results_report_html, build_run_report_html


def _sample_completed_run() -> dict:
    return {
        "run_id": "run_s12_001",
        "goal": "find top Indian date night spots in Bengaluru",
        "status": "completed",
        "created_at": "2026-12-21T10:00:00Z",
        "updated_at": "2026-12-21T10:00:15Z",
        "flow_definition": default_flow_definition().model_dump(mode="json"),
        "research": {
            "findings": [
                {
                    "topic": "Karavalli",
                    "summary": "Coastal South Indian courtyard dining on Residency Road.",
                    "source": "curated_culinary_databases",
                    "confidence": 0.95,
                }
            ]
        },
        "review": {
            "approved": True,
            "requires_hitl": False,
            "risk_level": "low",
            "proposed_action": "Compile top dining spots in Bengaluru.",
        },
        "verification": {
            "total_claims": 1,
            "verified_claims": 1,
            "flagged_claims": 0,
            "confidence": 1.0,
            "checks": [
                {
                    "claim": "Karavalli offers coastal dining on Residency Road.",
                    "verdict": "verified",
                    "evidence": "Karavalli",
                }
            ],
        },
        "execution": {
            "request_id": "req_s12_01",
            "result_summary": "Karavalli on Residency Road is a top coastal South Indian date-night pick.",
        },
        "messages": [
            {
                "from_agent": "planner",
                "type": "plan_proposed",
                "risk_level": "low",
                "reasoning": "Read-only query.",
                "payload": {"steps": [{"step_id": "step_99", "tool_hint": "search_web"}]},
            },
            {
                "from_agent": "reviewer",
                "type": "review_completed",
                "risk_level": "low",
                "reasoning": "Verified claims.",
                "payload": {"approved": True},
            },
        ],
    }


def test_results_html_excludes_all_internal_identifiers():
    run_state = _sample_completed_run()
    html = build_results_report_html(run_state)
    # Strip <style> block so CSS rules/braces don't trigger body checks
    body = re.sub(r"<style>.*?</style>", "", html, flags=re.DOTALL)
    lowered = body.lower()

    for forbidden in ("planner", "researcher", "reviewer", "executor", "risk_level", "step_99", "search_web", "tool_hint"):
        assert forbidden not in lowered, f"Leaked internal token in results report: {forbidden}"
    assert "{" not in body, "Raw JSON brace leaked into results report body"
    assert "Karavalli" in body
    assert "curated dining guides and reviews" in body
    assert "All claims in this answer were checked against the sources gathered." in body


def test_technical_html_retains_full_agent_breakdown_and_new_header():
    run_state = _sample_completed_run()
    html = build_run_report_html(run_state)
    assert "Technical Trace — run_s12_001" in html
    assert "Planner — plan_proposed" in html
    assert "Reviewer — review_completed" in html
    assert "risk: low" in html
    assert "Claim Verification" in html


def test_report_endpoint_defaults_to_results_pdf():
    run_state = _sample_completed_run()
    runtime.state_store.create_run(
        run_state["goal"],
        run_id="run_s12_api",
        user_id="user_test_reports",
        flow_definition=run_state["flow_definition"],
        writer="orchestrator",
    )
    runtime.state_store.update(
        "run_s12_api",
        writer="orchestrator",
        status="completed",
        research=run_state["research"],
        execution=run_state["execution"],
        verification=run_state["verification"],
    )
    app.dependency_overrides[require_clerk_user] = lambda: {"sub": "user_test_reports"}
    try:
        client = TestClient(app)
        res_default = client.get("/api/runs/run_s12_api/report.pdf")
        assert res_default.status_code == 200
        assert res_default.content.startswith(b"%PDF-")
        assert "results.pdf" in res_default.headers.get("content-disposition", "")

        res_tech = client.get("/api/runs/run_s12_api/report.pdf?type=technical")
        assert res_tech.status_code == 200
        assert res_tech.content.startswith(b"%PDF-")
        assert "technical-trace.pdf" in res_tech.headers.get("content-disposition", "")
    finally:
        app.dependency_overrides.clear()
