import { useEffect, useRef, useState } from "react";
import { reducedMotion } from "../lib/motion";
import { Strands, type Link } from "./Strands";
import { Button, Icon } from "./ui";

/** 0 request · 1 plan · 2 research · 3 review · 4 waiting for a person · 5 execute · 6 finished */
type Stage = 0 | 1 | 2 | 3 | 4 | 5 | 6;
const HOLD: Record<number, number> = { 0: 900, 1: 2200, 2: 2400, 3: 2200, 5: 2400 };

interface AgentCopy { id: string; name: string; at: Stage; before: string; during: string; after: string }
const AGENTS: AgentCopy[] = [
  { id: "plan", name: "Planning agent", at: 1, before: "Waits for your request", during: "Splitting the goal into steps", after: "3 steps, one rated high risk" },
  { id: "research", name: "Research agent", at: 2, before: "Waits for the plan", during: "Reading the migration guide", after: "2 sources kept with the findings" },
  { id: "review", name: "Review agent", at: 3, before: "Waits for the evidence", during: "Weighing the plan against it", after: "One action proposed" },
  { id: "execute", name: "Execution agent", at: 5, before: "Waits for your decision", during: "Working on the approved action", after: "Result ready, as approved" },
];

export const STAGE_WORDS: Record<Stage, string> = {
  0: "Request received", 1: "Planning", 2: "Researching", 3: "Reviewing", 4: "Waiting for you", 5: "Executing", 6: "Finished",
};

interface Props { paused: boolean; onStage: (stage: string) => void }

/**
 * The hero: a sample run that moves by itself until it reaches a consequential action, then really waits.
 * Runs in the browser only and calls nothing.
 */
export function LivingWorkflow({ paused, onStage }: Props) {
  const [stage, setStage] = useState<Stage>(() => (reducedMotion() ? 4 : 0));
  const [revised, setRevised] = useState(false);
  const gate = useRef<HTMLLIElement>(null);

  useEffect(() => onStage(STAGE_WORDS[stage]), [stage, onStage]);
  useEffect(() => {
    if (paused || !(stage in HOLD)) return;
    const timer = window.setTimeout(() => setStage((s) => (s + 1) as Stage), HOLD[stage]);
    return () => window.clearTimeout(timer);
  }, [stage, paused]);

  const answer = (next: Stage) => {
    setStage(next);
    gate.current?.focus({ preventScroll: true }); // the pressed button is about to go
  };
  const lit = (from: string, to: string, at: Stage): Link => ({
    from, to, state: stage < at ? "idle" : to === "gate" && stage === 4 ? "held" : "lit",
  });

  const agent = (a: AgentCopy) => {
    const redo = a.id === "review" && revised;
    const state = stage < a.at ? "queued" : stage === a.at ? "working" : "done";
    return (
      <li key={a.id} className={`node node-${a.id} is-${state}`}>
        <i className="node-edge" data-port={a.id} aria-hidden="true" />
        <span className="node-port"><Icon name={state === "done" ? "check" : state === "working" ? "spin" : "dot"} size={13} /></span>
        <span className="node-name">{a.name}</span>
        <span className="node-status">{state === "queued" ? "Queued" : state === "working" ? "Working" : "Done"}</span>
        <span className="node-does">
          {state === "queued" ? a.before : state === "working" ? (redo ? "Redoing the proposal with your note" : a.during) : redo ? "New proposal, rollback rehearsed" : a.after}
        </span>
        <span className="node-progress" aria-hidden="true"><i style={{ transitionDuration: state === "working" ? `${HOLD[a.at] - 150}ms` : "300ms" }} /></span>
      </li>
    );
  };

  return (
    <div className="living" role="group" aria-label="Sample run you can use">
      <Strands
        flowing={stage !== 4}
        links={[lit("request", "plan", 1), lit("plan", "research", 2), lit("research", "review", 3), lit("review", "gate", 4), lit("gate-out", "execute", 5)]}
      />
      <ol className="living-nodes">
        <li className="node node-request is-done">
          <i className="node-edge" data-port="request" aria-hidden="true" />
          <span className="node-port"><Icon name="arrow" size={13} /></span>
          <span className="node-name">Your request</span>
          <span className="node-status">Received</span>
          <span className="node-does">Move the orders database to the new schema</span>
        </li>
        {AGENTS.slice(0, 3).map(agent)}
        <li ref={gate} tabIndex={-1} className={`node node-gate ${stage === 4 ? "is-held" : stage > 4 ? "is-decided" : "is-queued"}`}>
          <i className="node-edge" data-port="gate" aria-hidden="true" />
          <i className="node-edge is-out" data-port="gate-out" aria-hidden="true" />
          <span className="node-port"><Icon name={stage > 4 ? "check" : "hold"} size={18} /></span>
          <span className="node-name">Human approval</span>
          <span className="node-status" role="status">{stage === 4 ? "Waiting for you" : stage > 4 ? "Approved by you" : "Ready"}</span>
          {stage === 4 ? (
            <div className="gate-ask">
              <p className="gate-action">{revised ? "Rehearse the rollback, then apply the migration" : "Apply the schema migration to production"}</p>
              <p className="gate-why"><strong>Why it paused:</strong> {revised ? "It still changes live data. Your note has been worked in." : "It changes live data, and no rollback has been rehearsed."}</p>
              <div className="gate-answers">
                <Button variant="primary" onClick={() => answer(5)}><Icon name="check" size={14} /> Approve</Button>
                {!revised && <Button onClick={() => { setRevised(true); answer(3); }}>Send back: rehearse rollback</Button>}
              </div>
            </div>
          ) : stage > 4 ? (
            <div className="gate-ask">
              <p className="gate-action">{revised ? "Rehearse the rollback, then apply the migration" : "Apply the schema migration to production"}</p>
              <p className="gate-why">Your decision is kept with the run.</p>
              {stage === 6 && <div className="gate-answers"><Button onClick={() => { setRevised(false); answer(0); }}>Run the sample again</Button></div>}
            </div>
          ) : (
            <p className="gate-why">{revised ? "Your note went back to the review agent. The run stops here again." : "Consequential actions stop here until a person decides."}</p>
          )}
        </li>
        {agent(AGENTS[3])}
      </ol>
    </div>
  );
}
