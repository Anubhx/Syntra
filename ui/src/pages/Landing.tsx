import { useCallback, useEffect, useRef, useState } from "react";
import type { Decision, Gate } from "../api/types";
import { Ambient } from "../components/Ambient";
import { Composer } from "../components/Composer";
import { DecisionPanel } from "../components/DecisionPanel";
import { LivingWorkflow } from "../components/LivingWorkflow";
import { Strands } from "../components/Strands";
import { Button, Icon } from "../components/ui";

/* Product shown on this page is a labelled sample. It runs in the browser and calls nothing. */

const jumpTo = (id: string) => {
  const target = document.getElementById(id);
  target?.scrollIntoView({ behavior: "auto", block: "start" });
  target?.focus({ preventScroll: true });
};

const CHAPTERS = [
  {
    id: "c-plan", name: "Planning", text: "Breaks your goal into steps and rates the risk of each one before any work starts.",
    made: "Plan", lines: [["Low", "Read the current schema"], ["Low", "Rehearse on staging"], ["High", "Apply to production"]],
  },
  {
    id: "c-research", name: "Research", text: "Gathers evidence and keeps the source attached. If live search finds nothing, the run says so.",
    made: "Findings", lines: [["Source", "Migration guide"], ["Source", "Team runbook"], ["Open", "How long does the backfill take?"]],
  },
  {
    id: "c-review", name: "Review", text: "Reads the plan against the evidence and proposes one action, with how risky it is.",
    made: "Proposal", lines: [["Action", "Apply the schema migration"], ["Risk", "High"], ["Concern", "No rollback rehearsed"]],
  },
  {
    id: "c-execute", name: "Execution", text: "Works only on what was approved, in the wording that was approved, and writes up the result.",
    made: "Result", lines: [["Result", "Cutover steps, in two phases"], ["Kept", "Decision, time and reason"]],
  },
];

/** Four agents along one line. The line fills as each agent comes into view. */
function Agents() {
  const [reached, setReached] = useState(0);
  const list = useRef<HTMLOListElement>(null);
  useEffect(() => {
    if (!("IntersectionObserver" in window) || !list.current) return;
    const steps = [...list.current.children];
    // The area reaches far above the screen, so a jump past a step still lights it.
    const seen = new IntersectionObserver(
      (entries) => entries.forEach((e) => e.isIntersecting && setReached((n) => Math.max(n, steps.indexOf(e.target)))),
      { rootMargin: "100000px 0px -35% 0px" }
    );
    steps.forEach((step) => seen.observe(step));
    return () => seen.disconnect();
  }, []);

  return (
    <section className="chapter" id="how" tabIndex={-1} aria-labelledby="how-title">
      <div className="wide">
        <h2 id="how-title">Four agents.<br />One <em>unbroken</em> line of work.</h2>
        <p className="intro">Each agent has one job and hands the next a typed message, so you can always see what was passed on.</p>
        <div className="river">
          <Strands links={CHAPTERS.slice(1).map((c, i) => ({ from: CHAPTERS[i].id, to: c.id, state: reached > i ? "lit" : "idle" }))} />
          <ol ref={list}>
            {CHAPTERS.map((c, i) => (
              <li key={c.id} className={reached >= i ? "is-reached" : undefined}>
                <span className="river-port" data-port={c.id} aria-hidden="true" />
                <div className="river-text"><h3>{c.name}</h3><p>{c.text}</p></div>
                <div className="made">
                  <p className="made-title">{c.made}, from a sample run</p>
                  <dl>{c.lines.map(([k, v]) => <div key={v}><dt>{k}</dt><dd>{v}</dd></div>)}</dl>
                </div>
              </li>
            ))}
          </ol>
        </div>
      </div>
    </section>
  );
}

