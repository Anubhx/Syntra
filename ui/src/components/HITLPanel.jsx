import React, { useEffect, useState } from "react";
import { motion } from "framer-motion";
import { SolarIcon, StatusBadge } from "./Icons.jsx";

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
      <motion.section
        className="card col-span-4"
        aria-labelledby="hitl-title"
        initial={{ opacity: 0, y: 12 }}
        animate={{ opacity: 1, y: 0 }}
        transition={{ duration: 0.32, ease: [0.22, 1, 0.36, 1], delay: 0.1 }}
      >
        <div className="card-header">
          <div className="card-title-group">
            <div className="card-icon">
              <SolarIcon name="shield-user-bold-duotone" size={20} />
            </div>
            <div>
              <h2 id="hitl-title">HITL Approval Gate</h2>
              <span className="card-sub">Before Executor acts</span>
            </div>
          </div>
          <StatusBadge variant="ok" label="Clear" />
        </div>

        <div className="empty-state">
          <div className="empty-state-icon">
            <SolarIcon name="shield-check-bold-duotone" size={24} />
          </div>
          <h3>No action awaiting approval</h3>
          <p>
            Low-risk plans auto-pass with an audit log entry. Medium and
            high-risk actions pause here for operator review.
          </p>
        </div>
      </motion.section>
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
    <motion.section
      className="card hitl-card-active col-span-4"
      aria-labelledby="hitl-title"
      initial={{ opacity: 0, y: 12 }}
      animate={{ opacity: 1, y: 0 }}
      transition={{ duration: 0.28, ease: [0.22, 1, 0.36, 1] }}
    >
      <div className="card-header">
        <div className="card-title-group">
          <div className="card-icon" style={{ background: "var(--status-warn-bg)", color: "var(--status-warn-ink)", borderColor: "var(--status-warn-border)" }}>
            <SolarIcon name="shield-warning-bold-duotone" size={20} />
          </div>
          <div>
            <h2 id="hitl-title">HITL Approval Gate</h2>
            <span className="card-sub mono">gate {gate.gate_id}</span>
          </div>
        </div>
        <StatusBadge
          variant={gate.risk_level === "high" ? "high" : "warn"}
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
          className="goal-input goal-input-plain"
          placeholder="Optional audit note"
          value={notes}
          onChange={(e) => setNotes(e.target.value)}
        />
      </div>

      {error && (
        <p role="alert" className="card-sub" style={{ color: "var(--status-high-ink)" }}>
          {error}
        </p>
      )}

      <div className="hitl-controls">
        <motion.button
          whileTap={{ scale: 0.97 }}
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
          <SolarIcon name="check-circle-linear" size={16} />
          <span>Approve</span>
        </motion.button>
        <motion.button
          whileTap={{ scale: 0.97 }}
          type="button"
          className="btn"
          disabled={disabled}
          onClick={handleEdit}
        >
          <SolarIcon name="pen-new-square-linear" size={16} />
          <span>Edit &amp; Approve</span>
        </motion.button>
        <motion.button
          whileTap={{ scale: 0.97 }}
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
          <SolarIcon name="close-circle-linear" size={16} />
          <span>Reject</span>
        </motion.button>
      </div>
    </motion.section>
  );
}
