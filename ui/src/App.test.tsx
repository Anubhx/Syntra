import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

const clerk = vi.hoisted(() => ({
  isLoaded: true,
  isSignedIn: true,
  userId: "user_1",
  getToken: vi.fn(async () => "test_jwt"),
  openSignIn: vi.fn(),
  openSignUp: vi.fn(),
}));

vi.mock("@clerk/react", () => ({
  UserButton: () => <button type="button">Account</button>,
  useAuth: () => clerk,
  useClerk: () => clerk,
}));

import App from "./App";
import { DecisionPanel } from "./components/DecisionPanel";
import { Answer } from "./components/Results";
import { railState } from "./lib/flow";
import type { Gate, Run } from "./api/types";

const GATE: Gate = {
  gate_id: "gate_1", run_id: "run_1", node_id: "reviewer", upstream_nodes: ["planner", "researcher", "reviewer"],
  risk_level: "high", proposed_action: "Promote the routing table", reasoning: "Changes production.",
};
const run = (over: Partial<Run> = {}): Run => ({
  run_id: "run_1", goal: "Promote routing", status: "completed", active_agent: null, risk_level: "low",
  created_at: "2026-12-21T10:00:00Z", ...over,
});

function mockServer(routes: Record<string, unknown>, failures: Record<string, [number, string]> = {}) {
  const calls: { url: string; init?: RequestInit }[] = [];
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    calls.push({ url, init });
    const key = `${init?.method ?? "GET"} ${url}`;
    if (failures[key]) return { ok: false, status: failures[key][0], json: async () => ({ detail: failures[key][1] }) };
    return { ok: true, status: 200, json: async () => routes[key] ?? (url.includes("health") ? { status: "ok" } : []) };
  }));
  return calls;
}

beforeEach(() => {
  clerk.isSignedIn = true;
  clerk.openSignIn.mockClear();
  window.location.hash = "";
  sessionStorage.clear();
});
afterEach(() => vi.unstubAllGlobals());

describe("signed out", () => {
  it("keeps the goal and asks for sign-in without calling the run API", async () => {
    clerk.isSignedIn = false;
    const calls = mockServer({});
    render(<App />);
    await userEvent.type(screen.getByLabelText("What should the agents do?"), "Check the cluster");
    await userEvent.click(screen.getByRole("button", { name: /Sign in and run/ }));
    expect(clerk.openSignIn).toHaveBeenCalledTimes(1);
    expect(sessionStorage.getItem("syntra:pending-goal")).toBe("Check the cluster");
    expect(calls.some((c) => c.url === "/api/runs")).toBe(false);
  });
});

describe("signed in", () => {
  it("validates, starts a run and opens it", async () => {
    const calls = mockServer({ "POST /api/runs": { run_id: "run_1" }, "GET /api/runs/run_1": run() });
    render(<App />);
    await userEvent.click(screen.getByRole("button", { name: /Start run/ }));
    expect(screen.getByText(/at least 3 characters/)).toBeInTheDocument();
    await userEvent.type(screen.getByLabelText("What should the agents do?"), "Promote routing");
    await userEvent.click(screen.getByRole("button", { name: /Start run/ }));
    expect(await screen.findByRole("heading", { level: 1, name: "Promote routing" })).toBeInTheDocument();
    expect(window.location.hash).toBe("#/runs/run_1");
    expect(calls.find((c) => c.init?.method === "POST")?.init?.body).toBe(JSON.stringify({ goal: "Promote routing", mode: "auto" }));
    expect(calls.every((c) => !c.url.includes("token="))).toBe(true);
  });

  it("shows the server's reason when a run is refused", async () => {
    mockServer({}, { "POST /api/runs": [429, "Maximum concurrent runs reached for this session."] });
    render(<App />);
    await userEvent.type(screen.getByLabelText("What should the agents do?"), "Another one");
    await userEvent.click(screen.getByRole("button", { name: /Start run/ }));
    expect(await screen.findByText("Maximum concurrent runs reached for this session.")).toBeInTheDocument();
  });

  it("offers a retry when a run can't be loaded", async () => {
    window.location.hash = "#/runs/run_1";
    mockServer({}, { "GET /api/runs/run_1": [500, "Boom"] });
    render(<App />);
    expect(await screen.findByRole("button", { name: "Try again" })).toBeInTheDocument();
  });
});

