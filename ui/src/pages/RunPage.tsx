import { useEffect, useState } from "react";
import type { Api } from "../api/client";
import { ApiError } from "../api/client";
import type { Decision } from "../api/types";
import { ActivityLog } from "../components/ActivityLog";
import { DecisionLog } from "../components/DecisionLog";
import { DecisionPanel } from "../components/DecisionPanel";
import { GateRail } from "../components/GateRail";
import { Answer, Evidence } from "../components/Results";
import { Button, Icon, Notice, Skeleton, Status } from "../components/ui";
import { usePoll } from "../hooks/usePoll";
import { AGENTS, formatWhen, isLive, plainMessage, runStatus } from "../lib/format";

interface Props { api: Api; runId: string; userId?: string | null; onChanged: () => void; onReuse: (goal: string) => void }

/** The goal is the heading, but a long one must not push the decision off screen. */
function Goal({ text }: { text: string }) {
  const [open, setOpen] = useState(false);
  const long = text.length > 140;
  return (
    <>
      <h1 tabIndex={-1} className={long && !open ? "clamp" : undefined}>{text}</h1>
      {long && (
        <button type="button" className="link-button" aria-expanded={open} onClick={() => setOpen(!open)}>
          {open ? "Show less" : "Show full goal"}
        </button>
      )}
    </>
  );
}

export function RunPage({ api, runId, userId, onChanged, onReuse }: Props) {
  const { data, error, loading, reload } = usePoll(
    runId,
    async () => {
      const [run, events, decisions] = await Promise.all([api.getRun(runId), api.getEvents(runId), api.getDecisions(runId)]);
      return { run, events, decisions };
    },
    (d) => (!d || isLive(d.run.status) ? 1500 : d.run.status === "awaiting_hitl" ? 5000 : null)
  );
  const [download, setDownload] = useState<{ busy?: string; error?: string }>({});

  // Keep the sidebar in step with what this page shows.
  const liveStatus = data?.run.status;
  useEffect(() => {
    if (liveStatus) onChanged();
  }, [liveStatus, onChanged]);

  const label = data && runStatus(data.run).label;
  const goal = data ? plainMessage(data.run.goal) : "";
  useEffect(() => {
    if (label) document.title = `${label}: ${goal.slice(0, 60)} · Syntra`;
  }, [label, goal]);

  const gone = error instanceof ApiError && (error.status === 404 || error.status === 403);
  useEffect(() => {
    if (gone) document.title = "Run not found · Syntra";
  }, [gone]);

  if (loading) return <div className="page"><Skeleton lines={6} label="Loading run" /></div>;
  if (!data) {
    if (gone) {
      return (
        <div className="page page-narrow">
          <h1 tabIndex={-1}>Run not found</h1>
          <p className="lead">It may have been removed, or it belongs to another account.</p>
          <p><a className="btn btn-primary" href="#/new">Start a new run</a></p>
        </div>
      );
    }
    return (
      <div className="page">
        <Notice title="This run couldn't be loaded" action={<Button onClick={reload}>Try again</Button>}>{error?.message}</Notice>
      </div>
    );
  }

  const { run, events, decisions } = data;
  const status = runStatus(run);

  const decide = async (decision: Decision) => {
    try {
      await api.decide(run.pending_gate!.gate_id, decision);
    } catch (e) {
      // Someone else decided first: show the current state instead of a dead form.
      if (e instanceof ApiError && (e.status === 404 || e.status === 409)) reload();
      throw e;
    }
    reload();
    onChanged();
    // The panel is about to unmount: keep keyboard users on the run instead of the page top.
    document.querySelector<HTMLElement>(".run-head h1")?.focus();
  };

  const save = async (type: "results" | "technical") => {
    setDownload({ busy: type });
    try {
      const url = URL.createObjectURL(await api.report(runId, type));
      const link = Object.assign(document.createElement("a"), { href: url, download: `syntra-${runId}-${type}.pdf` });
      link.click();
      window.setTimeout(() => URL.revokeObjectURL(url), 10_000);
      setDownload({});
    } catch (e) {
      setDownload({ error: (e as Error).message });
    }
  };

  return (
    <article className={run.status === "awaiting_hitl" ? "page held" : "page"}>
      <header className="run-head">
        <p className="run-head-meta">
          <Status tone={status.tone}>{status.label}</Status>
          <time dateTime={run.created_at}>{formatWhen(run.created_at)}</time>
          <span>{run.ai_mode === "live" ? "Answered by Gemini" : run.ai_mode === "demo" ? "Demo: simulated agents" : "AI source not recorded"}</span>
          {run.storage === "memory" && <span>Temporary: not saved</span>}
        </p>
        <Goal text={goal} />
        {run.status === "completed" && (
          <div className="run-actions">
            <Button busy={download.busy === "results"} onClick={() => save("results")}><Icon name="download" size={14} /> Report</Button>
            <Button variant="quiet" busy={download.busy === "technical"} onClick={() => save("technical")}>Technical trace</Button>
          </div>
        )}
      </header>
      <p className="sr-only" role="status">Run status: {status.label}</p>

      {error && <Notice tone="hold" title="Lost contact with the server. Showing the last update.">{error.message}</Notice>}
      {download.error && <Notice title="The download failed">{download.error}</Notice>}

      <GateRail run={run} />

      {isLive(run.status) && (
        <p className="lead">
          {run.active_agent ? `${AGENTS[run.active_agent].label} is working: ${AGENTS[run.active_agent].does.toLowerCase()}.` : "Waiting to start."}{" "}
          This page updates by itself.
        </p>
      )}

      {run.status === "awaiting_hitl" && run.pending_gate && (
        <DecisionPanel
          key={run.pending_gate.gate_id}
          gate={run.pending_gate}
          flow={run.flow_definition}
          concerns={run.review?.concerns}
          revision={run.revisions?.[run.revisions.length - 1]}
          onDecide={decide}
        />
      )}

      {run.stop_reason && run.status !== "completed" && (
        <Notice tone={run.status === "degraded" ? "hold" : "bad"} title={status.label}>
          {run.stop_reason}
        </Notice>
      )}

      {["failed", "rejected", "stopped_budget", "degraded"].includes(run.status) && (
        <div><Button onClick={() => onReuse(goal)}>Edit and run again</Button></div>
      )}

      <Answer run={run} />
      <Evidence run={run} />

      <DecisionLog decisions={decisions} userId={userId} />

      {(run.revisions?.length ?? 0) > 0 && (
        <section className="panel" aria-labelledby="revisions-title">
          <h2 id="revisions-title">Your revisions</h2>
          <ul className="concerns">{run.revisions!.map((r) => <li key={r.revision}>{r.feedback}</li>)}</ul>
        </section>
      )}

      <ActivityLog events={events} runId={run.run_id} />
    </article>
  );
}
