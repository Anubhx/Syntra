"""Cross-agent factual claim verification and confidence scoring (Stage 11f)."""

from __future__ import annotations

import re
from typing import Any

from syntra.event_log import EventLog

STOPWORDS = {
    "the", "and", "for", "with", "from", "that", "this", "are", "was", "were",
    "have", "has", "had", "into", "about", "their", "your", "will", "been",
    "also", "more", "than", "over", "very", "such", "some", "most", "into",
}


def _tokens(text: str) -> set[str]:
    words = re.findall(r"[a-zA-Z0-9]{3,}", text.lower())
    return {w for w in words if w not in STOPWORDS}


def split_claims(text: str) -> list[str]:
    """Split a draft answer into discrete factual claim sentences."""
    raw = re.split(r"(?<=[.!?])\s+|\n+", text.strip())
    return [c.strip() for c in raw if len(c.strip()) >= 8]


class ClaimVerifier:
    """Verifies draft claims against Researcher evidence set and logs every verdict."""

    def __init__(
        self,
        *,
        event_log: EventLog | None = None,
        annotate_unverified: bool = True,
        min_overlap: float = 0.25,
    ) -> None:
        self.event_log = event_log
        self.annotate_unverified = annotate_unverified
        self.min_overlap = min_overlap

    def verify(
        self,
        *,
        run_id: str,
        draft_text: str,
        findings: list[dict[str, Any]],
    ) -> dict[str, Any]:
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
                "label": str(f.get("topic") or f.get("source") or "finding"),
                "tokens": _tokens(f"{f.get('topic', '')} {f.get('summary', '')}"),
            }
            for f in findings
        ]

        checks: list[dict[str, Any]] = []
        verified_count = 0
        flagged_count = 0
        output_parts: list[str] = []

        for claim in claims:
            c_tokens = _tokens(claim)
            best_label = None
            best_score = 0.0
            for item in evidence_items:
                if not c_tokens or not item["tokens"]:
                    continue
                overlap = len(c_tokens & item["tokens"]) / len(c_tokens)
                if overlap > best_score:
                    best_score = overlap
                    best_label = item["label"]

            is_verified = best_score >= self.min_overlap and best_label is not None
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
                "evidence": best_label if is_verified else None,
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
