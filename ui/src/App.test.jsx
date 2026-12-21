import React from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import fs from "node:fs";
import path from "node:path";

const mockClerk = vi.hoisted(() => ({
  isLoaded: true,
  isSignedIn: true,
  getToken: vi.fn(async () => "test_jwt_token"),
  openSignIn: vi.fn(),
}));

vi.mock("@clerk/react", () => ({
  ClerkProvider: ({ children }) => <>{children}</>,
  Show: ({ when, children }) => {
    if (when === "signed-in") return mockClerk.isSignedIn ? <>{children}</> : null;
    if (when === "signed-out") return !mockClerk.isSignedIn ? <>{children}</> : null;
    return null;
  },
  SignInButton: ({ children }) => <>{children}</>,
  SignUpButton: ({ children }) => <>{children}</>,
  UserButton: () => <button type="button" aria-label="User menu">Account</button>,
  useAuth: () => ({
    isLoaded: mockClerk.isLoaded,
    isSignedIn: mockClerk.isSignedIn,
    getToken: mockClerk.getToken,
  }),
  useClerk: () => ({
    openSignIn: mockClerk.openSignIn,
  }),
}));

import App from "./App.jsx";
import { AgentGraph } from "./components/AgentGraph.jsx";
import { ConfidenceBadge } from "./components/ConfidenceBadge.jsx";
import { HITLPanel } from "./components/HITLPanel.jsx";
import { EventLogPanel } from "./components/EventLogPanel.jsx";
import { SystemHealthBadge } from "./components/SystemHealthBadge.jsx";

const SAMPLE_GATE = {
  gate_id: "gate_abc123",
  run_id: "run_1",
  checkpoint: "before_executor",
  risk_level: "high",
  proposed_action: "Promote updated routing table",
  reasoning: "Modifies production fallback behavior.",
  budget_state: { steps_used: 3, max_steps: 12 },
};

