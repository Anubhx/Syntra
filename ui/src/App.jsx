import React, { useCallback, useEffect, useState } from "react";
import { MotionConfig, motion } from "framer-motion";
import { AgentGraph } from "./components/AgentGraph.jsx";
import { EventLogPanel } from "./components/EventLogPanel.jsx";
import { HITLPanel } from "./components/HITLPanel.jsx";
import { SolarIcon, StatusBadge } from "./components/Icons.jsx";
import { KeyRotationPanel } from "./components/KeyRotationPanel.jsx";

const DEFAULT_SNAPSHOT = {
  model: "gemini-3.5-flash-lite",
  limits_per_key: { rpm: 15, tpm: 250000, rpd: 500 },
  cache: { hits: 0, misses: 0 },
  usage: { total_calls: 0, total_tokens: 0, runs_tracked: 0 },
  keys: [
    { slot: 1, masked_id: "****1001", status: "available", total_calls: 0, total_rotations: 0, cooldown_remaining_s: 0 },
    { slot: 2, masked_id: "****2002", status: "available", total_calls: 0, total_rotations: 0, cooldown_remaining_s: 0 },
    { slot: 3, masked_id: "****3003", status: "available", total_calls: 0, total_rotations: 0, cooldown_remaining_s: 0 },
    { slot: 4, masked_id: "****4004", status: "available", total_calls: 0, total_rotations: 0, cooldown_remaining_s: 0 },
  ],
};

