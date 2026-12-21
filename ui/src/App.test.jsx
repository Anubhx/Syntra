import React from "react";
import { describe, expect, it, vi } from "vitest";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import fs from "node:fs";
import path from "node:path";
import { AgentGraph } from "./components/AgentGraph.jsx";
import { HITLPanel } from "./components/HITLPanel.jsx";
import { EventLogPanel } from "./components/EventLogPanel.jsx";
import { KeyRotationPanel } from "./components/KeyRotationPanel.jsx";

const SAMPLE_GATE = {
  gate_id: "gate_abc123",
  run_id: "run_1",
  checkpoint: "before_executor",
  risk_level: "high",
  proposed_action: "Promote updated routing table",
  reasoning: "Modifies production fallback behavior.",
  budget_state: { steps_used: 3, max_steps: 12 },
};

describe("AgentGraph (ReactFlow)", () => {
  it("renders all four custom agent nodes inside ReactFlow", () => {
    const { container } = render(<AgentGraph activeAgent="reviewer" runStatus="awaiting_hitl" />);
    expect(container.querySelector(".react-flow")).toBeInTheDocument();
    expect(screen.getByText("Planner")).toBeInTheDocument();
    expect(screen.getByText("Researcher")).toBeInTheDocument();
    expect(screen.getByText("Reviewer")).toBeInTheDocument();
    expect(screen.getByText("Executor")).toBeInTheDocument();
    expect(screen.getByText("Paused at HITL")).toBeInTheDocument();
  });
});

describe("HITLPanel outcomes", () => {
  it("submits approve decision with gate_id", async () => {
    const onDecision = vi.fn();
    render(<HITLPanel gate={SAMPLE_GATE} onDecision={onDecision} />);
    await userEvent.click(screen.getByRole("button", { name: "Approve" }));
    expect(onDecision).toHaveBeenCalledWith(
      expect.objectContaining({ gate_id: "gate_abc123", decision: "approve" })
    );
  });

  it("submits edited action on Edit & Approve", async () => {
    const onDecision = vi.fn();
    render(<HITLPanel gate={SAMPLE_GATE} onDecision={onDecision} />);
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
  });

  it("submits reject decision with notes", async () => {
    const onDecision = vi.fn();
    render(<HITLPanel gate={SAMPLE_GATE} onDecision={onDecision} />);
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

describe("EventLogPanel (Radix Tabs & Dialog) & KeyRotationPanel", () => {
  it("updates on new events, switches to Replay tab, and opens/closes Radix Dialog payload", async () => {
    const sampleEvents = [
      {
        event_id: "evt_1",
        seq: 1,
        event_type: "key_rotation",
        agent: "planner",
        message: "Key ****1001 rate-limited; rotating",
        data: { masked_id: "****1001", backoff_s: 8 },
        timestamp: "2026-12-21T02:30:00Z",
      },
    ];
    const { rerender } = render(<EventLogPanel events={[]} />);
    expect(screen.getByText(/Trace stream is standing by/i)).toBeInTheDocument();

    rerender(<EventLogPanel events={sampleEvents} />);
    const rowBtn = screen.getByText(/Key \*\*\*\*1001 rate-limited/i).closest("button");
    await userEvent.click(rowBtn);
    expect(screen.getByRole("dialog")).toBeInTheDocument();
    expect(screen.getByText(/"backoff_s": 8/)).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: /Close/i }));
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();

    await userEvent.click(screen.getByRole("tab", { name: /Replay/i }));
    expect(screen.getByLabelText("Replay transcript")).toBeInTheDocument();
  });

  it("renders masked keys and usage counters", () => {
    render(
      <KeyRotationPanel
        snapshot={{
          model: "gemini-3.5-flash-lite",
          limits_per_key: { rpm: 15 },
          cache: { hits: 2, misses: 3 },
          usage: { total_calls: 5, total_tokens: 900 },
          keys: [
            {
              slot: 1,
              masked_id: "****1001",
              status: "cooling_down",
              total_calls: 2,
              total_rotations: 1,
              cooldown_remaining_s: 8,
            },
          ],
        }}
      />
    );
    expect(screen.getByText(/Cooling Down/i)).toBeInTheDocument();
    expect(screen.getByText("****1001", { exact: false })).toBeInTheDocument();
    expect(screen.getByText("2/5")).toBeInTheDocument();
  });
});

describe("Design-system & accessibility guardrails", () => {
  it("enforces light-theme tokens, focus-visible, svh units, slashed zeros, and no unstyled ReactFlow theme import", () => {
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
