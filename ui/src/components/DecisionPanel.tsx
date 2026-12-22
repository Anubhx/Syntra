import { useEffect, useRef, useState, type FormEvent } from "react";
import type { Decision, Gate } from "../api/types";
import { AGENTS, humanize } from "../lib/format";
import { orderNodes } from "../lib/flow";
import type { Flow } from "../api/types";
import { Button, Icon, Notice } from "./ui";

type Mode = "edit" | "send_back" | "reject" | null;

interface Props {
  gate: Gate;
  flow?: Flow | null;
  concerns?: string[];
  revision?: { revision: number; feedback: string };
  onDecide: (decision: Decision) => Promise<void>;
}

/** Render with key={gate.gate_id} so typed text survives polling but resets for a new gate. */
export function DecisionPanel({ gate, flow, concerns = [], revision, onDecide }: Props) {
  const [mode, setMode] = useState<Mode>(null);
  const [text, setText] = useState("");
  const [rerunFrom, setRerunFrom] = useState(gate.node_id ?? "");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const actions = useRef<HTMLDivElement>(null);
  const opener = useRef<Mode>(null);

  // Closing a form puts focus back on the button that opened it.
  useEffect(() => {
    if (mode === null && opener.current) {
      actions.current?.querySelector<HTMLElement>(`[data-mode="${opener.current}"]`)?.focus();
      opener.current = null;
    }
  }, [mode]);
  const nodes = orderNodes(flow);
  const at = nodes.findIndex((n) => (gate.node_id ? n.id === gate.node_id : n.agent_type === "reviewer"));
  const next = at >= 0 && nodes[at + 1] ? AGENTS[nodes[at + 1].agent_type].label : null;

  const submit = async (decision: Decision) => {
    setBusy(true);
    setError(null);
    try {
      await onDecide(decision);
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  const open = (next: Mode) => {
    if (next) opener.current = next;
    setMode(next);
    setError(null);
    setText(next === "edit" ? gate.proposed_action : "");
  };

  const confirm = (e: FormEvent) => {
    e.preventDefault();
    const value = text.trim();
    if (!value) {
      setError(
        mode === "edit" ? "The action can't be empty." : mode === "reject" ? "Give a reason for the record." : "Say what should change."
      );
      document.getElementById("decision-text")?.focus();
      return;
    }
    if (mode === "edit") submit({ decision: "edit", edited_action: value, notes: "Edited before approval" });
    if (mode === "reject") submit({ decision: "reject", notes: value });
    if (mode === "send_back") submit({ decision: "send_back", feedback: value, rerun_from: rerunFrom || undefined });
  };

  const FORM = {
    edit: { label: "Action to approve", button: "Approve edited action" },
    send_back: { label: "What should change?", button: "Send back" },
    reject: { label: "Why are you rejecting this?", button: "Reject run" },
  } as const;

  return (
    <section className="decision" aria-labelledby="decision-title">
      <header>
        <h2 id="decision-title">
          <Icon name="hold" /> {gate.manual_checkpoint ? "Checkpoint: approval needed" : "Approval needed"}
        </h2>
        <span className={`risk risk-${gate.risk_level}`}>{humanize(gate.risk_level)} risk</span>
      </header>

      {revision && (
        <p className="revised" role="status">
          <strong>Revision {revision.revision}.</strong> Redone after your feedback: “{revision.feedback}”
        </p>
      )}

      <p className="decision-label">Proposed action</p>
      <p className="decision-action">{gate.proposed_action}</p>
      <p className="decision-why"><span>Why it stopped:</span> {gate.reasoning}</p>
      {concerns.length > 0 && (
        <ul className="concerns" aria-label="Concerns">
          {concerns.map((c, i) => <li key={i}>{c}</li>)}
        </ul>
      )}

      {error && <div id="decision-error"><Notice title={error} /></div>}

      {mode === null ? (
        <>
        <p id="consequence" className="consequence">
          Approve and {next ? `the ${next} step goes ahead with this` : "the run goes ahead with this"}. Reject and the run ends without doing it.
        </p>
        <div className="decision-actions" ref={actions}>
          <Button variant="primary" aria-describedby="consequence" busy={busy} onClick={() => submit({ decision: "approve", notes: "Approved by operator" })}>
            <Icon name="check" size={14} /> Approve
          </Button>
          <Button data-mode="edit" disabled={busy} onClick={() => open("edit")}>Edit first</Button>
          <Button data-mode="send_back" disabled={busy} onClick={() => open("send_back")}>Send back</Button>
          <Button data-mode="reject" variant="danger" disabled={busy} onClick={() => open("reject")}>Reject</Button>
        </div>
        </>
      ) : (
        <form className="decision-form" onSubmit={confirm} onKeyDown={(e) => e.key === "Escape" && !busy && open(null)} noValidate>
          <label htmlFor="decision-text">{FORM[mode].label}</label>
          <textarea id="decision-text" rows={3} autoFocus required aria-invalid={Boolean(error)} aria-describedby={error ? "decision-error" : undefined} value={text} onChange={(e) => setText(e.target.value)} />
          {mode === "send_back" && (gate.upstream_nodes?.length ?? 0) > 0 && (
            <label className="field-row">
              Redo from
              <select value={rerunFrom} onChange={(e) => setRerunFrom(e.target.value)}>
                {gate.upstream_nodes!.map((id) => {
                  const node = nodes.find((n) => n.id === id);
                  return <option key={id} value={id}>{node ? AGENTS[node.agent_type].label : id}</option>;
                })}
              </select>
            </label>
          )}
          <div className="decision-actions">
            <Button type="submit" variant={mode === "reject" ? "danger" : "primary"} busy={busy}>{FORM[mode].button}</Button>
            <Button variant="quiet" disabled={busy} onClick={() => open(null)}>Cancel</Button>
          </div>
        </form>
      )}
    </section>
  );
}
