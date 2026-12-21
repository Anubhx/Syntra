import React, { useEffect, useRef } from "react";
import { motion } from "framer-motion";
import gsap from "gsap";
import { SolarIcon } from "./Icons.jsx";

function prefersReducedMotion() {
  if (typeof window === "undefined" || !window.matchMedia) return false;
  return window.matchMedia("(prefers-reduced-motion: reduce)").matches;
}

export function EventLogPanel({ events }) {
  const listRef = useRef(null);
  const prevLenRef = useRef(0);

  useEffect(() => {
    const list = listRef.current;
    if (!list) return;
    if (events.length > prevLenRef.current) {
      if (!prefersReducedMotion()) {
        const last = list.lastElementChild;
        if (last) {
          gsap.fromTo(
            last,
            { x: -12, opacity: 0 },
            { x: 0, opacity: 1, duration: 0.28, ease: "power2.out" }
          );
        }
      }
      list.scrollTop = list.scrollHeight;
    }
    prevLenRef.current = events.length;
  }, [events.length]);

  return (
    <motion.section
      className="card col-span-7"
      aria-labelledby="event-log-title"
      initial={{ opacity: 0, y: 12 }}
      animate={{ opacity: 1, y: 0 }}
      transition={{ duration: 0.32, ease: [0.22, 1, 0.36, 1], delay: 0.14 }}
    >
      <div className="card-header">
        <div className="card-title-group">
          <div className="card-icon">
            <SolarIcon name="list-check-bold-duotone" size={20} />
          </div>
          <div>
            <h2 id="event-log-title">Event Log</h2>
            <span className="card-sub">Append-only trace stream</span>
          </div>
        </div>
        <span className="badge badge-running mono">{events.length} events</span>
      </div>

      {events.length === 0 ? (
        <div className="empty-state">
          <div className="empty-state-icon">
            <SolarIcon name="documents-bold-duotone" size={24} />
          </div>
          <h3>Trace stream is standing by</h3>
          <p>
            Start a High-Risk or Low-Risk run above to inspect live handoffs,
            key rotations, retries, and HITL gate decisions.
          </p>
        </div>
      ) : (
        <ol className="event-list" ref={listRef} aria-live="polite" aria-label="Live event log">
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
    </motion.section>
  );
}
