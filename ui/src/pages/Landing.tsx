import { useEffect, useRef, useState } from "react";
import type { Decision, Gate, Run, RunEvent } from "../api/types";
import { ActivityLog } from "../components/ActivityLog";
import { Composer } from "../components/Composer";
import { DecisionPanel } from "../components/DecisionPanel";
import { Answer } from "../components/Results";
import { SignatureLine, type Phase } from "../components/SignatureLine";
import { Button, Icon, Status } from "../components/ui";
import { STATUS } from "../lib/format";

/* Everything shown as product on this page is a labelled sample. It runs in the browser and calls nothing. */

const GOAL = "Move the orders database to the new schema";
const GATE: Gate = {
  gate_id: "sample", run_id: "sample", node_id: "reviewer", upstream_nodes: ["planner", "researcher", "reviewer"],
  risk_level: "high",
  proposed_action: "Apply the schema migration to the production database",
  reasoning: "This changes live data, and there is no automatic way back.",
};

const FEED: [string, string, string][] = [
  ["09:00", "Plan", "Split the goal into 3 steps. One is rated high risk."],
  ["09:01", "Research", "Read the migration guide and the team runbook."],
  ["09:02", "Review", "Proposed one action: apply to production."],
  ["09:02", "Syntra", "Stopped. Waiting for a person."],
];

type Sample = { phase: Phase; decision?: Decision; round: number };

/** The product, working: agent activity on the left, the real approval card on the right. */
function Demo() {
  const [sample, setSample] = useState<Sample>({ phase: "held", round: 0 });
  const timer = useRef<number>();
  useEffect(() => () => window.clearTimeout(timer.current), []);
  const { phase, decision, round } = sample;

  const decide = async (next: Decision) => {
    if (next.decision === "send_back") {
      setSample({ phase: "working", decision: next, round });
      timer.current = window.setTimeout(() => setSample({ phase: "held", decision: next, round: round + 1 }), 1600);
    } else {
      setSample({ phase: next.decision === "reject" ? "rejected" : "done", decision: next, round });
    }
  };
  const reset = () => {
    window.clearTimeout(timer.current);
    setSample({ phase: "held", round: round + 1 });
  };

  const after: [string, string, string][] = !decision
    ? []
    : decision.decision === "send_back"
      ? [["09:04", "You", `Sent back: ${decision.feedback}`], ["09:05", "Review", phase === "working" ? "Redoing the proposal…" : "New proposal is ready."]]
      : decision.decision === "reject"
        ? [["09:04", "You", `Rejected: ${decision.notes}`], ["09:04", "Syntra", "Run ended. Nothing was changed."]]
        : [["09:04", "You", decision.decision === "edit" ? `Approved with your wording: ${decision.edited_action}` : "Approved as written."], ["09:05", "Execute", "Applied the approved action."]];
  const status = { held: "Needs you", working: "Working", done: "Completed", rejected: "Rejected" }[phase];

  return (
    <div className="demo">
      <SignatureLine phase={phase} label="Sample run progress" />
      <div className="window">
        <div className="window-bar">
          <p><span>Sample run</span>{GOAL}</p>
          <p className={`window-status is-${phase}`} role="status">{status}</p>
        </div>
        <div className="window-body">
          <div className="feed">
            <h2>Agent activity</h2>
            <ol>
              {[...FEED, ...after].map(([time, who, what], i) => (
                <li key={`${i}-${what}`} className={who === "You" ? "is-you" : undefined} style={{ animationDelay: `${i < FEED.length ? 300 + i * 260 : 0}ms` }}>
                  <time>{time}</time>
                  <strong>{who}</strong>
                  <span>{what}</span>
                </li>
              ))}
            </ol>
          </div>
          <div className="verdict">
            {phase === "held" && (
              <DecisionPanel
                key={round}
                gate={GATE}
                concerns={["No rollback has been rehearsed yet.", "Orders are being written while this runs."]}
                revision={decision?.decision === "send_back" ? { revision: 1, feedback: decision.feedback } : undefined}
                onDecide={decide}
              />
            )}
            {phase === "working" && (
              <div className="outcome"><p className="outcome-title"><Icon name="spin" size={20} /> Redoing the review</p><p>Your note goes back to the agents. The run will stop here again.</p></div>
            )}
            {(phase === "done" || phase === "rejected") && (
              <div className={`outcome is-${phase}`}>
                <p className="outcome-title"><Icon name={phase === "done" ? "check" : "close"} size={20} /> {phase === "done" ? "Approved by you" : "Rejected by you"}</p>
                <p>{phase === "done" ? "Only the action you approved was carried out, and your decision is in the log." : "The run ended here. Your reason is kept with it."}</p>
                <Button onClick={reset}>Try another answer</Button>
              </div>
            )}
          </div>
        </div>
      </div>
      <p className="demo-note">This is a sample you can use. Nothing is sent or run.</p>
    </div>
  );
}

