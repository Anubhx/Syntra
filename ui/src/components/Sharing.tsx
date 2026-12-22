import { useCallback, useEffect, useState, type FormEvent } from "react";
import type { Api } from "../api/client";
import type { Member, Workflow } from "../api/types";
import { Button, Icon, Notice } from "./ui";

interface Props { api: Api; workflow: Workflow; userId: string; onLeft: () => void }

/** Who can see or change a workflow. The server enforces all of this; the page only reflects it. */
export function Sharing({ api, workflow, userId, onLeft }: Props) {
  const id = workflow.workflow_id;
  const owner = workflow.role === "owner";
  const [members, setMembers] = useState<Member[]>([]);
  const [who, setWho] = useState("");
  const [role, setRole] = useState<Member["role"]>("viewer");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const load = useCallback(() => api.listMembers(id).then(setMembers, (e: Error) => setError(e.message)), [api, id]);
  useEffect(() => { load(); }, [load]);

  const act = async (work: () => Promise<unknown>) => {
    setBusy(true);
    setError(null);
    try {
      await work();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  };
  const add = (e: FormEvent) => {
    e.preventDefault();
    const user = who.trim();
    if (!/^[A-Za-z0-9_-]{3,64}$/.test(user)) {
      setError("Enter the person's Syntra ID. It starts with user_ and is shown on their Workflow page.");
      document.getElementById("share-id")?.focus();
      return;
    }
    act(async () => { setMembers(await api.setMember(id, { user_id: user, role })); setWho(""); });
  };

  return (
    <section className="panel" aria-labelledby="share-title">
      <h2 id="share-title" tabIndex={-1}>Access</h2>
      <p className="hint">Your Syntra ID is <code>{userId}</code>. Give it to someone who wants to share a workflow with you.</p>
      <ul className="rows">
        <li><span><strong>{owner ? "You" : workflow.owner}</strong></span><span>Owner</span></li>
        {members.map((m) => (
          <li key={m.user_id}>
            <span><strong>{m.user_id === userId ? "You" : m.user_id}</strong></span>
            <span>{m.role === "editor" ? "Can edit" : "Can view"}</span>
            {(owner || m.user_id === userId) && (
              <Button variant="quiet" disabled={busy} aria-label={m.user_id === userId ? "Leave this workflow" : `Remove ${m.user_id}`}
                onClick={() => act(async () => {
                  await api.removeMember(id, m.user_id);
                  if (m.user_id === userId) onLeft();
                  else { await load(); document.getElementById("share-title")?.focus(); }
                })}>
                <Icon name="close" size={14} />
              </Button>
            )}
          </li>
        ))}
      </ul>
      {error && <div id="share-error"><Notice title={error} /></div>}
      {owner && (
        <form className="inline-form" onSubmit={add} noValidate>
          <label className="field-row">Syntra ID
            <input id="share-id" value={who} onChange={(e) => setWho(e.target.value)} placeholder="user_..." autoComplete="off" aria-invalid={Boolean(error)} aria-describedby={error ? "share-error" : undefined} />
          </label>
          <label className="field-row">Access
            <select value={role} onChange={(e) => setRole(e.target.value as Member["role"])}>
              <option value="viewer">Can view</option>
              <option value="editor">Can edit</option>
            </select>
          </label>
          <Button type="submit" busy={busy}>Give access</Button>
        </form>
      )}
      {owner && <p className="hint">Editors can remove approval stops from this workflow. Risky actions still stop by policy, and only the person who started a run can approve it.</p>}
    </section>
  );
}
