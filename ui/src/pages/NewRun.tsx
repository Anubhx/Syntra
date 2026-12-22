import { useState } from "react";
import type { Run, Workflow } from "../api/types";
import { Composer } from "../components/Composer";
import { plainMessage } from "../lib/format";

interface Props { busy: boolean; error: string | null; initialGoal?: string; onSubmit: (goal: string, workflowId?: string) => void; waiting: Run[]; workflows: Workflow[] }

export function NewRun({ waiting, workflows, onSubmit, ...composer }: Props) {
  const [chosen, setChosen] = useState("");
  const newest = [...waiting].reverse().slice(0, 3);
  return (
    <div className="page page-narrow ask">
      <h1 tabIndex={-1}>What needs <em>doing?</em></h1>
      <p className="lead">Say what you want done. You'll be asked before anything risky happens.</p>
      {newest.length > 0 && (
        <section className="waiting" aria-labelledby="waiting-title">
          <h2 id="waiting-title">{waiting.length === 1 ? "1 run is waiting for you" : `${waiting.length} runs are waiting for you`}</h2>
          <ul>
            {newest.map((r) => (
              <li key={r.run_id}><a href={`#/runs/${r.run_id}`}>{plainMessage(r.goal).slice(0, 90)}</a></li>
            ))}
          </ul>
        </section>
      )}
      {workflows.length > 1 && (
        <label className="field-row">Workflow
          <select value={chosen} onChange={(e) => setChosen(e.target.value)}>
            {workflows.map((w) => <option key={w.workflow_id} value={w.role === "owner" ? "" : w.workflow_id}>{w.role === "owner" ? "Mine" : `Shared by ${w.owner}`}</option>)}
          </select>
        </label>
      )}
      <Composer signedIn {...composer} onSubmit={(goal) => onSubmit(goal, chosen || undefined)} />
    </div>
  );
}
