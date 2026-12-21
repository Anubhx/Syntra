"""Tests for Stage 11f / 13d: cross-agent claim verification strictly against raw evidence."""

from __future__ import annotations

from syntra.event_log import EventLog
from syntra.verification import ClaimVerifier


def test_verified_and_flagged_claims_annotation_and_confidence_math():
    log = EventLog()
    verifier = ClaimVerifier(event_log=log, annotate_unverified=True, min_overlap=0.3)
    raw_evidence = [
        {
            "title": "Karavalli Restaurant",
            "url": "https://example.com/karavalli",
            "snippet": "Located at Residency Road offering coastal South Indian fine dining.",
            "source": "tavily",
        }
    ]
    draft = (
        "Karavalli Restaurant is located at Residency Road offering South Indian fine dining. "
        "Mars colony opened an underwater bistro in 2099."
    )
    res = verifier.verify(run_id="r_ver", draft_text=draft, raw_evidence=raw_evidence)
    assert res["total_claims"] == 2
    assert res["verified_claims"] == 1
    assert res["flagged_claims"] == 1
    assert res["confidence"] == 0.5
    assert "[Unverified]" in res["final_text"]
    assert len(log.get_by_run("r_ver")) == 2


def test_removal_mode_drops_unverified_claims():
    verifier = ClaimVerifier(annotate_unverified=False, min_overlap=0.3)
    raw_evidence = [
        {
            "title": "Free tier limits",
            "url": "https://ai.google.dev/pricing",
            "snippet": "Each Gemini key permits 15 requests per minute.",
            "source": "gemini_grounding",
        }
    ]
    draft = (
        "Each Gemini key permits 15 requests per minute. "
        "Purple unicorns power the quantum router."
    )
    res = verifier.verify(run_id="r_rm", draft_text=draft, raw_evidence=raw_evidence)
    assert res["verified_claims"] == 1
    assert res["flagged_claims"] == 1
    assert "Purple unicorns" not in res["final_text"]
    assert "15 requests per minute" in res["final_text"]
