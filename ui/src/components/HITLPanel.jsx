import React, { useEffect, useState } from "react";
import { StatusBadge } from "./Icons.jsx";

export function HITLPanel({ gate, onDecision, disabled = false }) {
  const [editedAction, setEditedAction] = useState("");
  const [notes, setNotes] = useState("");
  const [error, setError] = useState("");

  useEffect(() => {
    setEditedAction(gate ? gate.proposed_action : "");
    setNotes("");
    setError("");
  }, [gate]);

  if (!gate) {
    return (
      <section className="panel" aria-labelledby="hitl-title">
        <div className="panel-header">
          <div>
            <h2 id="hitl-title">HITL Approval Gate</h2>
            <span className="panel-sub">Before Executor acts</span>
          </div>
          <StatusBadge variant="ok" label="Clear" />
        </div>
        <p className="hitl-empty">
          No action is waiting for human approval. Medium and high-risk actions pause this run here.
        </p>
      </section>
    );
  }

  const handleEdit = () => {
    if (!editedAction.trim()) {
      setError("Edited action cannot be empty.");
      return;
    }
    setError("");
    onDecision({
      gate_id: gate.gate_id,
      decision: "edit",
      edited_action: editedAction.trim(),
      notes: notes.trim() || "Edited before approval",
    });
  };

  return (
    <section className="panel" aria-labelledby="hitl-title">
      <div className="panel-header">
        <div>
          <h2 id="hitl-title">HITL Approval Gate</h2>
          <span className="panel-sub mono">gate {gate.gate_id}</span>
        </div>
        <StatusBadge
          variant={gate.risk_level === "high" ? "high" : "pending"}
          label={`${gate.risk_level.toUpperCase()} Risk`}
        />
      </div>

      <div className="hitl-action-box">
        <span className="field-label">Proposed action</span>
        <div>{gate.proposed_action}</div>
      </div>

      <div>
        <span className="field-label">Agent reasoning</span>
        <blockquote className="reasoning-quote">“{gate.reasoning}”</blockquote>
      </div>

      <div>
        <label className="field-label" htmlFor="hitl-edit-input">
          Edit action (used only for Edit &amp; Approve)
        </label>
        <textarea
          id="hitl-edit-input"
          className="textarea"
          value={editedAction}
          onChange={(e) => setEditedAction(e.target.value)}
        />
      </div>

      <div>
        <label className="field-label" htmlFor="hitl-notes-input">
          Operator notes
        </label>
        <input
          id="hitl-notes-input"
          type="text"
          className="goal-input"
          placeholder="Optional audit note"
          value={notes}
          onChange={(e) => setNotes(e.target.value)}
        />
      </div>

      {error && (
        <p role="alert" className="panel-sub">
          {error}
        </p>
      )}

      <div className="hitl-controls">
        <button
          type="button"
          className="btn btn-primary"
          disabled={disabled}
          onClick={() =>
            onDecision({
              gate_id: gate.gate_id,
              decision: "approve",
              notes: notes.trim() || "Approved by operator",
            })
          }
        >
          Approve
        </button>
        <button
          type="button"
          className="btn"
          disabled={disabled}
          onClick={handleEdit}
        >
          Edit &amp; Approve
        </button>
        <button
          type="button"
          className="btn btn-danger"
          disabled={disabled}
          onClick={() =>
            onDecision({
              gate_id: gate.gate_id,
              decision: "reject",
              notes: notes.trim() || "Rejected by operator",
            })
          }
        >
          Reject
        </button>
      </div>
    </section>
  );
}
