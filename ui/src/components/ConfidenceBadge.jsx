import React from "react";
import { SolarIcon } from "./Icons.jsx";

/**
 * Cross-agent claim verification confidence badge (always color + icon + text).
 */
export function ConfidenceBadge({ verification }) {
  if (!verification || typeof verification.total_claims !== "number" || verification.total_claims === 0) {
    return null;
  }
  const { verified_claims = 0, total_claims = 0, flagged_claims = 0, confidence = 0 } = verification;
  const pct = Math.round(confidence * 100);

  if (flagged_claims === 0) {
    return (
      <span className="badge badge-ok" data-testid="confidence-badge">
        <SolarIcon name="check-circle-linear" size={14} />
        <span>Verified ({pct}%)</span>
      </span>
    );
  }
  if (verified_claims > 0) {
    return (
      <span className="badge badge-warn" data-testid="confidence-badge">
        <SolarIcon name="danger-triangle-linear" size={14} />
        <span>
          Partially verified — {flagged_claims} {flagged_claims === 1 ? "claim" : "claims"} unconfirmed ({pct}%)
        </span>
      </span>
    );
  }
  return (
    <span className="badge badge-high" data-testid="confidence-badge">
      <SolarIcon name="danger-triangle-linear" size={14} />
      <span>Unverified — {flagged_claims} unconfirmed ({pct}%)</span>
    </span>
  );
}