describe("recovery", () => {
  it("explains a missing run instead of offering a retry", async () => {
    window.location.hash = "#/runs/run_1";
    mockServer({}, { "GET /api/runs/run_1": [404, "'Unknown run_id: run_1'"] });
    render(<App />);
    expect(await screen.findByRole("heading", { name: "Run not found" })).toBeInTheDocument();
    expect(screen.queryByText(/Unknown run_id/)).not.toBeInTheDocument();
  });

  it("prefills the goal of a failed run", async () => {
    window.location.hash = "#/runs/run_1";
    mockServer({ "GET /api/runs/run_1": run({ status: "failed", stop_reason: "Boom" }) });
    render(<App />);
    await userEvent.click(await screen.findByRole("button", { name: "Edit and run again" }));
    expect(await screen.findByLabelText("What should the agents do?")).toHaveValue("Promote routing");
  });

  it("keeps unsaved workflow edits until they are discarded", async () => {
    window.location.hash = "#/workflow";
    mockServer({ "GET /api/flow": { version: 4, edges: [], nodes: [{ id: "planner", agent_type: "planner", position: { x: 0, y: 0 } }] } });
    render(<App />);
    await userEvent.click(await screen.findByRole("button", { name: "Remove Plan" }));
    window.location.hash = "#/";
    await screen.findByRole("button", { name: /Start run/ });
    window.location.hash = "#/workflow";
    await userEvent.click(await screen.findByRole("button", { name: "Discard changes" }));
    expect(await screen.findByRole("button", { name: "Remove Plan" })).toBeInTheDocument();
  });
});

describe("workflow conflicts", () => {
  const flow = (version: number, stop: boolean) => ({ version, edges: [], nodes: [{ id: "planner", agent_type: "planner", position: { x: 0, y: 0 }, manual_checkpoint: stop }] });

  it("keeps my edit, shows both versions and replaces theirs only on request", async () => {
    window.location.hash = "#/workflow";
    let stored = flow(4, false);
    const puts: number[] = [];
    vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
      if (init?.method === "PUT") {
        const sent = JSON.parse(String(init.body));
        puts.push(sent.version);
        if (sent.version !== stored.version) return { ok: false, status: 409, json: async () => ({ detail: "Someone else saved this workflow." }) };
        stored = { ...sent, version: sent.version + 1 };
      }
      return { ok: true, status: 200, json: async () => (url.includes("flow") ? stored : url.includes("health") ? { status: "ok" } : []) };
    }));
    render(<App />);
    await screen.findByRole("button", { name: "Save workflow" });
    stored = flow(5, true); // someone else adds a stop and saves
    await userEvent.click(screen.getByRole("button", { name: "Add step" }));
    await userEvent.click(screen.getByRole("button", { name: "Save workflow" }));

    expect(await screen.findByText(/Stops for approval after Plan/)).toBeInTheDocument();
    expect(stored.version).toBe(5);
    expect(screen.getByRole("button", { name: "Save workflow" })).toBeDisabled();
    await userEvent.click(screen.getByRole("button", { name: "Replace theirs with mine" }));
    expect(await screen.findByText(/Saved as version 6/)).toBeInTheDocument();
    expect(puts).toEqual([4, 5]);
  });
});

