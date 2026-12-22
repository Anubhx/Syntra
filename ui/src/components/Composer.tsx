import { useState, type FormEvent, type KeyboardEvent } from "react";
import { Button, Icon, Notice } from "./ui";

const EXAMPLES = [
  "List junior UI/UX designer openings in Bengaluru with apply links",
  "Compare free-tier rate limit strategies for the Gemini API",
  "Plan a zero-downtime database migration with rollback checkpoints",
];

interface Props {
  signedIn: boolean;
  busy: boolean;
  error: string | null;
  initialGoal?: string;
  examples?: boolean;
  compact?: boolean;
  onSubmit: (goal: string) => void;
}

export function Composer({ signedIn, busy, error, initialGoal = "", examples = true, compact, onSubmit }: Props) {
  const [goal, setGoal] = useState(initialGoal);
  const [invalid, setInvalid] = useState<string | null>(null);

  const submit = (e?: FormEvent) => {
    e?.preventDefault();
    if (busy) return;
    if (goal.trim().length < 3) {
      setInvalid("Describe the goal in at least 3 characters.");
      document.getElementById("goal")?.focus();
      return;
    }
    setInvalid(null);
    onSubmit(goal.trim());
  };

  const onKeyDown = (e: KeyboardEvent) => {
    if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) submit();
  };

  return (
    <div className="composer-wrap">
      <form className="composer" onSubmit={submit} noValidate>
        <label htmlFor="goal">What should the agents do?</label>
        <textarea
          id="goal"
          rows={compact ? 1 : 3}
          required
          maxLength={2000}
          value={goal}
          placeholder="Describe the outcome you want"
          aria-invalid={Boolean(invalid)}
          aria-describedby="goal-help"
          onChange={(e) => setGoal(e.target.value)}
          onKeyDown={onKeyDown}
        />
        <div className="composer-foot">
          <span id="goal-help" className="hint" aria-live="polite">
            {invalid ?? (busy ? "Starting the agents. This can take up to a minute." : goal.length >= 1800 ? `${goal.length} of 2000 characters` : "Ctrl or ⌘ + Enter to run")}
          </span>
          <Button type="submit" variant="primary" busy={busy}>
            {signedIn ? "Start run" : "Sign in and run"} {!busy && <Icon name="arrow" size={14} />}
          </Button>
        </div>
      </form>
      {error && <Notice title="The run didn't start">{error}</Notice>}
      {examples && <div className="examples">
        <span className="hint">Or start from an example</span>
        <ul>
          {EXAMPLES.map((text) => (
            <li key={text}>
              <button type="button" className="example" onClick={() => { setGoal(text); setInvalid(null); document.getElementById("goal")?.focus(); }}>
                {text}
              </button>
            </li>
          ))}
        </ul>
      </div>}
    </div>
  );
}
