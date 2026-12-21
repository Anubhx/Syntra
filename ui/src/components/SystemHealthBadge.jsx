import React from "react";
import { SolarIcon } from "./Icons.jsx";

/**
 * Single small header badge reflecting collapsed system health:
 * invisible/neutral when ok, noticeable (icon + short text) only when degraded/blocked.
 */
export function SystemHealthBadge({ health }) {
  const status = health?.status || "ok";
  if (status === "ok") {
    return (
      <span
        className="health-badge-subtle"
        aria-label="System health: ok"
        title="System operational"
      >
        <SolarIcon name="check-circle-linear" size={14} />
        <span>System ready</span>
      </span>
    );
  }
  const isBlocked = status === "blocked";
  return (
    <span
      className={`badge ${isBlocked ? "badge-high" : "badge-warn"}`}
      role="status"
      aria-live="polite"
    >
      <SolarIcon
        name={isBlocked ? "danger-triangle-linear" : "clock-circle-linear"}
        size={14}
      />
      <span>{isBlocked ? "Service unavailable" : "Degraded capacity"}</span>
    </span>
  );
}
