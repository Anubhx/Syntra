import type { Decision, Flow, Health, Run, RunEvent } from "./types";

export class ApiError extends Error {
  constructor(message: string, public status: number) {
    super(message);
    this.name = "ApiError";
  }
}

export type GetToken = () => Promise<string | null>;

// Starting or deciding a run can block for up to 60s on serverless hosts.
const TIMEOUT_MS = 65_000;

const FALLBACK: Record<number, string> = {
  401: "Your session has expired. Sign in again.",
  403: "You don't have access to this run.",
  404: "That item no longer exists.",
  429: "Too many requests. Wait a moment and try again.",
};

export function createApi(getToken: GetToken) {
  async function send(path: string, init: RequestInit = {}): Promise<Response> {
    const token = await getToken();
    if (!token) throw new ApiError(FALLBACK[401], 401);
    const headers: Record<string, string> = { Authorization: `Bearer ${token}` };
    if (init.body) headers["Content-Type"] = "application/json";
    let res: Response;
    try {
      res = await fetch(path, { ...init, headers, signal: AbortSignal.timeout(TIMEOUT_MS) });
    } catch {
      throw new ApiError("Can't reach the Syntra server. Check your connection and try again.", 0);
    }
    if (!res.ok) {
      const body = await res.json().catch(() => null);
      const detail = typeof body?.detail === "string" ? body.detail : null;
      throw new ApiError(detail ?? FALLBACK[res.status] ?? `The request failed (${res.status}).`, res.status);
    }
    return res;
  }

  const json = async <T>(path: string, init?: RequestInit): Promise<T> => {
    const res = await send(path, init);
    try {
      return (await res.json()) as T;
    } catch {
      throw new ApiError("The server sent a response Syntra couldn't read.", res.status);
    }
  };
  const id = encodeURIComponent;

  return {
    listRuns: () => json<Run[]>("/api/runs"),
    getRun: (runId: string) => json<Run>(`/api/runs/${id(runId)}`),
    getEvents: (runId: string) => json<RunEvent[]>(`/api/runs/${id(runId)}/events`),
    startRun: (goal: string) =>
      json<{ run_id: string }>("/api/runs", { method: "POST", body: JSON.stringify({ goal, mode: "auto" }) }),
    decide: (gateId: string, decision: Decision) =>
      json<{ accepted: boolean }>(`/api/gates/${id(gateId)}/decision`, {
        method: "POST",
        body: JSON.stringify({ decided_by: "operator", ...decision }),
      }),
    getFlow: () => json<Flow>("/api/flow"),
    saveFlow: (flow: Flow) => json<Flow>("/api/flow", { method: "PUT", body: JSON.stringify(flow) }),
    report: async (runId: string, type: "results" | "technical") =>
      (await send(`/api/runs/${id(runId)}/report.pdf?type=${type}`)).blob(),
  };
}

export type Api = ReturnType<typeof createApi>;

/** Public endpoint, no auth. Returns null when the server can't be reached. */
export async function getHealth(): Promise<Health | null> {
  try {
    const res = await fetch("/api/system/health", { signal: AbortSignal.timeout(8000) });
    return res.ok ? ((await res.json()) as Health) : null;
  } catch {
    return null;
  }
}
