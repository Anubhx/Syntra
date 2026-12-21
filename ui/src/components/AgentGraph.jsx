import React, { useCallback, useEffect, useMemo, useState } from "react";
import * as Dialog from "@radix-ui/react-dialog";
import { motion } from "framer-motion";
import ReactFlow, {
  Background,
  Controls,
  Handle,
  MarkerType,
  Position,
  addEdge,
  useEdgesState,
  useNodesState,
} from "reactflow";
import "reactflow/dist/base.css";
import { SolarIcon, StatusBadge } from "./Icons.jsx";
import { EASE_ARRAY, REVEAL_DELAY, REVEAL_DURATION } from "../motion.js";

const AGENT_REGISTRY = [
  { type: "planner", label: "Planner", description: "Splits a goal into ordered, risk-tagged steps.", icon: "routing-2-bold-duotone" },
  { type: "researcher", label: "Researcher", description: "Gathers facts, constraints, and evidence.", icon: "magnifer-bold-duotone" },
  { type: "reviewer", label: "Reviewer", description: "Scores risk, verifies claims, and triggers HITL gate.", icon: "shield-check-bold-duotone" },
  { type: "executor", label: "Executor", description: "Runs the approved action idempotently.", icon: "play-circle-bold-duotone" },
];

const REGISTRY_MAP = Object.fromEntries(AGENT_REGISTRY.map((a) => [a.type, a]));

const DEFAULT_FLOW = {
  version: 1,
  nodes: [
    { id: "planner", agent_type: "planner", position: { x: 0, y: 24 }, config: {} },
    { id: "researcher", agent_type: "researcher", position: { x: 264, y: 24 }, config: {} },
    { id: "reviewer", agent_type: "reviewer", position: { x: 528, y: 24 }, config: {} },
    { id: "executor", agent_type: "executor", position: { x: 792, y: 24 }, config: {} },
  ],
  edges: [
    { id: "e-planner-researcher", source: "planner", target: "researcher" },
    { id: "e-researcher-reviewer", source: "researcher", target: "reviewer" },
    { id: "e-reviewer-executor", source: "reviewer", target: "executor" },
  ],
};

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

function buildRFNodes(flowNodes, activeAgent, runStatus) {
  const activeIdx = activeAgent ? flowNodes.findIndex((n) => n.agent_type === activeAgent) : -1;
  return flowNodes.map((n, idx) => {
    const meta = REGISTRY_MAP[n.agent_type] || REGISTRY_MAP.planner;
    const isActive = activeAgent === n.agent_type;
    const isDone = runStatus === "completed" || (activeIdx >= 0 && idx < activeIdx);
    const nodeBadge = isActive
      ? runStatus === "awaiting_hitl"
        ? { variant: "warn", label: "Waiting" }
        : { variant: "running", label: "Running" }
      : isDone
      ? { variant: "ok", label: "Done" }
      : { variant: "ok", label: "Ready" };

    return {
      id: n.id,
      type: "syntraAgent",
      position: n.position || { x: idx * 264, y: 24 },
      draggable: true,
      data: {
        name: meta.label,
        role: meta.description,
        icon: meta.icon,
        agent_type: n.agent_type,
        isActive,
        isDone,
        nodeBadge,
      },
    };
  });
}

function buildRFEdges(flowEdges, activeAgent, runStatus) {
  return flowEdges.map((e) => {
    const active = runStatus === "running" || runStatus === "completed";
    const color = active ? "var(--accent)" : "var(--border-strong)";
    return {
      id: e.id,
      source: e.source,
      target: e.target,
      type: "smoothstep",
      animated: runStatus === "running",
      markerEnd: { type: MarkerType.ArrowClosed, color, width: 16, height: 16 },
      style: { stroke: color, strokeWidth: active ? 2.2 : 1.5 },
    };
  });
}

