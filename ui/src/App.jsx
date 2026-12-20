import React, { useCallback, useEffect, useState } from "react";
import { AgentGraph } from "./components/AgentGraph.jsx";
import { EventLogPanel } from "./components/EventLogPanel.jsx";
import { HITLPanel } from "./components/HITLPanel.jsx";
import { IconNode, StatusBadge } from "./components/Icons.jsx";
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
  const [goal, setGoal] = useState("Promote updated 4-key rate-limit policy");
  const [events, setEvents] = useState([]);
  const [activeAgent, setActiveAgent] = useState(null);
  const [runStatus, setRunStatus] = useState("idle");
  const [pendingGate, setPendingGate] = useState(null);
  const [keySnapshot, setKeySnapshot] = useState(DEFAULT_SNAPSHOT);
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
      await fetch("/api/runs", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ goal: goal.trim(), mode: "demo", risk_profile: riskProfile }),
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

  return (
    <div className="app-shell">
      <div className="shell-inner">
        <header className="topbar">
          <div className="brand">
            <div className="brand-mark" aria-hidden="true">
              <IconNode />
            </div>
            <div>
              <h1>Syntra</h1>
              <p>Synchronized intelligence working together</p>
            </div>
          </div>

          <div className="topbar-meta">
            <div
              className={`chip-group${busy ? " is-fading" : ""}`}
              aria-label="Four active agent roles"
            >
              <span className="chip-stack-item mono" title="Planner">P</span>
              <span className="chip-stack-item mono" title="Researcher">R</span>
              <span className="chip-stack-item mono" title="Reviewer">V</span>
              <span className="chip-stack-item chip-stack-count mono">+1</span>
            </div>
            <StatusBadge
              variant={keySnapshot.live_keys_configured ? "ok" : "pending"}
              label={keySnapshot.live_keys_configured ? "Keys Loaded" : "Demo Pool"}
            />
          </div>
        </header>

        <section className="run-bar" aria-label="Start orchestration run">
          <input
            type="text"
            className="goal-input"
            aria-label="Run goal"
            value={goal}
            onChange={(e) => setGoal(e.target.value)}
            placeholder="Describe a goal for Syntra"
          />
          <div className="run-actions">
            <button
              type="button"
              className="btn btn-primary"
              disabled={busy}
              onClick={() => startRun("high")}
            >
              Run High-Risk
            </button>
            <button
              type="button"
              className="btn"
              disabled={busy}
              onClick={() => startRun("low")}
            >
              Run Low-Risk
            </button>
          </div>
        </section>

        <main className="grid-main">
          <div style={{ display: "flex", flexDirection: "column", gap: "20px", minWidth: 0 }}>
            <AgentGraph activeAgent={activeAgent} runStatus={runStatus} />
            <EventLogPanel events={events} />
          </div>

          <div style={{ display: "flex", flexDirection: "column", gap: "20px", minWidth: 0 }}>
            <HITLPanel gate={pendingGate} onDecision={handleDecision} disabled={busy} />
            <KeyRotationPanel snapshot={keySnapshot} />
          </div>
        </main>
      </div>
    </div>
  );
}