const AGENTS = [
  { name: "Plan", text: "Splits your goal into steps and rates the risk of each before any work starts.", hands: "a risk-rated plan" },
  { name: "Research", text: "Gathers evidence and keeps the source attached. If live search finds nothing, the run says so.", hands: "findings with sources" },
  { name: "Review", text: "Reads the plan against the evidence and proposes one action, with how risky it is.", hands: "one proposed action" },
  { name: "Execute", text: "Carries out what was approved, in the wording that was approved.", hands: "the result and its record" },
];

const RISKS = [
  { level: "Low", action: "Read the current schema", stops: false },
  { level: "Medium", action: "Change a setting on staging", stops: true },
  { level: "High", action: "Apply the migration to production", stops: true },
];

const ANSWERED: Run = {
  run_id: "sample", goal: GOAL, status: "completed", active_agent: null, risk_level: "high", created_at: "", grounded: true,
  execution: { result_summary: "The migration was applied in two phases." },
  verification: {
    total_claims: 2, verified_claims: 1, flagged_claims: 1,
    checks: [
      { claim: "New columns can be added without locking reads.", verdict: "verified", evidence: "Migration guide", evidence_url: "https://example.com/docs" },
      { claim: "The change finishes in under a minute.", verdict: "unverified" },
    ],
  },
};

const EVENTS: RunEvent[] = [
  ["run_started", "orchestrator", "Goal received"],
  ["message_handoff", "planner", "Plan handed to Research: 3 steps, one high risk"],
  ["tool_call", "researcher", "Searched for the migration guide"],
  ["message_handoff", "reviewer", "Proposed action held for a person"],
  ["state_transition", "orchestrator", "Person approved the action unchanged"],
  ["run_completed", "executor", "Migration applied"],
].map(([event_type, agent, message], i) => ({
  event_id: `s${i}`, seq: i + 1, event_type, agent, message, data: {}, timestamp: `2026-01-01T09:0${i}:00`,
}));

/** Choose where a run stops; the line redraws. */
function Lifecycle() {
  const [gateAfter, setGateAfter] = useState(3);
  return (
    <section className="act" aria-labelledby="life-title">
      <div className="wrap">
        <div className="act-head">
          <h2 id="life-title">From request to result</h2>
          <p>Every run travels the same line. In the workflow editor you choose where it must stop, whatever the risk rating.</p>
        </div>
        <fieldset className="stops">
          <legend>Stop for approval after</legend>
          {["Plan", "Research", "Review"].map((name, i) => (
            <label key={name}>
              <input type="radio" name="stop" checked={gateAfter === i + 1} onChange={() => setGateAfter(i + 1)} />
              {name}
            </label>
          ))}
        </fieldset>
        <SignatureLine gateAfter={gateAfter} label="Workflow with your chosen stop" />
        <dl className="endings">
          {([
            ["completed", "The approved work was carried out."],
            ["rejected", "A person said no, and why."],
            ["degraded", "Something needed was missing, and the run says what."],
            ["stopped_budget", "The run reached its cap on steps or redos."],
            ["failed", "An error ended it. Edit the goal and run it again."],
          ] as [keyof typeof STATUS, string][]).map(([status, text]) => (
            <div key={status}>
              <dt><Status tone={STATUS[status].tone}>{STATUS[status].label}</Status></dt>
              <dd>{text}</dd>
            </div>
          ))}
        </dl>
      </div>
    </section>
  );
}