export default function App() {
  const [goal, setGoal] = useState("Find top Indian cuisine date-night restaurants in Bengaluru");
  const [events, setEvents] = useState([]);
  const [activeAgent, setActiveAgent] = useState(null);
  const [runStatus, setRunStatus] = useState("idle");
  const [latestRun, setLatestRun] = useState(null);
  const [pendingGate, setPendingGate] = useState(null);
  const [keySnapshot, setKeySnapshot] = useState(DEFAULT_SNAPSHOT);
  const [runMode, setRunMode] = useState("auto");
  const [busy, setBusy] = useState(false);

  const pollStatus = useCallback(async () => {
    try {
      const [keysRes, gatesRes, runsRes] = await Promise.all([
        fetch("/api/keys/status"),
        fetch("/api/gates"),
        fetch("/api/runs"),
      ]);
      if (keysRes.ok) {
        setKeySnapshot(await keysRes.json());
      }
      if (gatesRes.ok) {
        const gates = await gatesRes.json();
        setPendingGate(gates[0] || null);
      }
      if (runsRes.ok) {
        const runs = await runsRes.json();
        const latest = runs[runs.length - 1];
        if (latest) {
          setLatestRun(latest);
          setActiveAgent(latest.active_agent);
          setRunStatus(latest.status);
        }
      }
    } catch {
      // Backend offline (preview or unit test) — keep local state intact
    }
  }, []);

  useEffect(() => {
    pollStatus();
    const timer = window.setInterval(pollStatus, 1000);
    let source;
    try {
      source = new EventSource("/api/events/stream");
      source.addEventListener("syntra_event", (msg) => {
        const entry = JSON.parse(msg.data);
        setEvents((prev) => {
          if (prev.some((e) => e.event_id === entry.event_id)) return prev;
          return [...prev, entry];
        });
        if (entry.event_type === "state_transition") {
          setActiveAgent(entry.data?.active_agent ?? null);
        }
        if (entry.event_type === "hitl_gate_paused") {
          setRunStatus("awaiting_hitl");
          setPendingGate(entry.data);
        }
        if (entry.event_type === "run_completed") {
          setRunStatus("completed");
          setActiveAgent(null);
          setPendingGate(null);
        }
        if (entry.event_type === "run_rejected") {
          setRunStatus("rejected");
          setActiveAgent(null);
          setPendingGate(null);
        }
      });
    } catch {
      // Ignore SSE errors when running without live server
    }
    return () => {
      window.clearInterval(timer);
      source?.close();
    };
  }, [pollStatus]);

  const startRun = async (riskProfile) => {
    if (!goal.trim()) return;
    setBusy(true);
    try {
      const effectiveMode =
        runMode === "auto"
          ? keySnapshot.live_keys_configured
            ? "live"
            : "demo"
          : runMode;
      await fetch("/api/runs", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ goal: goal.trim(), mode: effectiveMode, risk_profile: riskProfile }),
      });
      await pollStatus();
    } finally {
      setBusy(false);
    }
  };

  const handleDecision = async (payload) => {
    setBusy(true);
    try {
      const res = await fetch(`/api/gates/${payload.gate_id}/decision`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          decision: payload.decision,
          decided_by: "operator",
          edited_action: payload.edited_action,
          notes: payload.notes,
        }),
      });
      if (res.ok) {
        setPendingGate(null);
      }
      await pollStatus();
    } finally {
      setBusy(false);
    }
  };

  const roleMarkers = [
    { id: "planner", label: "P", title: "Planner" },
    { id: "researcher", label: "R", title: "Researcher" },
    { id: "reviewer", label: "V", title: "Reviewer" },
  ];

  return (
    <MotionConfig reducedMotion="user">
      <div className="app-shell">
        <div className="console-container">
          <header className="topbar">
            <div className="brand">
              <div className="brand-mark" aria-hidden="true">
                <SolarIcon name="widget-5-bold-duotone" size={22} />
              </div>
              <div>
                <h1>Syntra</h1>
                <p>Synchronized intelligence working together</p>
              </div>
            </div>

            <div className="topbar-meta">
              <div className="role-cluster" aria-label="Four active agent roles">
                {roleMarkers.map((role) => (
                  <span
                    key={role.id}
                    className={`role-chip mono${activeAgent === role.id ? " is-active" : ""}`}
                    title={role.title}
                  >
                    {role.label}
                  </span>
                ))}
                <span className="role-chip role-chip-extra mono" title="Executor">
                  +1
                </span>
              </div>
              <StatusBadge
                variant={keySnapshot.live_keys_configured ? "ok" : "warn"}
                label={keySnapshot.live_keys_configured ? "Keys Loaded" : "Demo Pool"}
              />
            </div>
          </header>

          <main className="console-grid">
            <motion.section
              className="command-bar col-span-12"
              aria-label="Start orchestration run"
              initial={{ opacity: 0, y: 10 }}
              animate={{ opacity: 1, y: 0 }}
              transition={{ duration: 0.28, ease: [0.22, 1, 0.36, 1] }}
            >
              <div className="command-input-wrap">
                <span className="command-input-icon">
                  <SolarIcon name="command-linear" size={18} />
                </span>
                <input
                  type="text"
                  className="goal-input"
                  aria-label="Run goal"
                  value={goal}
                  onChange={(e) => setGoal(e.target.value)}
                  placeholder="Describe a goal for Syntra’s agent pipeline"
                />
              </div>
              <div className="command-actions">
                <div className="radix-tabs-list" role="group" aria-label="Execution mode">
                  <button
                    type="button"
                    className="radix-tab-trigger"
                    data-state={runMode === "auto" || runMode === "live" ? "active" : "inactive"}
                    onClick={() => setRunMode("live")}
                  >
                    Live
                  </button>
                  <button
                    type="button"
                    className="radix-tab-trigger"
                    data-state={runMode === "demo" ? "active" : "inactive"}
                    onClick={() => setRunMode("demo")}
                  >
                    Demo
                  </button>
                </div>
                <motion.button
                  whileTap={{ scale: 0.97 }}
                  type="button"
                  className="btn btn-primary"
                  disabled={busy}
                  onClick={() => startRun("high")}
                >
                  <SolarIcon name="play-linear" size={17} />
                  <span>Run Goal</span>
                </motion.button>
              </div>
            </motion.section>

            <AgentGraph activeAgent={activeAgent} runStatus={runStatus} />
            <HITLPanel gate={pendingGate} onDecision={handleDecision} disabled={busy} />

            {latestRun && (latestRun.research || latestRun.execution) && (
              <section className="card col-span-12" aria-labelledby="run-output-title">
                <div className="card-header">
                  <div className="card-title-group">
                    <div className="card-icon">
                      <SolarIcon name="document-text-bold-duotone" size={20} />
                    </div>
                    <div>
                      <h2 id="run-output-title">Run Output</h2>
                      <span className="card-sub mono">{latestRun.goal}</span>
                    </div>
                  </div>
                  <StatusBadge
                    variant={latestRun.status === "completed" ? "ok" : latestRun.status === "rejected" ? "high" : "running"}
                    label={latestRun.status}
                  />
                </div>
                {latestRun.execution?.result_summary && (
                  <div className="hitl-action-box">
                    <span className="field-label">Executor Result</span>
                    <div>{latestRun.execution.result_summary}</div>
                  </div>
                )}
                {latestRun.research?.findings?.length > 0 && (
                  <div className="findings-grid">
                    {latestRun.research.findings.map((f, i) => (
                      <article key={`${f.topic}-${i}`} className="finding-card">
                        <div className="finding-head">
                          <strong>{f.topic}</strong>
                          <span className="badge badge-ok mono">{Math.round((f.confidence ?? 0) * 100)}%</span>
                        </div>
                        <p className="finding-body">{f.summary}</p>
                        <span className="card-sub mono">source: {f.source}</span>
                      </article>
                    ))}
                  </div>
                )}
              </section>
            )}

            <EventLogPanel events={events} />
            <KeyRotationPanel snapshot={keySnapshot} />
          </main>
        </div>
      </div>
    </MotionConfig>
  );
}