const GATE: Gate = {
  gate_id: "sample", run_id: "sample", node_id: "reviewer", upstream_nodes: ["planner", "researcher", "reviewer"], risk_level: "high",
  proposed_action: "Apply the schema migration to the production database",
  reasoning: "This changes live data, and there is no automatic way back.",
};
const BRANCHES = [
  { id: "b-go", on: ["approve", "edit"], name: "Execution goes ahead", text: "Only the action you approved, in your wording if you changed it." },
  { id: "b-back", on: ["send_back"], name: "Back to the agents", text: "Your note goes with it. The run returns to this point." },
  { id: "b-end", on: ["reject"], name: "The run ends", text: "Nothing is executed. Your reason is kept." },
];

/** The app's real approval card, with the three ways the line can continue. */
function Control() {
  const [decision, setDecision] = useState<Decision | null>(null);
  const [round, setRound] = useState(0);
  const result = useRef<HTMLParagraphElement>(null);
  const chosen = BRANCHES.find((b) => decision && b.on.includes(decision.decision));
  useEffect(() => { if (decision) result.current?.focus(); }, [decision]);

  return (
    <section className="chapter control" id="control" tabIndex={-1} aria-labelledby="control-title">
      <div className="wide">
        <div className="control-head">
          <h2 id="control-title">The line stops.<br />You <em>decide.</em></h2>
          <p className="intro">Low-risk steps run on their own. By default, medium and high-risk actions wait here for as long as you need. This is the approval card from the app: try it.</p>
        </div>
        <div className="fork">
          <Strands flowing={decision !== null} links={BRANCHES.map((b) => ({ from: "fork", to: b.id, state: b === chosen ? "lit" : "idle" }))} />
          <div className="fork-panel">
            <p className="sample-tag">Sample. Nothing is sent or run.</p>
            {decision && chosen ? (
              <div className="answered">
                <p ref={result} tabIndex={-1} className="answered-title"><Icon name={decision.decision === "reject" ? "close" : "check"} size={18} /> {chosen.name}</p>
                <p>{decision.decision === "send_back" ? `Your note: “${decision.feedback}”` : decision.decision === "reject" ? `Your reason: “${decision.notes}”` : decision.decision === "edit" ? `Approved as: “${decision.edited_action}”` : "Approved as written."}</p>
                <Button onClick={() => { setDecision(null); setRound(round + 1); }}>Try another answer</Button>
              </div>
            ) : (
              <DecisionPanel key={round} gate={GATE} concerns={["No rollback has been rehearsed.", "Orders are being written while this runs."]} onDecide={async (d) => setDecision(d)} />
            )}
            <span className="fork-port" data-port="fork" aria-hidden="true" />
          </div>
          <ul className="branches">
            {BRANCHES.map((b) => (
              <li key={b.id} className={b === chosen ? "is-chosen" : undefined}>
                <span className="branch-port" data-port={b.id} aria-hidden="true" />
                <strong>{b.name}</strong>
                <span>{b.text}</span>
              </li>
            ))}
          </ul>
        </div>
      </div>
    </section>
  );
}

/* Minutes into a sample run that starts at 09:00. */
const LANES = [
  { who: "Planning", from: 0, to: 2, log: [["09:00", "Goal received"], ["09:01", "Goal split into 3 steps"], ["09:02", "Plan handed to Research. One step is high risk"]] },
  { who: "Research", from: 2, to: 6, log: [["09:02", "Searched for the migration guide"], ["09:04", "Read the team runbook"], ["09:06", "Findings handed to Review with 2 sources"]] },
  { who: "Review", from: 6, to: 8, log: [["09:06", "Compared the plan with the findings"], ["09:08", "Proposed one action, rated high risk"]] },
  { who: "You", from: 8, to: 17, log: [["09:08", "The run paused and waited for a person"], ["09:17", "Approved, with the action unchanged"]] },
  { who: "Execution", from: 17, to: 20, log: [["09:17", "Received the approved action"], ["09:20", "Result written. Run finished"]] },
];