describe("Stage 11a — Simplified Primary View", () => {
  beforeEach(() => {
    mockClerk.isLoaded = true;
    mockClerk.isSignedIn = true;
    mockClerk.getToken.mockClear();
    mockClerk.openSignIn.mockClear();
  });

  it("blocks signed-out users from using the console and prompts Sign in to run on click", async () => {
    mockClerk.isSignedIn = false;
    const fetchMock = vi.fn().mockResolvedValue({
      ok: true,
      json: async () => ({ status: "ok" }),
    });
    vi.stubGlobal("fetch", fetchMock);
    try {
      render(<App />);
      expect(screen.getByRole("button", { name: "Sign in" })).toBeInTheDocument();
      expect(screen.queryByRole("button", { name: /Run details/i })).not.toBeInTheDocument();

      const input = screen.getByRole("textbox", { name: /Run goal/i });
      await userEvent.type(input, "Check cluster status");
      await userEvent.click(screen.getByRole("button", { name: "Run" }));

      expect(screen.getByText("Sign in to run")).toBeInTheDocument();
      expect(mockClerk.openSignIn).toHaveBeenCalledTimes(1);
      expect(fetchMock).not.toHaveBeenCalledWith("/api/runs", expect.anything());
    } finally {
      vi.unstubAllGlobals();
    }
  });

  it("hides Agent Graph, Event Log, HITL gate, and key-rotation rows by default until Run details is opened", async () => {
    render(<App />);
    // Default collapsed view
    expect(screen.getByRole("textbox", { name: /Run goal/i })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Run" })).toBeInTheDocument();
    expect(screen.queryByText("Agent Graph")).not.toBeInTheDocument();
    expect(screen.queryByText("Event Log")).not.toBeInTheDocument();
    expect(screen.queryByText("Gemini Key Rotation")).not.toBeInTheDocument();
    expect(screen.queryByText("HITL Approval Gate")).not.toBeInTheDocument();

    // Open Run details disclosure
    await userEvent.click(screen.getByRole("button", { name: /Run details/i }));
    expect(screen.getByText("Agent Graph")).toBeInTheDocument();
    expect(screen.getByText("Event Log")).toBeInTheDocument();
    // Key rotation internals stay hidden even when Run details is open
    expect(screen.queryByText("Gemini Key Rotation")).not.toBeInTheDocument();
  });

  it("routes typed request into #console and starts the run when clicking any hero entry trigger", async () => {
    const fetchMock = vi.fn().mockResolvedValue({
      ok: true,
      json: async () => [],
    });
    vi.stubGlobal("fetch", fetchMock);
    try {
      render(<App />);
      const input = screen.getByRole("textbox", { name: /Run goal/i });
      await userEvent.type(input, "Verify staging deployment");
      await userEvent.click(screen.getByRole("button", { name: /Planner/i }));

      expect(window.location.hash).toBe("#console");
      expect(fetchMock).toHaveBeenCalledWith(
        "/api/runs",
        expect.objectContaining({
          method: "POST",
          body: JSON.stringify({ goal: "Verify staging deployment", mode: "auto" }),
        })
      );
      expect(screen.getByText("Agent Graph")).toBeInTheDocument();
    } finally {
      vi.unstubAllGlobals();
    }
  });

  it("displays past executions and loads selected historical run + events on click", async () => {
    const oldRun = {
      run_id: "run_old_001",
      goal: "Old archived task",
      status: "completed",
      active_agent: null,
      created_at: "2026-12-21T18:00:00Z",
      execution: { result_summary: "Historical answer from Neon." },
      research: { findings: [] },
    };
    const newRun = {
      run_id: "run_new_002",
      goal: "Latest task",
      status: "completed",
      active_agent: null,
      created_at: "2026-12-21T19:00:00Z",
      execution: { result_summary: "Latest answer." },
      research: { findings: [] },
    };
    const oldEvents = [
      {
        event_id: "evt_old_1",
        seq: 1,
        event_type: "run_completed",
        agent: "orchestrator",
        message: "Archived run finished",
        data: {},
        timestamp: "2026-12-21T18:00:05Z",
      },
    ];

    const fetchMock = vi.fn(async (url) => {
      if (url === "/api/system/health") return { ok: true, json: async () => ({ status: "ok" }) };
      if (url === "/api/gates") return { ok: true, json: async () => [] };
      if (url === "/api/runs") return { ok: true, json: async () => [oldRun, newRun] };
      if (url === "/api/runs/run_old_001") return { ok: true, json: async () => oldRun };
      if (url === "/api/runs/run_old_001/events") return { ok: true, json: async () => oldEvents };
      return { ok: true, json: async () => [] };
    });

    vi.stubGlobal("fetch", fetchMock);
    try {
      render(<App />);
      const oldBtn = await screen.findByRole("button", { name: /Old archived task/i });
      expect(screen.getByText("Latest answer.")).toBeInTheDocument();

      await userEvent.click(oldBtn);
      expect(await screen.findByText("Historical answer from Neon.")).toBeInTheDocument();
      expect(await screen.findByText("Archived run finished")).toBeInTheDocument();
    } finally {
      vi.unstubAllGlobals();
    }
  });

  it("renders collapsed SystemHealthBadge cleanly for ok and degraded/blocked", () => {
    const { rerender } = render(<SystemHealthBadge health={{ status: "ok" }} />);
    expect(screen.getByLabelText("System health: ok")).toBeInTheDocument();

    rerender(<SystemHealthBadge health={{ status: "degraded" }} />);
    expect(screen.getByText("Degraded capacity")).toBeInTheDocument();

    rerender(<SystemHealthBadge health={{ status: "blocked" }} />);
    expect(screen.getByText("Service unavailable")).toBeInTheDocument();
  });

  it("renders ConfidenceBadge with icon + word + percentage", () => {
    const { rerender } = render(
      <ConfidenceBadge
        verification={{ verified_claims: 3, total_claims: 3, flagged_claims: 0, confidence: 1 }}
      />
    );
    expect(screen.getByText(/Verified \(100%\)/i)).toBeInTheDocument();

    rerender(
      <ConfidenceBadge
        verification={{ verified_claims: 2, total_claims: 3, flagged_claims: 1, confidence: 0.667 }}
      />
    );
    expect(screen.getByText(/Partially verified: 1 claim unconfirmed/i)).toBeInTheDocument();
  });
});

describe("AgentGraph (ReactFlow)", () => {
  it("renders all four custom agent nodes inside ReactFlow and restricts add/remove to the modal dialog", async () => {
    const { container } = render(<AgentGraph activeAgent="reviewer" runStatus="awaiting_hitl" />);
    expect(container.querySelector(".react-flow")).toBeInTheDocument();
    expect(screen.getByText("Planner")).toBeInTheDocument();
    expect(screen.getByText("Researcher")).toBeInTheDocument();
    expect(screen.getByText("Reviewer")).toBeInTheDocument();
    expect(screen.getByText("Executor")).toBeInTheDocument();
    expect(screen.getByText("Paused at HITL")).toBeInTheDocument();
    // No add/remove node buttons directly on the canvas
    expect(screen.queryByRole("button", { name: /Add Node/i })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Remove/i })).not.toBeInTheDocument();
    // Open Radix Dialog modal to add/remove
    await userEvent.click(screen.getByRole("button", { name: /Edit flow/i }));
    expect(screen.getByRole("dialog")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Add Node/i })).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: /Close flow editor/i }));
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  });
});

