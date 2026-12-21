"""Tests for Stage 13: SearchTool fallback, deliverable-shape enforcement, and raw-evidence verification."""

from __future__ import annotations

import pytest

from syntra.contracts import validate_deliverable_shape
from syntra.event_log import EventLog
from syntra.pdf_report import build_results_report_html
from syntra.search_tool import SearchTool
from syntra.security import scrub_secrets_from_text
from syntra.verification import ClaimVerifier


async def test_grounding_fails_falls_back_to_tavily_and_logs_event():
    log = EventLog()

    async def fail_grounding(q: str):
        raise RuntimeError("HTTP 429 RESOURCE_EXHAUSTED")

    async def ok_tavily(q: str):
        return [
            {
                "title": "Junior UI/UX Designer — Acme",
                "url": "https://acme.example/jobs/ux",
                "snippet": "Bengaluru hybrid role for junior product designers.",
                "source": "tavily",
            }
        ]

    tool = SearchTool(event_log=log, grounding_fn=fail_grounding, tavily_fn=ok_tavily)
    resp = await tool.search("junior UI/UX designer Bengaluru", run_id="r_fb")
    assert resp.grounded is True
    assert resp.source_used == "tavily"
    assert resp.results[0].source == "tavily"
    events = [e.event_type for e in log.get_by_run("r_fb")]
    assert "search_query" in events
    assert "search_fallback_triggered" in events
    assert "search_raw_results" in events


async def test_grounding_succeeds_tavily_never_called():
    tavily_called = [False]

    async def ok_grounding(q: str):
        return [{"title": "Google Grounded Job", "url": "https://example.com/job", "snippet": "Apply online"}]

    async def spy_tavily(q: str):
        tavily_called[0] = True
        return []

    tool = SearchTool(grounding_fn=ok_grounding, tavily_fn=spy_tavily)
    resp = await tool.search("junior designer", run_id="r_pri")
    assert resp.grounded is True
    assert resp.source_used == "gemini_grounding"
    assert tavily_called[0] is False


async def test_both_search_backends_fail_degrades_ungrounded():
    async def fail_g(q: str):
        raise RuntimeError("429")

    async def fail_t(q: str):
        raise RuntimeError("TAVILY_API_KEY not configured")

    tool = SearchTool(grounding_fn=fail_g, tavily_fn=fail_t)
    resp = await tool.search("anything", run_id="r_none")
    assert resp.grounded is False
    assert resp.results == []
    assert resp.source_used is None


def test_deliverable_shape_rejects_empty_or_incomplete_list():
    plan = {"deliverable_type": "list", "required_item_fields": ["company_name", "apply_link"]}

    with pytest.raises(ValueError, match="non-empty items"):
        validate_deliverable_shape(plan, {"items": []})

    with pytest.raises(ValueError, match="missing required field 'apply_link'"):
        validate_deliverable_shape(plan, {"items": [{"company_name": "Acme"}]})


def test_deliverable_shape_accepts_3_valid_items_and_renders_links_in_results_pdf():
    plan = {"deliverable_type": "list", "required_item_fields": ["company_name", "apply_link"]}
    items = [
        {"company_name": "Alpha Studio", "apply_link": "https://alpha.example/apply"},
        {"company_name": "Beta Design", "apply_link": "https://beta.example/apply"},
        {"company_name": "Gamma Labs", "apply_link": "https://gamma.example/apply"},
    ]
    validate_deliverable_shape(plan, {"items": items})

    html = build_results_report_html(
        {
            "run_id": "run_list_ok",
            "goal": "Junior UI/UX designer roles in Bengaluru",
            "execution": {"result_summary": "Found 3 matching roles.", "items": items},
            "research": {"findings": []},
        }
    )
    for it in items:
        assert it["company_name"] in html
        assert it["apply_link"] in html


def test_verifier_flags_claim_matching_paraphrase_but_absent_from_raw_evidence():
    verifier = ClaimVerifier(annotate_unverified=True, min_overlap=0.3)
    # Researcher's own paraphrase contains the fake claim...
    researcher_paraphrase = [
        {"topic": "FakeCo", "summary": "FakeCo is hiring 50 junior UX designers in Bengaluru."}
    ]
    # ...but raw search evidence does NOT!
    raw_evidence = [
        {"title": "RealCo", "url": "https://realco.example", "snippet": "Backend engineer in Pune.", "source": "tavily"}
    ]
    res = verifier.verify(
        run_id="r_vac",
        draft_text="FakeCo is hiring 50 junior UX designers in Bengaluru.",
        raw_evidence=raw_evidence,
        findings=researcher_paraphrase,
    )
    assert res["verified_claims"] == 0
    assert res["flagged_claims"] == 1
    assert "[Unverified]" in res["final_text"]


def test_tavily_secret_scrubber_redacts_key():
    assert "[REDACTED]" in scrub_secrets_from_text("leak tvly-fake1234567890abcdef")
