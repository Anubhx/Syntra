import React, { useMemo } from "react";
import { motion } from "framer-motion";
import ReactFlow, {
  Background,
  Controls,
  Handle,
  MarkerType,
  Position,
} from "reactflow";
import "reactflow/dist/base.css";
import { SolarIcon, StatusBadge } from "./Icons.jsx";

const AGENTS = [
  {
    id: "planner",
    name: "Planner",
    role: "Splits goal into risk-tagged steps",
    icon: "routing-2-bold-duotone",
    position: { x: 0, y: 24 },
  },
  {
    id: "researcher",
    name: "Researcher",
    role: "Collects constraints and facts",
    icon: "magnifer-bold-duotone",
    position: { x: 264, y: 24 },
  },
  {
    id: "reviewer",
    name: "Reviewer",
    role: "Scores risk and triggers HITL",
    icon: "shield-check-bold-duotone",
    position: { x: 528, y: 24 },
  },
  {
    id: "executor",
    name: "Executor",
    role: "Runs approved idempotent action",
    icon: "play-circle-bold-duotone",
    position: { x: 792, y: 24 },
  },
];

function SyntraAgentNode({ data }) {
  const { name, role, icon, isActive, isDone, nodeBadge } = data;
  return (
    <article
      className={`agent-node rf-agent-node${isActive ? " is-active" : ""}${isDone && !isActive ? " is-done" : ""}`}
      aria-current={isActive ? "step" : undefined}
    >
      <Handle type="target" position={Position.Left} className="rf-handle" />
      <div className="agent-node-head">
        <div className="agent-icon-box">
          <SolarIcon name={icon} size={20} />
        </div>
        <StatusBadge variant={nodeBadge.variant} label={nodeBadge.label} />
      </div>
      <div>
        <h3 className="agent-name">{name}</h3>
        <p className="agent-role">{role}</p>
      </div>
      <Handle type="source" position={Position.Right} className="rf-handle" />
    </article>
  );
}

const NODE_TYPES = { syntraAgent: SyntraAgentNode };

export function AgentGraph({ activeAgent, runStatus }) {
  const activeIdx = activeAgent ? AGENTS.findIndex((a) => a.id === activeAgent) : -1;

  const nodes = useMemo(
    () =>
      AGENTS.map((agent, idx) => {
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

        return {
          id: agent.id,
          type: "syntraAgent",
          position: agent.position,
          draggable: false,
          selectable: false,
          data: { ...agent, isActive, isDone, nodeBadge },
        };
      }),
    [activeAgent, activeIdx, runStatus]
  );

  const edges = useMemo(
    () =>
      AGENTS.slice(0, -1).map((agent, idx) => {
        const next = AGENTS[idx + 1];
        const traversed = runStatus === "completed" || (activeIdx >= 0 && idx < activeIdx);
        const inFlight = activeIdx === idx + 1 && runStatus === "running";
        const color = traversed || inFlight ? "var(--accent)" : "var(--border-strong)";

        return {
          id: `${agent.id}-${next.id}`,
          source: agent.id,
          target: next.id,
          type: "smoothstep",
          animated: inFlight || (runStatus === "running" && idx === 0 && activeIdx === 0),
          markerEnd: {
            type: MarkerType.ArrowClosed,
            color,
            width: 16,
            height: 16,
          },
          style: {
            stroke: color,
            strokeWidth: traversed || inFlight ? 2.2 : 1.5,
          },
        };
      }),
    [activeIdx, runStatus]
  );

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
            <span className="card-sub">ReactFlow pipeline · pan/zoom enabled</span>
          </div>
        </div>
        <StatusBadge variant={statusMeta.variant} label={statusMeta.label} />
      </div>

      <div className="pipeline-stage">
        <div className="rf-canvas" role="region" aria-label="Interactive agent pipeline graph">
          <ReactFlow
            nodes={nodes}
            edges={edges}
            nodeTypes={NODE_TYPES}
            fitView
            fitViewOptions={{ padding: 0.14 }}
            minZoom={0.45}
            maxZoom={1.75}
            panOnDrag
            zoomOnScroll
            proOptions={{ hideAttribution: true }}
          >
            <Background color="var(--border-default)" gap={20} size={1} />
            <Controls showInteractive={false} className="rf-controls" />
          </ReactFlow>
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