describe("HITLPanel outcomes", () => {
  it("submits approve, edit, and reject decisions", async () => {
    const onDecision = vi.fn();
    render(<HITLPanel gate={SAMPLE_GATE} onDecision={onDecision} />);
    await userEvent.click(screen.getByRole("button", { name: "Approve" }));
    expect(onDecision).toHaveBeenCalledWith(
      expect.objectContaining({ gate_id: "gate_abc123", decision: "approve" })
    );

    const textarea = screen.getByLabelText(/Edit action/i);
    await userEvent.clear(textarea);
    await userEvent.type(textarea, "Apply to canary pool first");
    await userEvent.click(screen.getByRole("button", { name: "Edit & Approve" }));
    expect(onDecision).toHaveBeenCalledWith(
      expect.objectContaining({
        gate_id: "gate_abc123",
        decision: "edit",
        edited_action: "Apply to canary pool first",
      })
    );

    await userEvent.type(screen.getByLabelText(/Operator notes/i), "Needs canary run");
    await userEvent.click(screen.getByRole("button", { name: "Reject" }));
    expect(onDecision).toHaveBeenCalledWith(
      expect.objectContaining({
        gate_id: "gate_abc123",
        decision: "reject",
        notes: "Needs canary run",
      })
    );
  });
});

describe("EventLogPanel (Radix Tabs & Dialog)", () => {
  it("updates on new events, switches to Replay tab, and opens/closes Radix Dialog payload", async () => {
    const sampleEvents = [
      {
        event_id: "evt_1",
        seq: 1,
        event_type: "message_handoff",
        agent: "planner",
        message: "planner -> researcher: plan_proposed",
        data: { from_agent: "planner", to_agent: "researcher" },
        timestamp: "2026-12-21T02:30:00Z",
      },
    ];
    const { rerender } = render(<EventLogPanel events={[]} />);
    expect(screen.getByText(/Trace stream is standing by/i)).toBeInTheDocument();

    rerender(<EventLogPanel events={sampleEvents} />);
    const rowBtn = screen.getByText(/planner -> researcher/i).closest("button");
    await userEvent.click(rowBtn);
    expect(screen.getByRole("dialog")).toBeInTheDocument();
    expect(screen.getByText(/"to_agent": "researcher"/)).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: /Close/i }));
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();

    await userEvent.click(screen.getByRole("tab", { name: /Replay/i }));
    expect(screen.getByLabelText("Replay transcript")).toBeInTheDocument();
  });
});

describe("Design-system & accessibility guardrails", () => {
  it("enforces light-theme tokens, focus-visible, svh units, slashed zeros, and no default ReactFlow theme", () => {
    const css = fs.readFileSync(path.resolve(__dirname, "./tokens.css"), "utf-8");
    const graphSrc = fs.readFileSync(path.resolve(__dirname, "./components/AgentGraph.jsx"), "utf-8");
    expect(css).toContain(":focus-visible");
    expect(css).toContain("100svh");
    expect(css).toContain("slashed-zero");
    expect(css).toContain("overflow-x: clip");
    expect(css).toContain("white-space: nowrap");
    expect(css).toContain("#F5F4F0");
    expect(css).not.toMatch(/outline:\s*none/i);
    expect(graphSrc).toContain("reactflow/dist/base.css");
    expect(graphSrc).not.toContain("reactflow/dist/style.css");
  });
});
