"""Cross-agent factual claim verification strictly against RAW search evidence (Stage 13d)."""

from __future__ import annotations

import re
from typing import Any

from syntra.event_log import EventLog

STOPWORDS = {
    "the", "and", "for", "with", "from", "that", "this", "are", "was", "were",
    "have", "has", "had", "into", "about", "their", "your", "will", "been",
    "also", "more", "than", "over", "very", "such", "some", "most", "offers",
    "located", "road", "company", "listing", "link",
}


def _tokens(text: str) -> set[str]:
    words = re.findall(r"[a-zA-Z0-9]{3,}", text.lower())
    return {w for w in words if w not in STOPWORDS}


def split_claims(text: str) -> list[str]:
    """Split a draft answer into discrete factual claim sentences."""
    raw = re.split(r"(?<=[.!?])\s+|\n+", text.strip())
    return [c.strip() for c in raw if len(c.strip()) >= 8]


class ClaimVerifier:
    """Verifies draft claims strictly against RAW SearchResult evidence records.

    Never compares a claim against the Researcher's own paraphrase/summary (prevents
    circular/vacuous self-verification).
    """

    def __init__(
        self,
        *,
        event_log: EventLog | None = None,
        annotate_unverified: bool = True,
        min_overlap: float = 0.3,
    ) -> None:
        self.event_log = event_log
        self.annotate_unverified = annotate_unverified
        self.min_overlap = min_overlap

    def verify(
        self,
        *,
        run_id: str,
        draft_text: str,
        raw_evidence: list[dict[str, Any]] | None = None,
        findings: list[dict[str, Any]] | None = None,  # accepted for legacy signature; IGNORED intentionally
    ) -> dict[str, Any]:
        del findings  # Never verify against Researcher's own summary/paraphrase
        claims = split_claims(draft_text)
        if not claims:
            return {
                "total_claims": 0,
                "verified_claims": 0,
                "flagged_claims": 0,
                "confidence": 1.0,
                "checks": [],
                "final_text": draft_text,
            }

        evidence_items = [
            {
                "label": str(r.get("title") or r.get("url") or "raw_source"),
                "url": str(r.get("url") or ""),
                "source": str(r.get("source") or "unknown"),
                "tokens": _tokens(f"{r.get('title', '')} {r.get('snippet', '')} {r.get('url', '')}"),
            }
            for r in (raw_evidence or [])
        ]

        checks: list[dict[str, Any]] = []
        verified_count = 0
        flagged_count = 0
        output_parts: list[str] = []

        for claim in claims:
            c_tokens = _tokens(claim)
            best_item = None
            best_score = 0.0
            for item in evidence_items:
                if not c_tokens or not item["tokens"]:
                    continue
                overlap = len(c_tokens & item["tokens"]) / len(c_tokens)
                if overlap > best_score:
                    best_score = overlap
                    best_item = item

            is_verified = best_score >= self.min_overlap and best_item is not None
            verdict = "verified" if is_verified else "unverified"
            if is_verified:
                verified_count += 1
                output_parts.append(claim)
            else:
                flagged_count += 1
                if self.annotate_unverified:
                    output_parts.append(f"{claim} [Unverified]")

            entry = {
                "claim": claim,
                "verdict": verdict,
                "evidence": best_item["label"] if (is_verified and best_item) else None,
                "evidence_url": best_item["url"] if (is_verified and best_item) else None,
                "evidence_source": best_item["source"] if (is_verified and best_item) else None,
                "overlap": round(best_score, 3),
            }
            checks.append(entry)

            if self.event_log is not None:
                self.event_log.append(
                    run_id=run_id,
                    event_type="state_transition",
                    agent="reviewer",
                    message=f"Claim {verdict}: {claim[:80]}",
                    data={"claim_check": entry},
                )

        total = len(claims)
        confidence = round(verified_count / total, 4) if total else 1.0
        return {
            "total_claims": total,
            "verified_claims": verified_count,
            "flagged_claims": flagged_count,
            "confidence": confidence,
            "checks": checks,
            "final_text": " ".join(output_parts).strip(),
        }
