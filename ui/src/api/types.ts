export type AgentType = "planner" | "researcher" | "reviewer" | "executor";
export type RiskLevel = "low" | "medium" | "high";
export type RunStatus =
  | "pending" | "running" | "awaiting_hitl" | "completed"
  | "rejected" | "stopped_budget" | "degraded" | "failed";

export interface Gate {
  gate_id: string;
  run_id: string;
  node_id?: string | null;
  manual_checkpoint?: boolean;
  upstream_nodes?: string[];
  risk_level: RiskLevel;
  proposed_action: string;
  reasoning: string;
}

export interface FlowNode {
  id: string;
  agent_type: AgentType;
  position: { x: number; y: number };
  manual_checkpoint?: boolean;
  config?: Record<string, unknown>;
}
export interface FlowEdge { id: string; source: string; target: string }
export interface Flow { version: number; nodes: FlowNode[]; edges: FlowEdge[] }

export interface Finding { topic: string; summary: string; source: string; confidence: number }
export interface ClaimCheck {
  claim: string;
  verdict: "verified" | "unverified";
  evidence?: string | null;
  evidence_url?: string | null;
}

export interface Run {
  run_id: string;
  goal: string;
  status: RunStatus;
  active_agent: AgentType | null;
  risk_level: RiskLevel;
  grounded?: boolean;
  /** Search results. Ones with a link_status were opened; "closed" and "listing" were left out of the answer. */
  raw_evidence?: { title: string; url: string; link_status?: "open" | "unknown" | "closed" | "listing"; link_note?: string }[];
  stop_reason?: string | null;
  created_at: string;
  /** Which AI answered. Missing on runs made before this was recorded. */
  ai_mode?: "live" | "demo" | null;
  /** "memory" runs disappear when the server restarts. */
  storage?: "database" | "memory";
  flow_definition?: Flow | null;
  plan?: { steps?: { step_id: string; title: string; description: string; risk_level: RiskLevel }[] } | null;
  research?: { findings?: Finding[]; open_questions?: string[] } | null;
  review?: { concerns?: string[]; proposed_action?: string } | null;
  verification?: { total_claims: number; verified_claims: number; flagged_claims: number; checks?: ClaimCheck[] } | null;
  execution?: { status?: string; result_summary?: string; items?: Record<string, unknown>[] } | null;
  pending_gate?: Gate | null;
  revisions?: { revision: number; rerun_from: string; feedback: string }[];
}

export interface RunEvent {
  event_id: string;
  seq: number;
  event_type: string;
  agent: string | null;
  message: string;
  data: Record<string, unknown>;
  timestamp: string;
}

export interface Health { status: "ok" | "degraded" | "blocked"; message?: string }

export type Decision =
  | { decision: "approve"; notes?: string }
  | { decision: "edit"; edited_action: string; notes?: string }
  | { decision: "send_back"; feedback: string; rerun_from?: string }
  | { decision: "reject"; notes: string };

export interface Mode { ai: "live" | "demo" | "unavailable"; storage: "database" | "memory" | "unavailable" }

/** One line of the append-only approval record. Identity is set by the server from the session. */
export interface DecisionRecord {
  gate_id: string;
  decision: "approve" | "reject" | "edit" | "send_back" | "auto_pass";
  decided_by: string;
  decided_by_email?: string | null;
  identity?: "verified_session" | "policy" | null;
  decided_at: string;
  edited_action?: string | null;
  notes?: string;
  context: { proposed_action: string };
}

export type Role = "owner" | "editor" | "viewer";
export interface Workflow { workflow_id: string; role: Role; owner: string }
export interface Member { user_id: string; role: "editor" | "viewer" }
