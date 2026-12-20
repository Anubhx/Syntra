import React from "react";
import { StatusBadge } from "./Icons.jsx";

const AGENTS = [
  { id: "planner", name: "Planner", role: "Splits goal into risk-tagged steps" },
  { id: "researcher", name: "Researcher", role: "Collects constraints and facts" },
  { id: "reviewer", name: "Reviewer", role: "Scores risk and triggers HITL" },
  { id: "executor", name: "Executor", role: "Runs approved idempotent action" },
];

export function AgentGraph({ activeAgent, runStatus }) {
  return (
    <section className="panel" aria-labelledby="agent-graph-title">
      <div className="panel-header">
        <div>
          <h2 id="agent-graph-title">Agent Graph</h2>
          <span className="panel-sub">Orchestrator-routed pipeline</span>
        </div>
        <StatusBadge
          variant={
            runStatus === "awaiting_hitl"
              ? "high"
              : runStatus === "running"
              ? "pending"
              : "ok"
          }
          label={
            runStatus === "awaiting_hitl"
              ? "Paused at HITL"
              : runStatus === "running"
              ? "Running"
              : runStatus === "rejected"
              ? "Rejected"
              : "Idle"
          }
        />
      </div>

      <div className="agent-graph" role="list" aria-label="Syntra agents">
        {AGENTS.map((agent) => {
          const isActive = activeAgent === agent.id;
          return (
            <article
              key={agent.id}
              role="listitem"
              className={`agent-node${isActive ? " is-active" : ""}`}
              aria-current={isActive ? "step" : undefined}
            >
              <div className="agent-node-top">
                <span className="agent-name">{agent.name}</span>
                {isActive ? (
                  <StatusBadge variant="pending" label="Active" />
                ) : (
                  <span className="panel-sub mono">ready</span>
                )}
              </div>
              <span className="agent-role">{agent.role}</span>
            </article>
          );
        })}
      </div>
    </section>
  );
}
