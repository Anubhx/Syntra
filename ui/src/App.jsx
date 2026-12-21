import React, { useCallback, useEffect, useState } from "react";
import { MotionConfig, motion, AnimatePresence } from "framer-motion";
import { AgentGraph } from "./components/AgentGraph.jsx";
import { ConfidenceBadge } from "./components/ConfidenceBadge.jsx";
import { EventLogPanel } from "./components/EventLogPanel.jsx";
import { HITLPanel } from "./components/HITLPanel.jsx";
import { SolarIcon, StatusBadge } from "./components/Icons.jsx";
import { SystemHealthBadge } from "./components/SystemHealthBadge.jsx";

export default function App() {
  const [goal, setGoal] = useState("");
  const [events, setEvents] = useState([]);
  const [activeAgent, setActiveAgent] = useState(null);
  const [runStatus, setRunStatus] = useState("idle");
  const [latestRun, setLatestRun] = useState(null);
  const [pendingGate, setPendingGate] = useState(null);
  const [health, setHealth] = useState({ status: "ok" });
  const [detailsOpen, setDetailsOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const [errorMsg, setErrorMsg] = useState("");

  const pollStatus = useCallback(async () => {
    try {
      const [healthRes, gatesRes, runsRes] = await Promise.all([
        fetch("/api/system/health"),
        fetch("/api/gates"),
        fetch("/api/runs"),
      ]);
      if (healthRes.ok) {
        setHealth(await healthRes.json());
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
      // Backend offline (preview or unit test)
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

  const startRun = async (e) => {
    e?.preventDefault();
    if (!goal.trim()) return;
    setBusy(true);
    setErrorMsg("");
    try {
      const res = await fetch("/api/runs", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ goal: goal.trim(), mode: "auto" }),
      });
      if (!res.ok) {
        const body = await res.json().catch(() => ({}));
        setErrorMsg(body.detail || `Request failed (${res.status})`);
      }
      await pollStatus();
    } catch {
      setErrorMsg("Unable to reach the Syntra server.");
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

  const hasResult = Boolean(latestRun && (latestRun.execution || latestRun.research));
  const verification = latestRun?.verification || null;
  const pdfUrl =
    latestRun && latestRun.status === "completed"
      ? `/api/runs/${latestRun.run_id}/report.pdf?type=results`
      : null;
  const technicalPdfUrl =
    latestRun && latestRun.status === "completed"
      ? `/api/runs/${latestRun.run_id}/report.pdf?type=technical`
      : null;

  return (
    <MotionConfig reducedMotion="user">
      <div className="app-shell">
        <div className="console-container console-focused">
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
              <SystemHealthBadge health={health} />
            </div>
          </header>

          <main className="primary-stack">
            <motion.form
              className="command-bar"
              aria-label="Start orchestration run"
              onSubmit={startRun}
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
                  placeholder="What do you want Syntra to accomplish?"
                />
              </div>
              <div className="command-actions">
                <motion.button
                  whileTap={{ scale: 0.97 }}
                  type="submit"
                  className="btn btn-primary"
                  disabled={busy || !goal.trim()}
                >
                  <SolarIcon name="play-linear" size={17} />
                  <span>{busy ? "Running…" : "Run"}</span>
                </motion.button>
              </div>
            </motion.form>

            {errorMsg && (
              <div className="badge badge-high" role="alert">
                <SolarIcon name="danger-triangle-linear" size={14} />
                <span>{errorMsg}</span>
              </div>
            )}

            {/* HITL Approval Gate renders ONLY when a gate is actively pending */}
            {pendingGate && (
              <HITLPanel gate={pendingGate} onDecision={handleDecision} disabled={busy} />
            )}

            {/* Primary Result Card */}
            {hasResult && (
              <motion.section
                className="card card-primary"
                aria-labelledby="run-output-title"
                initial={{ opacity: 0, y: 10 }}
                animate={{ opacity: 1, y: 0 }}
                transition={{ duration: 0.25, ease: [0.22, 1, 0.36, 1] }}
              >
                <div className="card-header">
                  <div className="card-title-group">
                    <div className="card-icon">
                      <SolarIcon name="document-text-bold-duotone" size={20} />
                    </div>
                    <div>
                      <h2 id="run-output-title">Result</h2>
                      <span className="card-sub mono">{latestRun.goal}</span>
                    </div>
                  </div>
                  <div className="result-header-badges">
                    <ConfidenceBadge verification={verification} />
                    <StatusBadge
                      variant={
                        latestRun.status === "completed"
                          ? "ok"
                          : latestRun.status === "rejected"
                          ? "high"
                          : "running"
                      }
                      label={latestRun.status}
                    />
                    {pdfUrl && (
                      <a href={pdfUrl} className="btn btn-primary" download>
                        <SolarIcon name="download-minimalistic-linear" size={16} />
                        <span>Download Report</span>
                      </a>
                    )}
                  </div>
                </div>

                {latestRun.execution?.result_summary && (
                  <div className="hitl-action-box">
                    <span className="field-label">Final Answer</span>
                    <div>{latestRun.execution.result_summary}</div>
                  </div>
                )}

                {latestRun.research?.findings?.length > 0 && (
                  <div className="findings-grid">
                    {latestRun.research.findings.map((f, i) => (
                      <article key={`${f.topic}-${i}`} className="finding-card">
                        <div className="finding-head">
                          <strong>{f.topic}</strong>
                          <span className="badge badge-ok mono">
                            {Math.round((f.confidence ?? 0) * 100)}%
                          </span>
                        </div>
                        <p className="finding-body">{f.summary}</p>
                        <span className="card-sub mono">source: {f.source}</span>
                      </article>
                    ))}
                  </div>
                )}
              </motion.section>
            )}

            {!hasResult && !pendingGate && (
              <section className="empty-state primary-empty" aria-label="Ready prompt">
                <div className="empty-state-icon">
                  <SolarIcon name="compass-bold-duotone" size={24} />
                </div>
                <h3>Ready for any goal</h3>
                <p>
                  Enter a task above and click Run. Syntra plans, researches,
                  verifies claims, pauses for approval on high-risk actions, and
                  shows the final answer here.
                </p>
              </section>
            )}

            {/* Single collapsed-by-default disclosure for Agent Graph & Event Log */}
            <div className="details-disclosure">
              <button
                type="button"
                className="btn details-toggle"
                aria-expanded={detailsOpen}
                aria-controls="run-details-region"
                onClick={() => setDetailsOpen((prev) => !prev)}
              >
                <SolarIcon
                  name={detailsOpen ? "alt-arrow-up-linear" : "alt-arrow-down-linear"}
                  size={16}
                />
                <span>Run details</span>
                {events.length > 0 && (
                  <span className="badge badge-running mono">{events.length} events</span>
                )}
              </button>

              <AnimatePresence initial={false}>
                {detailsOpen && (
                  <motion.div
                    id="run-details-region"
                    className="console-grid details-grid"
                    initial={{ opacity: 0, height: 0 }}
                    animate={{ opacity: 1, height: "auto" }}
                    exit={{ opacity: 0, height: 0 }}
                    transition={{ duration: 0.24, ease: [0.22, 1, 0.36, 1] }}
                  >
                    <AgentGraph activeAgent={activeAgent} runStatus={runStatus} />
                    <EventLogPanel events={events} />
                    {technicalPdfUrl && (
                      <div className="col-span-12" style={{ display: "flex", justifyContent: "flex-end" }}>
                        <a href={technicalPdfUrl} className="card-sub" style={{ color: "var(--accent)", textDecoration: "underline" }} download>
                          Download technical trace (PDF)
                        </a>
                      </div>
                    )}
                  </motion.div>
                )}
              </AnimatePresence>
            </div>
          </main>
        </div>
      </div>
    </MotionConfig>
  );
}
