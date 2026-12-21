import React from "react";

/**
 * Single small header badge reflecting collapsed system health:
 * crisp neutral-green pill when ok (matches Modern Redesign), amber/red when degraded/blocked.
 */
export function SystemHealthBadge({ health }) {
  const status = health?.status || "ok";
  if (status === "ok") {
    return (
      <span
        className="pill pill-ok health-pill"
        aria-label="System health: ok"
        title="System operational"
      >
        <svg width="8" height="8" viewBox="0 0 8 8" aria-hidden="true">
          <circle cx="4" cy="4" r="4" fill="currentColor" />
        </svg>
        <span>System ready</span>
      </span>
    );
  }
  const isBlocked = status === "blocked";
  return (
    <span
      className={`pill ${isBlocked ? "pill-high" : "pill-warn"} health-pill`}
      role="status"
      aria-live="polite"
    >
      <svg width="8" height="8" viewBox="0 0 8 8" aria-hidden="true">
        <circle cx="4" cy="4" r="4" fill="currentColor" />
      </svg>
      <span>
        <strong>{isBlocked ? "Action needed:" : "Notice:"}</strong>{" "}
        <span>{isBlocked ? "Service unavailable" : "Degraded capacity"}</span>
      </span>
    </span>
  );
}
