import type { AgentType, RunStatus } from "../api/types";

export const AGENTS: Record<AgentType, { label: string; does: string }> = {
  planner: { label: "Plan", does: "Breaks the goal into risk-tagged steps" },
  researcher: { label: "Research", does: "Collects evidence and sources" },
  reviewer: { label: "Review", does: "Rates the risk and proposes an action" },
  executor: { label: "Execute", does: "Carries out what was approved" },
};

export type Tone = "neutral" | "busy" | "hold" | "ok" | "bad";

export const STATUS: Record<RunStatus, { label: string; tone: Tone }> = {
  pending: { label: "Queued", tone: "neutral" },
  running: { label: "Running", tone: "busy" },
  awaiting_hitl: { label: "Needs you", tone: "hold" },
  completed: { label: "Completed", tone: "ok" },
  rejected: { label: "Rejected", tone: "bad" },
  stopped_budget: { label: "Stopped at limit", tone: "bad" },
  degraded: { label: "Incomplete", tone: "hold" },
  failed: { label: "Failed", tone: "bad" },
};

export const isLive = (status: RunStatus) => status === "pending" || status === "running";

export function formatWhen(iso: string): string {
  const d = new Date(iso);
  return Number.isNaN(d.getTime())
    ? ""
    : d.toLocaleString([], { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" });
}

export function formatTime(iso: string): string {
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? "" : d.toLocaleTimeString([], { hour12: false });
}

export const humanize = (key: string) =>
  key.replace(/_/g, " ").replace(/^./, (c) => c.toUpperCase());

const EVENTS: Record<string, string> = {
  run_started: "Run started",
  state_transition: "Progress",
  message_handoff: "Handed over",
  model_call: "Asked the model",
  model_cache_hit: "Reused an answer",
  model_retry: "Trying again",
  key_rotation: "Switched capacity",
  keys_exhausted: "Out of capacity",
  tool_call: "Searched",
  budget_exceeded: "Limit reached",
  degraded_fallback: "Used a fallback",
  deliverable_validation_failed: "Result failed checks",
  run_completed: "Completed",
  run_failed: "Failed",
  run_rejected: "Rejected",
};
export const eventLabel = (type: string) => EVENTS[type] ?? humanize(type);

/** Drops the server's prompt-isolation wrapper before showing a message to people. */
export const plainMessage = (text: string) => text.replace(/<\/?user_input>/g, "").replace(/\s+/g, " ").trim();

/** Only http(s) links are ever rendered: model and search output is untrusted. */
export function safeUrl(value: unknown): string | null {
  if (typeof value !== "string") return null;
  try {
    const url = new URL(value.trim());
    return url.protocol === "http:" || url.protocol === "https:" ? url.href : null;
  } catch {
    return null;
  }
}
