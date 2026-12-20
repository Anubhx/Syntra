import React from "react";

export function EventLogPanel({ events }) {
  return (
    <section className="panel" aria-labelledby="event-log-title">
      <div className="panel-header">
        <div>
          <h2 id="event-log-title">Event Log</h2>
          <span className="panel-sub">Append-only trace stream</span>
        </div>
        <span className="panel-sub mono">{events.length} events</span>
      </div>

      {events.length === 0 ? (
        <p className="hitl-empty">
          No events yet. Start a run to inspect handoffs, key rotations, and gate decisions.
        </p>
      ) : (
        <ol className="event-list" aria-live="polite" aria-label="Live event log">
          {events.map((evt, idx) => {
            const isLatest = idx === events.length - 1;
            const timeStr = evt.timestamp
              ? new Date(evt.timestamp).toLocaleTimeString([], {
                  hour12: false,
                  hour: "2-digit",
                  minute: "2-digit",
                  second: "2-digit",
                })
              : "--:--:--";
            return (
              <li
                key={evt.event_id || `${evt.seq}-${idx}`}
                className={`event-row${isLatest ? " is-latest" : ""}`}
              >
                <span className="event-seq mono">#{String(evt.seq ?? idx + 1).padStart(2, "0")}</span>
                <time className="event-time mono">{timeStr}</time>
                <div className="event-body">
                  <span className="event-type mono">
                    {evt.event_type} · {evt.agent || "system"}
                  </span>
                  <span className="event-msg">{evt.message}</span>
                </div>
              </li>
            );
          })}
        </ol>
      )}
    </section>
  );
}