describe("decision panel", () => {
  it("sends feedback and the rerun step with send back, keeping the draft across refreshes", async () => {
    const onDecide = vi.fn(async () => {});
    const { rerender } = render(<DecisionPanel gate={GATE} onDecide={onDecide} />);
    await userEvent.click(screen.getByRole("button", { name: "Send back" }));
    await userEvent.type(screen.getByLabelText("What should change?"), "Canary first");
    rerender(<DecisionPanel gate={{ ...GATE }} onDecide={onDecide} />);
    await userEvent.selectOptions(screen.getByLabelText("Redo from"), "researcher");
    await userEvent.click(screen.getByRole("button", { name: "Send back" }));
    expect(onDecide).toHaveBeenCalledWith({ decision: "send_back", feedback: "Canary first", rerun_from: "researcher" });
  });

  it("requires a reason to reject and shows server errors", async () => {
    const onDecide = vi.fn(async () => { throw new Error("Gate gate_1 was already decided."); });
    render(<DecisionPanel gate={GATE} onDecide={onDecide} />);
    await userEvent.click(screen.getByRole("button", { name: "Reject" }));
    await userEvent.click(screen.getByRole("button", { name: "Reject run" }));
    expect(onDecide).not.toHaveBeenCalled();
    await userEvent.type(screen.getByLabelText(/Why are you rejecting/), "Too risky");
    await userEvent.click(screen.getByRole("button", { name: "Reject run" }));
    expect(await screen.findByText("Gate gate_1 was already decided.")).toBeInTheDocument();
  });
});

describe("accessibility", () => {
  it("ties the error to the field and returns focus when a form is cancelled", async () => {
    render(<DecisionPanel gate={GATE} onDecide={async () => {}} />);
    await userEvent.click(screen.getByRole("button", { name: "Send back" }));
    await userEvent.click(screen.getByRole("button", { name: "Send back" }));
    const field = screen.getByLabelText("What should change?");
    expect(field).toHaveFocus();
    expect(field).toHaveAttribute("aria-invalid", "true");
    expect(field).toHaveAccessibleDescription("Say what should change.");
    await userEvent.keyboard("{Escape}");
    expect(screen.getByRole("button", { name: "Send back" })).toHaveFocus();
  });

  it("says why two steps can't be connected", async () => {
    window.location.hash = "#/workflow";
    mockServer({ "GET /api/flow": { version: 4, edges: [], nodes: [{ id: "planner", agent_type: "planner", position: { x: 0, y: 0 } }] } });
    render(<App />);
    await userEvent.click(await screen.findByRole("button", { name: "Connect" }));
    expect(screen.getByText(/two different steps/)).toBeInTheDocument();
  });
});

describe("results and progress", () => {
  it("lists items and never links a non-http URL", () => {
    render(<Answer run={run({ execution: { result_summary: "Two roles", items: [
      { company: "Acme", apply_link: "https://www.acme.test/jobs" },
      { company: "Bad", apply_link: "javascript:alert(1)" },
    ] } })} />);
    expect(screen.getByRole("link", { name: "acme.test" })).toHaveAttribute("rel", "noopener noreferrer");
    expect(screen.getAllByRole("link")).toHaveLength(1);
  });

  it("holds the line after the reviewer", () => {
    const { stations, heldAfter } = railState(run({ status: "awaiting_hitl", pending_gate: GATE }));
    expect(heldAfter).toBe(2);
    expect(stations.map((s) => s.state)).toEqual(["done", "done", "done", "waiting"]);
  });

  it("marks where a failed run stopped", () => {
    const { stations } = railState(run({ status: "failed", plan: {} }));
    expect(stations.map((s) => s.state)).toEqual(["done", "stopped", "waiting", "waiting"]);
  });

  it("loads the saved workflow before it can be edited", async () => {
    window.location.hash = "#/workflow";
    const calls = mockServer({ "GET /api/flow": { version: 4, edges: [], nodes: [{ id: "planner", agent_type: "planner", position: { x: 0, y: 0 } }] } });
    render(<App />);
    expect(await screen.findByRole("button", { name: "Save workflow" })).toBeDisabled();
    await waitFor(() => expect(calls.some((c) => c.url === "/api/flow" && !c.init?.method)).toBe(true));
  });
});
