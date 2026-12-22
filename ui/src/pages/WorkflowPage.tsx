import { useCallback, useEffect, useState } from "react";
import ReactFlow, { Background, Controls, Position, useNodesState, type Connection, type EdgeProps } from "reactflow";
import "reactflow/dist/base.css";
import { ApiError, type Api } from "../api/client";
import type { AgentType, Flow, Workflow } from "../api/types";
import { GateRail } from "../components/GateRail";
import { Sharing } from "../components/Sharing";
import { Button, Icon, Notice, Skeleton } from "../components/ui";
import { orderNodes } from "../lib/flow";
import { AGENTS } from "../lib/format";

/** Connections drawn as the same flowing line used everywhere else. */
function FlowEdge({ sourceX: x1, sourceY: y1, targetX: x2, targetY: y2, data }: EdgeProps) {
  const k = Math.max(40, Math.abs(x2 - x1) * 0.45);
  const path = (sway: number) => `M${x1} ${y1}C${x1 + k} ${y1 - 14 + sway} ${x2 - k} ${y2 + 14 + sway} ${x2} ${y2}`;
  const held = data?.held ? "is-held" : "";
  return <g><path className={held} d={path(0)} /><path className={`is-side ${held}`} d={path(9)} /><path className={`is-side ${held}`} d={path(-9)} /></g>;
}
const EDGE_TYPES = { flow: FlowEdge };

const TYPES = Object.keys(AGENTS) as AgentType[];

// Unsaved edits outlive the page, so moving around the app never throws work away.
const drafts = new Map<string, Flow>();
const warnOnClose = (e: BeforeUnloadEvent) => e.preventDefault();
function setDraft(id: string, next: Flow | null) {
  if (next) drafts.set(id, next);
  else drafts.delete(id);
  window.removeEventListener("beforeunload", warnOnClose);
  if (drafts.size) window.addEventListener("beforeunload", warnOnClose);
}

/** One line that shows what matters when two versions differ: the steps and where people are asked. */
function describe(flow: Flow) {
  const label = (n: Flow["nodes"][number]) => AGENTS[n.agent_type].label;
  const stops = orderNodes(flow).filter((n) => n.manual_checkpoint).map(label);
  return `${orderNodes(flow).map(label).join(" → ")}. ${stops.length ? `Stops for approval after ${stops.join(", ")}.` : "No fixed stop."}`;
}

interface PageProps { api: Api; userId: string; onAccessChanged: () => void }

