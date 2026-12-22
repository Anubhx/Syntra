import type { DecisionRecord } from "../api/types";
import { formatWhen } from "../lib/format";

const SAID: Record<DecisionRecord["decision"], string> = {
  approve: "Approved", edit: "Approved with changes", reject: "Rejected", send_back: "Sent back", auto_pass: "Passed by policy",
};

function who(d: DecisionRecord, userId?: string | null) {
  if (d.identity === "policy" || d.decision === "auto_pass") return "Approval policy, no person involved";
  const name = d.decided_by_email ?? d.decided_by;
  if (d.identity !== "verified_session") return `“${name}” (recorded before identity was verified)`;
  return d.decided_by === userId ? `You (${name})` : name;
}

/** The approval record, as the server keeps it. */
export function DecisionLog({ decisions, userId }: { decisions: DecisionRecord[]; userId?: string | null }) {
  if (!decisions.length) return null;
  return (
    <section className="panel" aria-labelledby="decisions-title">
      <h2 id="decisions-title">Approval record</h2>
      <ol className="findings">
        {decisions.map((d) => (
          <li key={d.gate_id}>
            <h3>{SAID[d.decision]}: {d.edited_action || d.context.proposed_action}</h3>
            {d.notes && <p>{d.notes}</p>}
            <p className="source"><span>{who(d, userId)}</span><time dateTime={d.decided_at}>{formatWhen(d.decided_at)}</time></p>
          </li>
        ))}
      </ol>
      <p className="hint">Who decided comes from the signed-in session. Records can't be edited or removed in Syntra.</p>
    </section>
  );
}