interface Props { onSubmit: (goal: string) => void; initialGoal?: string; onSignUp: () => void; onSignIn: () => void }

export function Landing({ onSubmit, initialGoal, onSignUp, onSignIn }: Props) {
  return (
    <div className="landing">
      <section className="hero" aria-labelledby="hero-title">
        <div className="wrap">
          <div className="hero-head">
            <h1 id="hero-title">AI agents do the work.<br />Humans make the decisions.</h1>
            <div className="hero-ask">
              <p>Four agents plan, research and review your goal. A risky action waits until you approve it, send it back or turn it down.</p>
              <Composer signedIn={false} compact examples={false} busy={false} error={null} initialGoal={initialGoal} onSubmit={onSubmit} />
            </div>
          </div>
          <Demo />
        </div>
      </section>

      <section className="act paper" aria-labelledby="agents-title">
        <div className="wrap">
          <div className="act-head">
            <h2 id="agents-title">Four agents, one job each</h2>
            <p>Each hands the next a typed message, so you can see exactly what was passed on.</p>
          </div>
          <ol className="stairs">
            {AGENTS.map((agent) => (
              <li key={agent.name}>
                <h3>{agent.name}</h3>
                <p>{agent.text}</p>
                <p className="hands"><span>Hands over</span> {agent.hands}</p>
              </li>
            ))}
          </ol>
        </div>
      </section>

      <section className="act gatewall" aria-labelledby="gate-title">
        <div className="wrap">
          <div className="act-head">
            <h2 id="gate-title">Risk decides what waits</h2>
            <p>By default, low-risk work carries on. Medium and high-risk actions stop, because a wrong one is expensive to undo.</p>
          </div>
          <ul className="risks">
            {RISKS.map((r) => (
              <li key={r.level} className={r.stops ? "stops-here" : "passes"}>
                <p className="risk-level">{r.level} risk</p>
                <p className="risk-action">{r.action}</p>
                <span className="track" aria-hidden="true"><i /></span>
                <p className="risk-result"><Icon name={r.stops ? "hold" : "check"} size={14} /> {r.stops ? "Waits for you" : "Runs on its own"}</p>
              </li>
            ))}
          </ul>
          <ul className="rules">
            <li>A rejection needs a reason.</li>
            <li>A send back carries your note into the redo.</li>
            <li>The time you take to decide is not charged to the run.</li>
          </ul>
        </div>
      </section>

      <Lifecycle />

      <section className="act dark" aria-labelledby="trust-title">
        <div className="wrap trust">
          <div className="act-head">
            <h2 id="trust-title">Nothing happens off the record</h2>
            <p>Every handover, search and decision is written down in order. Claims in an answer are marked when no source matches them, and a finished run can be downloaded as a report.</p>
          </div>
          <div className="ledger">
            <ActivityLog events={EVENTS} runId="sample" />
            <Answer run={ANSWERED} />
          </div>
        </div>
      </section>

      <section className="act finale" aria-labelledby="close-title">
        <div className="wrap">
          <h2 id="close-title">Give the agents the work.<br />Keep the decision.</h2>
          <div className="finale-actions">
            <Button variant="primary" onClick={onSignUp}>Create account</Button>
            <Button variant="quiet" onClick={onSignIn}>Sign in</Button>
          </div>
        </div>
      </section>
    </div>
  );
}
