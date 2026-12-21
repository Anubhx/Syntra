import React, { useCallback, useEffect, useRef, useState } from "react";
import {
  Show,
  SignInButton,
  SignUpButton,
  UserButton,
  useAuth,
  useClerk,
} from "@clerk/react";
import { MotionConfig, motion, AnimatePresence } from "framer-motion";
import { AgentGraph } from "./components/AgentGraph.jsx";
import { ConfidenceBadge } from "./components/ConfidenceBadge.jsx";
import { EventLogPanel } from "./components/EventLogPanel.jsx";
import { HITLPanel } from "./components/HITLPanel.jsx";
import { SystemHealthBadge } from "./components/SystemHealthBadge.jsx";
import {
  EASE_ARRAY,
  getEntranceProps,
  useGsapButtonFeedback,
  useIsPhone,
} from "./motion.js";

const WORKFLOW_STAGES = [
  {
    step: "01",
    key: "planner",
    title: "Planner",
    handoff: "Hands off to Researcher",
    desc: "Breaks your goal into ordered, risk-tagged steps.",
    sampleGoal: "Plan a zero-downtime database migration with rollback checkpoints",
    icon: (
      <svg width="15" height="15" viewBox="0 0 24 24" fill="none" aria-hidden="true">
        <path d="M4 6h16M4 12h16M4 18h8" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" />
      </svg>
    ),
  },
  {
    step: "02",
    key: "researcher",
    title: "Researcher",
    handoff: "Hands off to Reviewer",
    desc: "Collects verifiable facts, constraints, and sources.",
    sampleGoal: "Research rate-limit resilience patterns for multi-key Gemini clients",
    icon: (
      <svg width="15" height="15" viewBox="0 0 24 24" fill="none" aria-hidden="true">
        <circle cx="11" cy="11" r="6.5" stroke="currentColor" strokeWidth="1.8" />
        <path d="M20 20l-4.5-4.5" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" />
      </svg>
    ),
  },
  {
    step: "03",
    key: "reviewer",
    title: "Reviewer",
    handoff: "Gates or passes to Executor",
    desc: "Verifies claims and pauses high-risk actions for approval.",
    sampleGoal: "Promote updated routing table to production pool",
    icon: (
      <svg width="15" height="15" viewBox="0 0 24 24" fill="none" aria-hidden="true">
        <path d="M12 3l7 3v6c0 4.5-3 7.5-7 9-4-1.5-7-4.5-7-9V6l7-3z" stroke="currentColor" strokeWidth="1.6" strokeLinejoin="round" />
      </svg>
    ),
  },
  {
    step: "04",
    key: "executor",
    title: "Executor",
    handoff: "Streams to Event Log",
    desc: "Runs the approved action idempotently and returns the result.",
    sampleGoal: "Summarize system readiness checks and generate audit report",
    icon: (
      <svg width="15" height="15" viewBox="0 0 24 24" fill="none" aria-hidden="true">
        <path d="M8 5l11 7-11 7V5z" fill="currentColor" />
      </svg>
    ),
  },
];

const QUICK_TASKS = [
  { label: "Audit routing change", goal: "Promote updated routing table to production pool" },
  { label: "Explain capabilities", goal: "Summarize what Syntra agents can verify and execute" },
  { label: "Check API resilience", goal: "Research free-tier Gemini key rotation with 429 backoff" },
];