function Transparency() {
  const [lane, setLane] = useState(3);
  const open = LANES[lane];
  return (
    <section className="chapter" id="transparency" tabIndex={-1} aria-labelledby="trace-title">
      <div className="wide">
        <h2 id="trace-title">See who did <em>what,</em><br />and for how long.</h2>
        <p className="intro">Every search, handover and decision is recorded in order. Pick a row in this sample run.</p>
        <div className="trace">
          <div className="lanes" role="group" aria-label="Sample run, 09:00 to 09:20">
            {LANES.map((l, i) => (
              <button key={l.who} type="button" className={`lane${l.who === "You" ? " is-you" : ""}`} aria-pressed={i === lane} onClick={() => setLane(i)}>
                <span className="lane-who">{l.who}</span>
                <span className="lane-track" aria-hidden="true"><i style={{ left: `${l.from * 5}%`, width: `${(l.to - l.from) * 5}%` }} /></span>
                <span className="lane-time">{l.to - l.from} min</span>
              </button>
            ))}
          </div>
          <div className="trace-log" aria-live="polite">
            <h3>{open.who}</h3>
            <ol>{open.log.map(([time, text]) => <li key={text}><time>{time}</time><span>{text}</span></li>)}</ol>
          </div>
        </div>
      </div>
    </section>
  );
}

interface Props { onSubmit: (goal: string) => void; initialGoal?: string; signedIn: boolean; onStart: () => void }

export function Landing({ onSubmit, initialGoal, signedIn, onStart }: Props) {
  const [paused, setPaused] = useState(false);
  const [stage, setStage] = useState("");
  const follow = useCallback((s: string) => setStage(s), []);

  return (
    <div className="landing" data-motion={paused ? "off" : "on"}>
      <section className="hero" aria-labelledby="hero-title">
        <Ambient paused={paused} />
        <div className="wide hero-grid">
          <div className="hero-text">
            <p className={`pulse${stage === "Waiting for you" ? " is-held" : ""}`}><i aria-hidden="true" />Sample run: {stage.toLowerCase()}</p>
            <h1 id="hero-title"><span>Let intelligence flow.</span> <span>Keep control <em>human.</em></span></h1>
            <p className="intro">Four specialised agents plan, research and review your goals. Every consequential action pauses for your approval.</p>
            <div className="hero-actions">
              <Button variant="primary" onClick={onStart}>Start building</Button>
              <Button variant="quiet" onClick={() => jumpTo("how")}>See how it works</Button>
            </div>
            <button type="button" className="motion-toggle" aria-pressed={paused} onClick={() => setPaused(!paused)}>
              <Icon name={paused ? "play" : "hold"} size={13} /> {paused ? "Play motion" : "Pause motion"}
            </button>
          </div>
          <LivingWorkflow paused={paused} onStage={follow} />
        </div>
      </section>

      <Agents />
      <Control />
      <Transparency />

      <section className="chapter" aria-labelledby="trust-title">
        <div className="wide trust">
          <h2 id="trust-title">When someone asks who <em>allowed</em> this, you have the answer.</h2>
          <div className="receipt">
            <p className="sample-tag">Sample run record</p>
            <dl>
            <div><dt>Asked for</dt><dd>Move the orders database to the new schema</dd></div>
            <div><dt>Agents proposed</dt><dd>Apply the schema migration to production</dd></div>
            <div className="is-you"><dt>You approved</dt><dd>The same action, unchanged, at 09:17</dd></div>
            <div><dt>Agents worked on</dt><dd>That action and nothing else</dd></div>
            <div><dt>Claims checked</dt><dd>1 of 2 matched a source. The other is marked for you to verify.</dd></div>
            </dl>
          </div>
          <p className="trust-note">A finished run can be downloaded as a report, with the decision in it.</p>
        </div>
      </section>

      <section className="chapter finale" id="start" aria-labelledby="start-title">
        <Ambient paused={paused} focus={[0, -0.1]} />
        <div className="wide">
          <h2 id="start-title">Intelligence in motion.<br />Humans in <em>control.</em></h2>
          <Composer signedIn={signedIn} examples={false} busy={false} error={null} initialGoal={initialGoal} onSubmit={onSubmit} />
          {!signedIn && <p className="finale-or">New here? <button type="button" className="link-button" onClick={onStart}>Create an account</button></p>}
        </div>
      </section>
    </div>
  );
}
