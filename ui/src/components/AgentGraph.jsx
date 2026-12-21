import React, { useEffect, useRef } from "react";
import { motion } from "framer-motion";
import gsap from "gsap";
import { SolarIcon, StatusBadge } from "./Icons.jsx";

const AGENTS = [
  {
    id: "planner",
    name: "Planner",
    role: "Splits goal into risk-tagged steps",
    icon: "routing-2-bold-duotone",
  },
  {
    id: "researcher",
    name: "Researcher",
    role: "Collects constraints and facts",
    icon: "magnifer-bold-duotone",
  },
  {
    id: "reviewer",
    name: "Reviewer",
    role: "Scores risk and triggers HITL",
    icon: "shield-check-bold-duotone",
  },
  {
    id: "executor",
    name: "Executor",
    role: "Runs approved idempotent action",
    icon: "play-circle-bold-duotone",
  },
];

const STAGE_PROGRESS = {
  planner: 0,
  researcher: 33,
  reviewer: 66,
  executor: 100,
};

function prefersReducedMotion() {
  if (typeof window === "undefined" || !window.matchMedia) return false;
  return window.matchMedia("(prefers-reduced-motion: reduce)").matches;
}

export function AgentGraph({ activeAgent, runStatus }) {
  const packetRef = useRef(null);
  const trackRef = useRef(null);
  const prevAgentRef = useRef(null);

  const activeIdx = activeAgent ? AGENTS.findIndex((a) => a.id === activeAgent) : -1;
  const railPercent =
    runStatus === "completed"
      ? 100
      : activeIdx >= 0
      ? STAGE_PROGRESS[activeAgent] ?? 0
      : 0;

  useEffect(() => {
    const packet = packetRef.current;
    const track = trackRef.current;
    if (!packet || !track || prefersReducedMotion()) return;

    if (!activeAgent || runStatus === "idle") {
      gsap.to(packet, { opacity: 0, duration: 0.2, ease: "power2.out" });
      prevAgentRef.current = null;
      return;
    }

    const railWidth = Math.max(0, track.clientWidth - 12);
    const targetPct = (STAGE_PROGRESS[activeAgent] ?? 0) / 100;
    const targetX = railWidth * targetPct;

    if (prevAgentRef.current === null) {
      gsap.set(packet, { x: 0, opacity: 1 });
    }
    gsap.to(packet, {
      x: targetX,
      opacity: 1,
      duration: 0.45,
      ease: "power3.out",
    });
    prevAgentRef.current = activeAgent;
  }, [activeAgent, runStatus]);

  const statusMeta =
    runStatus === "awaiting_hitl"
      ? { variant: "warn", label: "Paused at HITL" }
      : runStatus === "running"
      ? { variant: "running", label: "Running" }
      : runStatus === "rejected"
      ? { variant: "high", label: "Rejected" }
      : runStatus === "completed"
      ? { variant: "ok", label: "Completed" }
      : { variant: "ok", label: "Ready" };

  return (
    <motion.section
      className="card card-primary col-span-8"
      aria-labelledby="agent-graph-title"
      initial={{ opacity: 0, y: 12 }}
      animate={{ opacity: 1, y: 0 }}
      transition={{ duration: 0.32, ease: [0.22, 1, 0.36, 1], delay: 0.05 }}
    >
      <div className="card-header">
        <div className="card-title-group">
          <div className="card-icon">
            <SolarIcon name="diagram-up-bold-duotone" size={20} />
          </div>
          <div>
            <h2 id="agent-graph-title">Agent Graph</h2>
            <span className="card-sub">Orchestrator-routed typed contract pipeline</span>
          </div>
        </div>
        <StatusBadge variant={statusMeta.variant} label={statusMeta.label} />
      </div>

      <div className="pipeline-stage">
        <div className="pipeline-progress-bar" ref={trackRef} aria-hidden="true">
          <div className="pipeline-rail">
            <div className="pipeline-rail-fill" style={{ width: `${railPercent}%` }} />
          </div>
          <div className="pipeline-packet" ref={packetRef} />
        </div>

        <div className="pipeline-track" role="list" aria-label="Syntra agents">

          {AGENTS.map((agent, idx) => {
            const isActive = activeAgent === agent.id;
            const isDone =
              runStatus === "completed" || (activeIdx >= 0 && idx < activeIdx);

            const nodeBadge = isActive
              ? runStatus === "awaiting_hitl"
                ? { variant: "warn", label: "Waiting" }
                : { variant: "running", label: "Running" }
              : isDone
              ? { variant: "ok", label: "Done" }
              : { variant: "ok", label: "Ready" };

            return (
              <motion.article
                key={agent.id}
                role="listitem"
                className={`agent-node${isActive ? " is-active" : ""}${isDone && !isActive ? " is-done" : ""}`}
                aria-current={isActive ? "step" : undefined}
                initial={{ opacity: 0, y: 8 }}
                animate={{ opacity: 1, y: 0 }}
                transition={{ duration: 0.28, ease: [0.22, 1, 0.36, 1], delay: 0.08 + idx * 0.04 }}
              >
                <div className="agent-node-head">
                  <div className="agent-icon-box">
                    <SolarIcon name={agent.icon} size={20} />
                  </div>
                  <StatusBadge variant={nodeBadge.variant} label={nodeBadge.label} />
                </div>

                <div>
                  <h3 className="agent-name">{agent.name}</h3>
                  <p className="agent-role">{agent.role}</p>
                </div>

                {idx < AGENTS.length - 1 && (
                  <span className="agent-connector-arrow" aria-hidden="true">
                    <SolarIcon name="alt-arrow-right-linear" size={18} />
                  </span>
                )}
              </motion.article>
            );
          })}
        </div>

        <div className="pipeline-summary" aria-label="Pipeline contract summary">
          <div className="pipeline-summary-row">
            <span className="mono">ACTIVE STAGE</span>
            <span className="mono">{activeAgent ? activeAgent.toUpperCase() : runStatus.toUpperCase()}</span>
          </div>
          <div className="pipeline-summary-step">
            <SolarIcon name="check-read-linear" size={16} />
            <span>
              {runStatus === "awaiting_hitl"
                ? "Execution paused at Reviewer gate pending human approval, edit, or rejection."
                : runStatus === "completed"
                ? "All four typed contract stages completed cleanly and appended to the event log."
                : runStatus === "rejected"
                ? "Action rejected at HITL gate; Executor was never invoked."
                : runStatus === "running"
                ? "Orchestrator routing validated messages between agents with single-writer state."
                : "All four agents are ready. Select Run High-Risk or Run Low-Risk to trace a live run."}
            </span>
          </div>
        </div>

        <div className="pipeline-footer">
          <div className="pipeline-legend" aria-label="Pipeline status legend">
            <span className="legend-item">
              <span className="legend-dot" style={{ background: "var(--status-ok-dot)" }} />
              Ready / Done
            </span>
            <span className="legend-item">
              <span className="legend-dot" style={{ background: "var(--status-run-dot)" }} />
              Running
            </span>
            <span className="legend-item">
              <span className="legend-dot" style={{ background: "var(--status-warn-dot)" }} />
              Waiting at HITL
            </span>
          </div>
          <span className="mono">4 typed stages · single-writer state</span>
        </div>
      </div>
    </motion.section>
  );
}