export default function App() {
  const shellRef = useRef(null);
  const consoleRef = useRef(null);
  const pendingGoalRef = useRef("");
  const isPhone = useIsPhone();
  useGsapButtonFeedback(shellRef);

  const { isLoaded, isSignedIn, getToken } = useAuth();
  const { openSignIn } = useClerk();

  const [goal, setGoal] = useState("");
  const [events, setEvents] = useState([]);
  const [runs, setRuns] = useState([]);
  const [selectedRunId, setSelectedRunId] = useState(null);
  const [activeAgent, setActiveAgent] = useState(null);
  const [runStatus, setRunStatus] = useState("idle");
  const [latestRun, setLatestRun] = useState(null);
  const [pendingGate, setPendingGate] = useState(null);
  const [health, setHealth] = useState({ status: "ok" });
  const [detailsOpen, setDetailsOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const [errorMsg, setErrorMsg] = useState("");
  const [authPrompt, setAuthPrompt] = useState(false);
  const [streamToken, setStreamToken] = useState("");

  const pollStatus = useCallback(async () => {
    try {
      const healthRes = await fetch("/api/system/health");
      if (healthRes.ok) {
        setHealth(await healthRes.json());
      }

      if (!isLoaded || !isSignedIn) {
        return;
      }

      const token = await getToken();
      if (!token) return;
      setStreamToken(token);

      const authHeaders = { Authorization: `Bearer ${token}` };
      const [gatesRes, runsRes] = await Promise.all([
        fetch("/api/gates", { headers: authHeaders }),
        fetch("/api/runs", { headers: authHeaders }),
      ]);
      if (gatesRes.ok) {
        const gates = await gatesRes.json();
        setPendingGate(gates[0] || null);
      }
      if (runsRes.ok) {
        const runsList = await runsRes.json();
        setRuns(runsList);
        const targetRun =
          (selectedRunId && runsList.find((r) => r.run_id === selectedRunId)) ||
          runsList[runsList.length - 1];
        if (targetRun) {
          setLatestRun(targetRun);
          setActiveAgent(targetRun.active_agent);
          setRunStatus(targetRun.status);
          const evRes = await fetch(`/api/runs/${targetRun.run_id}/events`, { headers: authHeaders });
          if (evRes.ok) {
            setEvents(await evRes.json());
          }
        }
      }
    } catch {
      // Backend offline (preview or unit test)
    }
  }, [getToken, isLoaded, isSignedIn, selectedRunId]);

  useEffect(() => {
    pollStatus();
    const timer = window.setInterval(pollStatus, 1000);
    return () => window.clearInterval(timer);
  }, [pollStatus]);

  useEffect(() => {
    if (!isLoaded || !isSignedIn) {
      setStreamToken("");
      return undefined;
    }

    let cancelled = false;
    let source;

    (async () => {
      try {
        const token = await getToken();
        if (!token || cancelled) return;
        setStreamToken(token);
        source = new EventSource(`/api/events/stream?token=${encodeURIComponent(token)}`);
        source.addEventListener("syntra_event", (msg) => {
          const entry = JSON.parse(msg.data);
          if (selectedRunId && entry.run_id && entry.run_id !== selectedRunId) {
            return;
          }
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
    })();

    return () => {
      cancelled = true;
      source?.close();
    };
  }, [getToken, isLoaded, isSignedIn, selectedRunId]);

  const routeToConsole = useCallback(() => {
    if (typeof window !== "undefined") {
      if (window.location.hash !== "#console") {
        window.history.replaceState(null, "", "#console");
      }
      consoleRef.current?.scrollIntoView?.({ behavior: "smooth", block: "start" });
    }
  }, []);

  const promptSignIn = useCallback(
    (intendedGoal = "") => {
      const cleaned = intendedGoal.trim();
      if (cleaned) {
        pendingGoalRef.current = cleaned;
      }
      setAuthPrompt(true);
      setErrorMsg("");
      openSignIn?.();
    },
    [openSignIn]
  );

  const executeGoal = useCallback(
    async (taskText) => {
      const trimmed = taskText.trim();
      if (!isLoaded || !isSignedIn) {
        promptSignIn(trimmed);
        return;
      }
      if (!trimmed) return;
      setAuthPrompt(false);
      setGoal(trimmed);
      setDetailsOpen(true);
      routeToConsole();
      setBusy(true);
      setErrorMsg("");
      try {
        const token = await getToken();
        if (!token) {
          promptSignIn(trimmed);
          return;
        }
        const res = await fetch("/api/runs", {
          method: "POST",
          headers: {
            "Content-Type": "application/json",
            Authorization: `Bearer ${token}`,
          },
          body: JSON.stringify({ goal: trimmed, mode: "auto" }),
        });
        if (res.status === 401) {
          promptSignIn(trimmed);
          return;
        }
        if (!res.ok) {
          const body = await res.json().catch(() => ({}));
          setErrorMsg(body.detail || `Request failed (${res.status})`);
        } else {
          const started = await res.json().catch(() => ({}));
          if (started.run_id) {
            setSelectedRunId(started.run_id);
            setEvents([]);
          }
        }
        await pollStatus();
      } catch {
        setErrorMsg("Unable to reach the Syntra server.");
      } finally {
        setBusy(false);
      }
    },
    [getToken, isLoaded, isSignedIn, pollStatus, promptSignIn, routeToConsole]
  );

  // If the user clicked Run while signed out and just signed in, run their queued goal.
  useEffect(() => {
    if (isLoaded && isSignedIn) {
      setAuthPrompt(false);
      if (pendingGoalRef.current) {
        const queued = pendingGoalRef.current;
        pendingGoalRef.current = "";
        executeGoal(queued);
      }
    }
  }, [executeGoal, isLoaded, isSignedIn]);

  const startRun = async (e) => {
    e?.preventDefault();
    if (!isLoaded || !isSignedIn) {
      promptSignIn(goal);
      return;
    }
    await executeGoal(goal);
  };

  /**
   * Preserves existing routing: if the user typed a request and clicks any quick task
   * or stage item, start their typed request (or prompt Sign in to run if logged out);
   * otherwise fill and run the clicked item's task directly.
   */
  const handleEntryClick = async (fallbackGoal) => {
    const targetGoal = goal.trim() || fallbackGoal;
    if (!isLoaded || !isSignedIn) {
      if (!goal.trim() && fallbackGoal) {
        setGoal(fallbackGoal);
      }
      promptSignIn(targetGoal);
      return;
    }
    await executeGoal(targetGoal);
  };

  const handleDecision = async (payload) => {
    if (!isLoaded || !isSignedIn) {
      promptSignIn();
      return;
    }
    setBusy(true);
    try {
      const token = await getToken();
      if (!token) {
        promptSignIn();
        return;
      }
      const res = await fetch(`/api/gates/${payload.gate_id}/decision`, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          Authorization: `Bearer ${token}`,
        },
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

  const selectHistoricalRun = useCallback(
    async (run) => {
      setSelectedRunId(run.run_id);
      setLatestRun(run);
      setActiveAgent(run.active_agent);
      setRunStatus(run.status);
      setDetailsOpen(true);
      routeToConsole();
      try {
        const token = await getToken();
        if (!token) return;
        const [runRes, eventsRes] = await Promise.all([
          fetch(`/api/runs/${run.run_id}`, { headers: { Authorization: `Bearer ${token}` } }),
          fetch(`/api/runs/${run.run_id}/events`, { headers: { Authorization: `Bearer ${token}` } }),
        ]);
        if (runRes.ok) {
          const freshRun = await runRes.json();
          setLatestRun(freshRun);
          setActiveAgent(freshRun.active_agent);
          setRunStatus(freshRun.status);
        }
        if (eventsRes.ok) {
          setEvents(await eventsRes.json());
        }
      } catch {
        // Ignore transient network errors when selecting past run
      }
    },
    [getToken, routeToConsole]
  );

  const hasResult = Boolean(latestRun && (latestRun.execution || latestRun.research));
  const verification = latestRun?.verification || null;
  const tokenQuery = streamToken ? `&token=${encodeURIComponent(streamToken)}` : "";
  const pdfUrl =
    latestRun && latestRun.status === "completed"
      ? `/api/runs/${latestRun.run_id}/report.pdf?type=results${tokenQuery}`
      : null;
  const technicalPdfUrl =
    latestRun && latestRun.status === "completed"
      ? `/api/runs/${latestRun.run_id}/report.pdf?type=technical${tokenQuery}`
      : null;

  return (
    <MotionConfig reducedMotion="user">
      <div className="app-shell" ref={shellRef}>
        <div className="console-container console-focused">
          <header className="topbar">
            <div className="brand">
              <div className="brand-mark" aria-hidden="true">
                <svg width="20" height="20" viewBox="0 0 24 24" fill="none">
                  <rect x="3" y="3" width="8" height="8" rx="2" fill="#fff" opacity="0.95" />
                  <rect x="13" y="3" width="8" height="8" rx="2" fill="#fff" opacity="0.55" />
                  <rect x="3" y="13" width="8" height="8" rx="2" fill="#fff" opacity="0.55" />
                  <rect x="13" y="13" width="8" height="8" rx="2" fill="#fff" opacity="0.95" />
                </svg>
              </div>
              <div>
                <h1>Syntra</h1>
                <p>Synchronized intelligence working together</p>
              </div>
            </div>

            <div className="topbar-meta">
              <SystemHealthBadge health={health} />
              <Show when="signed-out">
                <div className="auth-controls">
                  <SignInButton mode="modal">
                    <button type="button" className="btn auth-btn">
                      Sign in
                    </button>
                  </SignInButton>
                  <SignUpButton mode="modal">
                    <button type="button" className="btn btn-primary auth-btn">
                      Sign up
                    </button>
                  </SignUpButton>
                </div>
              </Show>
              <Show when="signed-in">
                <UserButton />
              </Show>
            </div>
          </header>

          <main className="primary-stack">
            {/* Hero section: centered Run input + clear explanation of product & agent handoffs */}
            <section
              className={`hero-stage${hasResult || pendingGate ? " hero-compact" : ""}`}
              aria-labelledby="hero-title"
            >
              {/* Grouped hero fade: headline, copy, and centered Run input animate together */}
              <motion.div
                className="hero-center-group"
                {...getEntranceProps({ isHero: true, isPhone })}
              >
                <div className="hero-copy">
                  <h2 id="hero-title" className="hero-title">
                    Run multi-agent tasks with{" "}
                    <mark className="highlight-overhang">approval gates</mark>
                  </h2>
                  <p className="hero-lead">
                    Four typed agents plan, gather evidence, check risk, and pause
                    for operator sign-off before anything executes.
                  </p>
                </div>

                <form
                  className="command-bar hero-command-bar"
                  aria-label="Start orchestration run"
                  onSubmit={startRun}
                >
                  <div className="command-input-wrap">
                    <span className="command-input-icon" aria-hidden="true">
                      <svg width="16" height="16" viewBox="0 0 24 24" fill="none">
                        <path
                          d="M4 17l5-5-5-5M12 19h8"
                          stroke="currentColor"
                          strokeWidth="2"
                          strokeLinecap="round"
                          strokeLinejoin="round"
                        />
                      </svg>
                    </span>
                    <input
                      id="run-goal-input"
                      name="goal"
                      type="text"
                      className="goal-input"
                      aria-label="Run goal"
                      value={goal}
                      onChange={(e) => setGoal(e.target.value)}
                      placeholder="Enter a goal for Syntra"
                    />
                  </div>
                  <div className="command-actions">
                    <button
                      type="submit"
                      className="btn btn-primary"
                      disabled={busy || (Boolean(isSignedIn) && !goal.trim())}
                    >
                      <svg width="12" height="12" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true">
                        <path d="M6 4l15 8-15 8V4z" />
                      </svg>
                      <span>{busy ? "Running…" : "Run"}</span>
                    </button>
                  </div>
                </form>

                {authPrompt && !isSignedIn && (
                  <div className="auth-gate-banner" role="status" aria-live="polite">
                    <div>
                      <strong>Sign in to run</strong>
                      <span>Only signed-in users can execute Syntra agent runs.</span>
                    </div>
                    <SignInButton mode="modal">
                      <button type="button" className="btn btn-primary auth-btn">
                        Sign in with Clerk
                      </button>
                    </SignInButton>
                  </div>
                )}

                <div className="hero-quick-row" aria-label="Example prompts">
                  <span className="hero-quick-label">Try a task:</span>
                  {QUICK_TASKS.map((item) => (
                    <button
                      key={item.label}
                      type="button"
                      className="quick-chip"
                      disabled={busy}
                      onClick={() => handleEntryClick(item.goal)}
                    >
                      {item.label}
                    </button>
                  ))}
                </div>
              </motion.div>

              {/* Agent operation & handoff guide beneath the centered Run bar */}
              {!hasResult && !pendingGate && (
                <div className="handoff-section" aria-label="How Syntra agents work">
                  <ol className="handoff-grid">
                    {WORKFLOW_STAGES.map((stage, idx) => (
                      <motion.li
                        key={stage.key}
                        className="handoff-item"
                        {...getEntranceProps({ isPhone, siblingIndex: idx })}
                      >
                        <button
                          type="button"
                          className="handoff-trigger"
                          data-interactive-card="true"
                          disabled={busy}
                          onClick={() => handleEntryClick(stage.sampleGoal)}
                        >
                          <div className="handoff-top">
                            <span className="handoff-step mono">{stage.step}</span>
                            <span className="handoff-icon" aria-hidden="true">
                              {stage.icon}
                            </span>
                          </div>
                          <strong className="handoff-title">{stage.title}</strong>
                          <p className="handoff-desc">{stage.desc}</p>
                          <span className="handoff-next mono">{stage.handoff}</span>
                        </button>
                      </motion.li>
                    ))}
                  </ol>

                  <motion.div
                    className="hero-safety-row"
                    {...getEntranceProps({ isPhone })}
                  >
                    <blockquote className="quote-hanging hero-quote">
                      “High-risk steps pause before execution. Nothing mutates
                      until an operator approves, edits, or rejects.”
                    </blockquote>
                    <p className="urgency-note">
                      <strong>Action gate:</strong> Every handoff is logged in{" "}
                      <code className="mono">run_01</code> append-only trace.
                    </p>
                  </motion.div>
                </div>
              )}
            </section>

            <Show when="signed-in">
              {/* Live console output region (#console) - authenticated users only */}
              <div id="console" ref={consoleRef} className="console-region">
                {errorMsg && (
                  <div className="pill pill-high error-pill" role="alert">
                    <strong>Action needed:</strong>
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
                    className="card card-result"
                    aria-labelledby="run-output-title"
                    {...getEntranceProps({ isPhone, tall: true })}
                  >
                    <div className="result-header">
                      <div className="card-title-group">
                        <div className="card-icon-accent" aria-hidden="true">
                          <svg width="16" height="16" viewBox="0 0 24 24" fill="none">
                            <path d="M4 5h16M4 12h16M4 19h10" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" />
                          </svg>
                        </div>
                        <div>
                          <h2 id="run-output-title">Result</h2>
                          <span className="card-sub mono">{latestRun.goal}</span>
                        </div>
                      </div>
                      <div className="result-header-badges">
                        <ConfidenceBadge verification={verification} />
                        <span
                          className={`pill ${
                            latestRun.status === "completed"
                              ? "pill-accent"
                              : latestRun.status === "rejected"
                              ? "pill-high"
                              : "pill-ok"
                          }`}
                        >
                          {latestRun.status === "completed" ? "✓ " : ""}
                          {latestRun.status}
                        </span>
                        {pdfUrl && (
                          <a href={pdfUrl} className="btn" download>
                            <span aria-hidden="true">↓</span>
                            <span>Download Report</span>
                          </a>
                        )}
                      </div>
                    </div>

                    {latestRun.execution?.result_summary && (
                      <div className="final-answer-box">
                        <span className="final-answer-label">Final answer</span>
                        <div className="final-answer-text">{latestRun.execution.result_summary}</div>
                      </div>
                    )}

                    {latestRun.research?.findings?.length > 0 && (
                      <div className="findings-grid">
                        {latestRun.research.findings.map((f, i) => (
                          <article key={`${f.topic}-${i}`} className="finding-card" data-interactive-card="true">
                            <div className="finding-head">
                              <strong>{f.topic}</strong>
                              <span className="pill pill-ok mono">
                                {Math.round((f.confidence ?? 0) * 100)}%
                              </span>
                            </div>
                            <p className="finding-body">{f.summary}</p>
                            <span className="finding-source mono">source: {f.source}</span>
                          </article>
                        ))}
                      </div>
                    )}
                  </motion.section>
                )}

                {/* Past Executions history list (persisted across sessions via Neon Postgres) */}
                {runs.length > 0 && (
                  <section className="history-strip" aria-label="Past executions">
                    <div className="history-strip-head">
                      <h3>Past executions</h3>
                      <span className="pill pill-accent mono">{runs.length} saved</span>
                    </div>
                    <ul className="history-list">
                      {[...runs].reverse().map((run) => {
                        const isSelected = latestRun?.run_id === run.run_id;
                        const statusClass =
                          run.status === "completed"
                            ? "pill-ok"
                            : run.status === "rejected" || run.status === "failed"
                            ? "pill-high"
                            : run.status === "awaiting_hitl"
                            ? "pill-warn"
                            : "pill-accent";
                        const when = run.created_at
                          ? new Date(run.created_at).toLocaleString([], {
                              month: "short",
                              day: "numeric",
                              hour: "2-digit",
                              minute: "2-digit",
                            })
                          : "";
                        return (
                          <li key={run.run_id}>
                            <button
                              type="button"
                              className={`history-item${isSelected ? " is-selected" : ""}`}
                              data-interactive-card="true"
                              onClick={() => selectHistoricalRun(run)}
                            >
                              <div className="history-item-main">
                                <span className="history-goal">{run.goal}</span>
                                <span className="history-meta mono">
                                  {run.run_id}
                                  {when ? ` · ${when}` : ""}
                                </span>
                              </div>
                              <span className={`pill ${statusClass}`}>{run.status}</span>
                            </button>
                          </li>
                        );
                      })}
                    </ul>
                  </section>
                )}

                {/* Single collapsed-by-default disclosure for Agent Graph & Event Log */}
                <div className="details-disclosure">
                  <button
                    type="button"
                    className="details-toggle-btn"
                    aria-expanded={detailsOpen}
                    aria-controls="run-details-region"
                    onClick={() => setDetailsOpen((prev) => !prev)}
                  >
                    <svg
                      width="15"
                      height="15"
                      viewBox="0 0 24 24"
                      fill="none"
                      aria-hidden="true"
                      className={detailsOpen ? "is-rotated" : ""}
                    >
                      <path
                        d="M6 9l6 6 6-6"
                        stroke="currentColor"
                        strokeWidth="2"
                        strokeLinecap="round"
                        strokeLinejoin="round"
                      />
                    </svg>
                    <span>Run details</span>
                    {events.length > 0 && (
                      <span className="pill pill-accent mono">{events.length} events</span>
                    )}
                  </button>

                  <AnimatePresence initial={false}>
                    {detailsOpen && (
                      <motion.div
                        id="run-details-region"
                        className="details-stack"
                        initial={{ opacity: 0, y: isPhone ? 8 : 12 }}
                        animate={{ opacity: 1, y: 0 }}
                        exit={{ opacity: 0 }}
                        transition={{ duration: 0.25, ease: EASE_ARRAY }}
                      >
                        <AgentGraph
                          activeAgent={activeAgent}
                          runStatus={runStatus}
                          getAuthToken={getToken}
                        />
                        <EventLogPanel events={events} />
                        {technicalPdfUrl && (
                          <div className="trace-pdf-row">
                            <a href={technicalPdfUrl} className="trace-pdf-link mono" download>
                              ↓ Download technical trace (PDF)
                            </a>
                          </div>
                        )}
                      </motion.div>
                    )}
                  </AnimatePresence>
                </div>
              </div>
            </Show>
          </main>
        </div>
      </div>
    </MotionConfig>
  );
}
