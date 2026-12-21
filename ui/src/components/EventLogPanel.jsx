import React, { useEffect, useRef, useState } from "react";
import * as Dialog from "@radix-ui/react-dialog";
import * as Tabs from "@radix-ui/react-tabs";
import { motion } from "framer-motion";
import gsap from "gsap";
import { SolarIcon } from "./Icons.jsx";
import { EASE_ARRAY, GSAP_EASE, REVEAL_DELAY, REVEAL_DURATION } from "../motion.js";

function prefersReducedMotion() {
  if (typeof window === "undefined" || !window.matchMedia) return false;
  return window.matchMedia("(prefers-reduced-motion: reduce)").matches;
}

export function EventLogPanel({ events }) {
  const listRef = useRef(null);
  const prevLenRef = useRef(0);
  const [selectedEvent, setSelectedEvent] = useState(null);

  useEffect(() => {
    const list = listRef.current;
    if (!list) return;
    if (events.length > prevLenRef.current) {
      if (!prefersReducedMotion()) {
        const last = list.lastElementChild;
        if (last) {
          gsap.fromTo(
            last,
            { y: 8, opacity: 0 },
            { y: 0, opacity: 1, duration: 0.25, ease: GSAP_EASE, clearProps: "transform" }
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
      transition={{ duration: REVEAL_DURATION, ease: EASE_ARRAY, delay: REVEAL_DELAY }}
    >
      <div className="card-header">
        <div className="card-title-group">
          <div className="card-icon">
            <SolarIcon name="list-check-bold-duotone" size={20} />
          </div>
          <div>
            <h2 id="event-log-title">Event Log</h2>
            <span className="card-sub">Append-only trace stream · click any row to inspect</span>
          </div>
        </div>
        <span className="badge badge-running mono">{events.length} events</span>
      </div>

      <Tabs.Root defaultValue="live" className="radix-tabs-root">
        <Tabs.List className="radix-tabs-list" aria-label="Event log view mode">
          <Tabs.Trigger value="live" className="radix-tab-trigger">
            <SolarIcon name="bolt-linear" size={14} />
            <span>Live</span>
          </Tabs.Trigger>
          <Tabs.Trigger value="replay" className="radix-tab-trigger">
            <SolarIcon name="history-linear" size={14} />
            <span>Replay</span>
          </Tabs.Trigger>
        </Tabs.List>

        <Tabs.Content value="live" className="radix-tab-content">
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
                  <li key={evt.event_id || `${evt.seq}-${idx}`}>
                    <button
                      type="button"
                      className={`event-row event-row-btn${isLatest ? " is-latest" : ""}`}
                      onClick={() => setSelectedEvent(evt)}
                    >
                      <span className="event-seq mono">#{String(evt.seq ?? idx + 1).padStart(2, "0")}</span>
                      <time className="event-time mono">{timeStr}</time>
                      <div className="event-body">
                        <span className="event-type mono">
                          {evt.event_type} · {evt.agent || "system"}
                        </span>
                        <span className="event-msg">{evt.message}</span>
                      </div>
                    </button>
                  </li>
                );
              })}
            </ol>
          )}
        </Tabs.Content>

        <Tabs.Content value="replay" className="radix-tab-content">
          {events.length === 0 ? (
            <div className="empty-state">
              <div className="empty-state-icon">
                <SolarIcon name="history-bold-duotone" size={24} />
              </div>
              <h3>No replay trace recorded</h3>
              <p>Once a run emits events, the ordered plain-text replay transcript appears here.</p>
            </div>
          ) : (
            <pre className="replay-pre mono" aria-label="Replay transcript">
              {events
                .map((evt, idx) => {
                  const seq = String(evt.seq ?? idx + 1).padStart(2, "0");
                  const actor = evt.agent || "system";
                  return `[${seq}] ${evt.event_type.padEnd(24)} (${actor})  ${evt.message}`;
                })
                .join("\n")}
            </pre>
          )}
        </Tabs.Content>
      </Tabs.Root>

      <Dialog.Root
        open={Boolean(selectedEvent)}
        onOpenChange={(open) => {
          if (!open) setSelectedEvent(null);
        }}
      >
        <Dialog.Portal>
          <Dialog.Overlay className="radix-dialog-overlay" />
          <Dialog.Content className="radix-dialog-content">
            <div className="radix-dialog-header">
              <div>
                <Dialog.Title className="radix-dialog-title">
                  {selectedEvent?.event_type || "Event Details"}
                </Dialog.Title>
                <Dialog.Description className="card-sub mono">
                  seq #{selectedEvent?.seq ?? "--"} · {selectedEvent?.agent || "system"}
                </Dialog.Description>
              </div>
              <Dialog.Close asChild>
                <button type="button" className="btn radix-dialog-close" aria-label="Close dialog">
                  <SolarIcon name="close-circle-linear" size={16} />
                  <span>Close</span>
                </button>
              </Dialog.Close>
            </div>

            {selectedEvent && (
              <div className="radix-dialog-body">
                <div className="hitl-action-box">
                  <span className="field-label">Message</span>
                  <div>{selectedEvent.message}</div>
                </div>
                <div>
                  <span className="field-label">Full Payload (JSON)</span>
                  <pre className="replay-pre mono">
                    {JSON.stringify(selectedEvent.data || selectedEvent, null, 2)}
                  </pre>
                </div>
              </div>
            )}
          </Dialog.Content>
        </Dialog.Portal>
      </Dialog.Root>
    </motion.section>
  );
}