/** Picks which workflow to show: your own, or one shared with you. */
export default function WorkflowPage({ api, userId, onAccessChanged }: PageProps) {
  const [list, setList] = useState<Workflow[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [chosen, setChosen] = useState<string | null>(null);
  const load = useCallback(() => {
    setError(null);
    api.listWorkflows().then(setList, (e: Error) => setError(e.message));
  }, [api]);
  useEffect(load, [load]);

  if (error) return <div className="page"><Notice title="The workflow couldn't be loaded" action={<Button onClick={load}>Try again</Button>}>{error}</Notice></div>;
  if (!list) return <div className="page"><Skeleton lines={5} label="Loading workflow" /></div>;
  const open = list.find((w) => w.workflow_id === chosen) ?? list[0];
  const picker = list.length > 1 && (
    <label className="field-row">Workflow
      <select value={open.workflow_id} onChange={(e) => setChosen(e.target.value)}>
        {list.map((w) => <option key={w.workflow_id} value={w.workflow_id}>{w.role === "owner" ? "Mine" : `Shared by ${w.owner} (${w.role})`}</option>)}
      </select>
    </label>
  );
  const left = () => {
    setDraft(open.workflow_id, null);
    setChosen(null);
    load();
    onAccessChanged();
  };
  return <Editor key={open.workflow_id} api={api} workflow={open} userId={userId} picker={picker} onLeft={left} />;
}

interface EditorProps { api: Api; workflow: Workflow; userId: string; picker: React.ReactNode; onLeft: () => void }

function Editor({ api, workflow, userId, picker, onLeft }: EditorProps) {
  const id = workflow.workflow_id;
  const canEdit = workflow.role !== "viewer";
  const [flow, setFlow] = useState<Flow | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [message, setMessage] = useState<{ ok: boolean; text: string } | null>(null);
  const [dirty, setDirty] = useState(false);
  const [theirs, setTheirs] = useState<Flow | null>(null);
  const [newType, setNewType] = useState<AgentType>("researcher");
  const [link, setLink] = useState({ source: "", target: "" });

  // The canvas keeps its own copy so React Flow can store measured sizes on it.
  const [nodes, setNodes, onNodesChange] = useNodesState([]);
  useEffect(() => {
    if (!flow) return;
    setNodes((prev) =>
      flow.nodes.map((n) => ({
        ...prev.find((p) => p.id === n.id),
        id: n.id,
        position: n.position,
        sourcePosition: Position.Right,
        targetPosition: Position.Left,
        className: n.manual_checkpoint ? "flow-node flow-node-check" : "flow-node",
        data: {
          label: (
            <>
              <strong>{AGENTS[n.agent_type].label}</strong>
              <small>{AGENTS[n.agent_type].does}</small>
              {n.manual_checkpoint && <small className="flow-stop">Then waits for approval</small>}
            </>
          ),
        },
      }))
    );
  }, [flow, setNodes]);

  const load = useCallback(() => {
    setLoadError(null);
    const draft = drafts.get(id);
    if (draft && canEdit) {
      setFlow(draft);
      setDirty(true);
      return;
    }
    api.getFlow(id).then(setFlow, (e: Error) => setLoadError(e.message));
  }, [api, id, canEdit]);
  const discard = () => {
    setDraft(id, null);
    setDirty(false);
    setMessage(null);
    setTheirs(null);
    setFlow(null);
    load();
    document.getElementById("main")?.focus();
  };
  useEffect(load, [load]);

  if (loadError) {
    return <div className="page"><Notice title="The workflow couldn't be loaded" action={<Button onClick={load}>Try again</Button>}>{loadError}</Notice></div>;
  }
  if (!flow) return <div className="page"><Skeleton lines={5} label="Loading workflow" /></div>;

  const change = (next: Partial<Flow>) => {
    const changed = { ...flow, ...next };
    setFlow(changed);
    setDraft(id, changed);
    setDirty(true);
    setMessage(null);
  };
  const name = (id: string) => {
    const node = flow.nodes.find((n) => n.id === id);
    if (!node) return id;
    const twins = flow.nodes.filter((n) => n.agent_type === node.agent_type).length > 1;
    return twins ? `${AGENTS[node.agent_type].label} (${id})` : AGENTS[node.agent_type].label;
  };
  const connect = (source: string, target: string) => {
    if (!source || !target || source === target || flow.edges.some((e) => e.source === source && e.target === target)) {
      setMessage({ ok: false, text: "Choose two different steps that aren't already connected." });
      return;
    }
    change({ edges: [...flow.edges, { id: `e-${source}-${target}`.slice(0, 96), source, target }] });
  };
  const addStep = () => {
    let n = 2;
    let id: string = newType;
    while (flow.nodes.some((node) => node.id === id)) id = `${newType}-${n++}`;
    const x = Math.max(0, ...flow.nodes.map((node) => node.position.x)) + 240;
    change({ nodes: [...flow.nodes, { id, agent_type: newType, position: { x, y: 0 }, config: {} }] });
  };
  /** `over` is the version being replaced on purpose, after the person has seen it. */
  const save = async (over?: Flow) => {
    setSaving(true);
    setMessage(null);
    try {
      const saved = await api.saveFlow(id, over ? { ...flow, version: over.version } : flow);
      if (over) document.getElementById("main")?.focus();
      setTheirs(null);
      setFlow(saved);
      setDraft(id, null);
      setDirty(false);
      setMessage({ ok: true, text: `Saved as version ${saved.version}. New runs will use it.` });
    } catch (e) {
      const latest = e instanceof ApiError && e.status === 409 ? await api.getFlow(id).catch(() => null) : null;
      if (latest) setTheirs(latest);
      else setMessage({ ok: false, text: (e as Error).message });
    } finally {
      setSaving(false);
    }
  };

  const stop = orderNodes(flow).find((n) => n.manual_checkpoint);
  const edges = flow.edges.map((e) => ({
    ...e,
    type: "flow",
    data: { held: flow.nodes.find((n) => n.id === e.source)?.manual_checkpoint },
  }));

  return (
    <div className="page">
      <header className="page-head">
        <div>
          <h1 tabIndex={-1}>Workflow</h1>
          <p className="lead">
            {workflow.role === "owner" ? "The order your agents work in. Only people you add below can see or change it."
              : workflow.role === "editor" ? `Shared by ${workflow.owner}. You can edit it.`
              : `Shared by ${workflow.owner}. You can view it and use it for runs, but not change it.`}
          </p>
          {picker}
        </div>
        <div className="run-actions">
          {dirty && <span className="status status-hold"><Icon name="alert" size={12} />Unsaved changes</span>}
          {dirty && <Button disabled={saving} onClick={discard}>Discard changes</Button>}
          {canEdit && <Button variant="primary" busy={saving} disabled={!dirty || theirs !== null} onClick={() => save()}>Save workflow</Button>}
        </div>
      </header>
      {message && <Notice tone={message.ok ? "ok" : "bad"} title={message.text} />}

      {theirs && (
        <Notice tone="hold" title="Someone else saved this workflow while you were editing">
          Your changes are still here, but not saved.
          <span className="versions">
            <span><strong>Theirs, version {theirs.version}:</strong> {describe(theirs)}</span>
            <span><strong>Yours:</strong> {describe(flow)}</span>
          </span>
          <span className="run-actions">
            <Button disabled={saving} onClick={discard}>Use theirs, drop my changes</Button>
            <Button variant="danger" busy={saving} onClick={() => save(theirs)}>Replace theirs with mine</Button>
          </span>
        </Notice>
      )}

      <div className="flow-line">
        <GateRail
          preview
          run={{
            run_id: "preview", goal: "", status: "awaiting_hitl", active_agent: null, risk_level: "low", created_at: "", flow_definition: flow,
            pending_gate: stop ? { gate_id: "preview", run_id: "preview", node_id: stop.id, risk_level: "low", proposed_action: "", reasoning: "" } : { gate_id: "preview", run_id: "preview", node_id: "none", risk_level: "low", proposed_action: "", reasoning: "" },
          }}
        />
        <p className="hint">{stop ? `Every run first waits after ${AGENTS[stop.agent_type].label}.` : "No fixed stop. A run waits only when its action is rated risky."}</p>
      </div>

      <div className="flow-canvas">
        <ReactFlow nodes={nodes} edges={edges} edgeTypes={EDGE_TYPES} onNodesChange={onNodesChange} onNodeDragStop={(_, moved) => change({ nodes: flow.nodes.map((n) => (n.id === moved.id ? { ...n, position: { x: Math.round(moved.position.x), y: Math.round(moved.position.y) } } : n)) })} onConnect={(c: Connection) => connect(c.source!, c.target!)} nodesFocusable={false} edgesFocusable={false} nodesDraggable={canEdit} nodesConnectable={canEdit} fitView minZoom={0.3} zoomOnScroll={false} preventScrolling={false}>
          <Background gap={24} />
          <Controls showInteractive={false} />
        </ReactFlow>
      </div>

      <fieldset className="flow-editor" disabled={!canEdit} aria-label="Steps and connections">
        <section className="panel">
          <h2 id="steps-title" tabIndex={-1}>Steps</h2>
          <ul className="rows">
            {flow.nodes.map((n) => (
              <li key={n.id}>
                <span><strong>{name(n.id)}</strong><span className="hint">{AGENTS[n.agent_type].does}</span></span>
                <label className="check">
                  <input type="checkbox" aria-label={`Pause for approval after ${name(n.id)}`} checked={Boolean(n.manual_checkpoint)} onChange={(e) => change({ nodes: flow.nodes.map((m) => (m.id === n.id ? { ...m, manual_checkpoint: e.target.checked } : m)) })} />
                  Pause for approval
                </label>
                <Button variant="quiet" aria-label={`Remove ${name(n.id)}`} onClick={() => { change({ nodes: flow.nodes.filter((m) => m.id !== n.id), edges: flow.edges.filter((e) => e.source !== n.id && e.target !== n.id) }); document.getElementById("steps-title")?.focus(); }}>
                  <Icon name="close" size={14} />
                </Button>
              </li>
            ))}
          </ul>
          <div className="inline-form">
            <label className="field-row">New step
              <select value={newType} onChange={(e) => setNewType(e.target.value as AgentType)}>
                {TYPES.map((t) => <option key={t} value={t}>{AGENTS[t].label}</option>)}
              </select>
            </label>
            <Button onClick={addStep}><Icon name="plus" size={14} /> Add step</Button>
          </div>
        </section>

        <section className="panel">
          <h2 id="links-title" tabIndex={-1}>Connections</h2>
          <ul className="rows">
            {flow.edges.map((e) => (
              <li key={e.id}>
                <span>{name(e.source)} → {name(e.target)}</span>
                <Button variant="quiet" aria-label={`Disconnect ${name(e.source)} from ${name(e.target)}`} onClick={() => { change({ edges: flow.edges.filter((x) => x.id !== e.id) }); document.getElementById("links-title")?.focus(); }}>
                  <Icon name="close" size={14} />
                </Button>
              </li>
            ))}
          </ul>
          <div className="inline-form">
            {(["source", "target"] as const).map((end) => (
              <label className="field-row" key={end}>{end === "source" ? "From" : "To"}
                <select value={link[end]} onChange={(e) => setLink({ ...link, [end]: e.target.value })}>
                  <option value="">Choose a step</option>
                  {flow.nodes.map((n) => <option key={n.id} value={n.id}>{name(n.id)}</option>)}
                </select>
              </label>
            ))}
            <Button onClick={() => connect(link.source, link.target)}>Connect</Button>
          </div>
        </section>
      </fieldset>

      <Sharing api={api} workflow={workflow} userId={userId} onLeft={onLeft} />
    </div>
  );
}
