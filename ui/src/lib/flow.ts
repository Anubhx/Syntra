import type { Flow, FlowNode, Run } from "../api/types";

export const DEFAULT_NODES: FlowNode[] = (["planner", "researcher", "reviewer", "executor"] as const).map(
  (t, i) => ({ id: t, agent_type: t, position: { x: i * 240, y: 0 } })
);

/** Topological order, matching the order the server executes. */
export function orderNodes(flow?: Flow | null): FlowNode[] {
  if (!flow?.nodes?.length) return DEFAULT_NODES;
  const pending = new Map(flow.nodes.map((n) => [n.id, 0]));
  for (const e of flow.edges) pending.set(e.target, (pending.get(e.target) ?? 0) + 1);
  const queue = flow.nodes.filter((n) => !pending.get(n.id));
  const out: FlowNode[] = [];
  while (queue.length) {
    const node = queue.shift()!;
    out.push(node);
    for (const e of flow.edges.filter((x) => x.source === node.id)) {
      pending.set(e.target, pending.get(e.target)! - 1);
      const next = flow.nodes.find((n) => n.id === e.target);
      if (next && pending.get(e.target) === 0) queue.push(next);
    }
  }
  return out.length === flow.nodes.length ? out : flow.nodes;
}

export type StationState = "done" | "active" | "waiting" | "stopped";

/** Where the run is on the line, and after which station it is being held. */
export function railState(run: Run) {
  const nodes = orderNodes(run.flow_definition);
  const has = { planner: run.plan, researcher: run.research, reviewer: run.review, executor: run.execution };
  const activeAt = nodes.findIndex((n) => n.agent_type === run.active_agent);
  let heldAfter = -1;
  if (run.status === "awaiting_hitl") {
    const gate = run.pending_gate;
    heldAfter = nodes.findIndex((n) => (gate?.node_id ? n.id === gate.node_id : n.agent_type === "reviewer"));
  }
  const halted = run.status === "rejected" || run.status === "failed" || run.status === "stopped_budget";

  const stations = nodes.map((node, i) => {
    let state: StationState = "waiting";
    if (run.status === "completed") state = "done";
    else if (heldAfter >= 0) state = i <= heldAfter ? "done" : "waiting";
    else if (run.status === "running" && activeAt >= 0) state = i < activeAt ? "done" : i === activeAt ? "active" : "waiting";
    else if (has[node.agent_type]) state = "done";
    else if (halted && (i === 0 || has[nodes[i - 1].agent_type])) state = "stopped";
    return { node, state };
  });
  return { stations, heldAfter };
}