export function AgentGraph({ activeAgent, runStatus, getAuthToken }) {
  const [flowVersion, setFlowVersion] = useState(1);
  const [rfNodes, setRfNodes, onNodesChange] = useNodesState(
    buildRFNodes(DEFAULT_FLOW.nodes, activeAgent, runStatus)
  );
  const [rfEdges, setRfEdges, onEdgesChange] = useEdgesState(
    buildRFEdges(DEFAULT_FLOW.edges, activeAgent, runStatus)
  );
  const [editorOpen, setEditorOpen] = useState(false);
  const [newAgentType, setNewAgentType] = useState("researcher");
  const [saveError, setSaveError] = useState("");
  const [saveNote, setSaveNote] = useState("");

  useEffect(() => {
    setRfNodes((prev) =>
      buildRFNodes(
        prev.map((n) => ({ id: n.id, agent_type: n.data.agent_type, position: n.position })),
        activeAgent,
        runStatus
      )
    );
    setRfEdges((prev) =>
      buildRFEdges(
        prev.map((e) => ({ id: e.id, source: e.source, target: e.target })),
        activeAgent,
        runStatus
      )
    );
  }, [activeAgent, runStatus, setRfNodes, setRfEdges]);

  const onConnect = useCallback(
    (connection) => {
      setRfEdges((eds) =>
        addEdge(
          {
            ...connection,
            id: `e-${connection.source}-${connection.target}`,
            type: "smoothstep",
            markerEnd: { type: MarkerType.ArrowClosed, color: "var(--accent)", width: 16, height: 16 },
            style: { stroke: "var(--accent)", strokeWidth: 2 },
          },
          eds
        )
      );
    },
    [setRfEdges]
  );

  const handleAddNode = () => {
    const id = `${newAgentType}-${rfNodes.length + 1}`;
    const meta = REGISTRY_MAP[newAgentType];
    setRfNodes((prev) => [
      ...prev,
      {
        id,
        type: "syntraAgent",
        position: { x: prev.length * 220, y: 120 },
        draggable: true,
        data: {
          name: meta.label,
          role: meta.description,
          icon: meta.icon,
          agent_type: newAgentType,
          isActive: false,
          isDone: false,
          nodeBadge: { variant: "ok", label: "Ready" },
        },
      },
    ]);
    setSaveError("");
  };

  const handleRemoveNode = (id) => {
    const target = rfNodes.find((n) => n.id === id);
    if (target?.data?.agent_type === "reviewer") {
      setSaveError("Warning: removing a Reviewer/HITL gate breaks the HITL-before-executor invariant.");
    } else {
      setSaveError("");
    }
    setRfNodes((prev) => prev.filter((n) => n.id !== id));
    setRfEdges((prev) => prev.filter((e) => e.source !== id && e.target !== id));
  };

  const handleToggleCheckpoint = (id) => {
    setRfNodes((prev) =>
      prev.map((n) =>
        n.id === id
          ? { ...n, data: { ...n.data, manual_checkpoint: !n.data.manual_checkpoint } }
          : n
      )
    );
  };

  const handleSaveFlow = async () => {
    const payload = {
      version: flowVersion,
      nodes: rfNodes.map((n) => ({
        id: n.id,
        agent_type: n.data.agent_type,
        position: { x: Math.round(n.position.x), y: Math.round(n.position.y) },
        manual_checkpoint: Boolean(n.data.manual_checkpoint),
        config: {},
      })),
      edges: rfEdges.map((e) => ({ id: e.id, source: e.source, target: e.target })),
    };
    try {
      const token = getAuthToken ? await getAuthToken() : null;
      const headers = { "Content-Type": "application/json" };
      if (token) headers.Authorization = `Bearer ${token}`;
      const res = await fetch("/api/flow", {
        method: "PUT",
        headers,
        body: JSON.stringify(payload),
      });
      if (!res.ok) {
        const err = await res.json().catch(() => ({}));
        setSaveError(err.detail || "Flow validation failed.");
        return;
      }
      const saved = await res.json();
      setFlowVersion(saved.version || flowVersion + 1);
      setSaveError("");
      setSaveNote(`Saved flow v${saved.version || flowVersion + 1}`);
      window.setTimeout(() => setSaveNote(""), 2500);
    } catch {
      setSaveError("Could not reach server to validate flow.");
    }
  };

  const statusMeta = useMemo(
    () =>
      runStatus === "awaiting_hitl"
        ? { variant: "warn", label: "Paused at HITL" }
        : runStatus === "running"
        ? { variant: "running", label: "Running" }
        : runStatus === "rejected"
        ? { variant: "high", label: "Rejected" }
        : runStatus === "completed"
        ? { variant: "ok", label: "Completed" }
        : { variant: "ok", label: "Ready" },
    [runStatus]
  );

  return (
    <motion.section
      className="card card-primary col-span-8"
      aria-labelledby="agent-graph-title"
      initial={{ opacity: 0, y: 12 }}
      animate={{ opacity: 1, y: 0 }}
      transition={{ duration: REVEAL_DURATION, ease: EASE_ARRAY, delay: REVEAL_DELAY }}
    >
      <div className="card-header">
        <div className="card-title-group">
          <div className="card-icon">
            <SolarIcon name="diagram-up-bold-duotone" size={20} />
          </div>
          <div>
            <h2 id="agent-graph-title">Agent Graph</h2>
            <span className="card-sub mono">Flow v{flowVersion} · drag nodes &amp; connect edges</span>
          </div>
        </div>
        <div className="result-header-badges">
          <button
            type="button"
            className="btn"
            style={{ minHeight: "34px", padding: "0 12px" }}
            onClick={() => setEditorOpen(true)}
          >
            <SolarIcon name="pen-new-square-linear" size={14} />
            <span>Edit flow</span>
          </button>
          <StatusBadge variant={statusMeta.variant} label={statusMeta.label} />
        </div>
      </div>

      <div className="pipeline-stage">
        <div className="rf-canvas" role="region" aria-label="Interactive agent pipeline graph">
          <ReactFlow
            nodes={rfNodes}
            edges={rfEdges}
            nodeTypes={NODE_TYPES}
            onNodesChange={onNodesChange}
            onEdgesChange={onEdgesChange}
            onConnect={onConnect}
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

        <div className="pipeline-footer">
          <span className="mono">{rfNodes.length} nodes · {rfEdges.length} edges · single-writer DAG</span>
          {saveNote && <span className="badge badge-ok">{saveNote}</span>}
        </div>
      </div>

      {/* Adding/removing agent nodes happens ONLY inside this Radix Dialog */}
      <Dialog.Root open={editorOpen} onOpenChange={setEditorOpen}>
        <Dialog.Portal>
          <Dialog.Overlay className="radix-dialog-overlay" />
          <Dialog.Content className="radix-dialog-content">
            <div className="radix-dialog-header">
              <div>
                <Dialog.Title className="radix-dialog-title">Edit Flow Nodes</Dialog.Title>
                <Dialog.Description className="card-sub">
                  Add or remove agent nodes. Every path to an Executor must pass through a Reviewer/HITL gate.
                </Dialog.Description>
              </div>
              <Dialog.Close asChild>
                <button type="button" className="btn radix-dialog-close" aria-label="Close flow editor">
                  <span>Close</span>
                </button>
              </Dialog.Close>
            </div>

            <div className="radix-dialog-body">
              <div className="hitl-action-box">
                <label className="field-label" htmlFor="add-agent-select">
                  Add agent from registry
                </label>
                <div style={{ display: "flex", gap: "8px", flexWrap: "wrap" }}>
                  <select
                    id="add-agent-select"
                    className="goal-input goal-input-plain"
                    style={{ flex: 1, height: "40px" }}
                    value={newAgentType}
                    onChange={(e) => setNewAgentType(e.target.value)}
                  >
                    {AGENT_REGISTRY.map((a) => (
                      <option key={a.type} value={a.type}>
                        {a.label}: {a.description}
                      </option>
                    ))}
                  </select>
                  <button type="button" className="btn btn-primary" style={{ minHeight: "40px" }} onClick={handleAddNode}>
                    Add Node
                  </button>
                </div>
              </div>

              <div>
                <span className="field-label">Current nodes ({rfNodes.length})</span>
                <ul className="event-list" style={{ maxHeight: "200px" }}>
                  {rfNodes.map((n) => (
                    <li key={n.id} className="key-row">
                      <div>
                        <div className="mono" style={{ fontSize: "13px" }}>
                          {n.id} ({n.data.agent_type})
                        </div>
                        <label style={{ display: "inline-flex", alignItems: "center", gap: "6px", fontSize: "12px", color: "var(--ink-secondary)", marginTop: "4px" }}>
                          <input
                            type="checkbox"
                            checked={Boolean(n.data.manual_checkpoint)}
                            onChange={() => handleToggleCheckpoint(n.id)}
                          />
                          <span>Pause here for my review</span>
                        </label>
                      </div>
                      <button
                        type="button"
                        className="btn btn-danger"
                        style={{ minHeight: "32px", padding: "0 10px" }}
                        onClick={() => handleRemoveNode(n.id)}
                      >
                        Remove
                      </button>
                    </li>
                  ))}
                </ul>
              </div>

              {saveError && (
                <div className="badge badge-high" role="alert" style={{ whiteSpace: "normal", borderRadius: "8px" }}>
                  <SolarIcon name="danger-triangle-linear" size={14} />
                  <span>{saveError}</span>
                </div>
              )}

              <div className="hitl-controls">
                <button type="button" className="btn btn-primary" onClick={handleSaveFlow}>
                  Save Flow
                </button>
              </div>
            </div>
          </Dialog.Content>
        </Dialog.Portal>
      </Dialog.Root>
    </motion.section>
  );
}
