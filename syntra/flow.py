"""FlowDefinition model and strict DAG + HITL-before-executor validator."""

from __future__ import annotations

import json
from collections import deque
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

AgentRegistryType = Literal["planner", "researcher", "reviewer", "executor"]

AGENT_REGISTRY: dict[str, dict[str, str]] = {
    "planner": {
        "label": "Planner",
        "description": "Splits a user goal into ordered, risk-tagged steps.",
    },
    "researcher": {
        "label": "Researcher",
        "description": "Gathers facts, constraints, and evidence with confidence scores.",
    },
    "reviewer": {
        "label": "Reviewer (HITL Gate)",
        "description": "Scores risk, verifies claims, and triggers HITL approval before execution.",
    },
    "executor": {
        "label": "Executor",
        "description": "Runs the approved or edited action idempotently.",
    },
}


class FlowValidationError(ValueError):
    """Raised when a FlowDefinition violates DAG or HITL-before-executor invariants."""


class FlowPosition(BaseModel):
    model_config = ConfigDict(extra="forbid")

    x: float = 0.0
    y: float = 0.0


class FlowNode(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str = Field(..., min_length=1, max_length=64)
    agent_type: AgentRegistryType
    position: FlowPosition = Field(default_factory=FlowPosition)
    manual_checkpoint: bool = False
    config: dict[str, Any] = Field(default_factory=dict)

    @field_validator("config")
    @classmethod
    def small_config(cls, value: dict[str, Any]) -> dict[str, Any]:
        if len(json.dumps(value)) > 2000:
            raise ValueError("Step settings are too large.")
        return value


class FlowEdge(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str = Field(..., min_length=1, max_length=96)
    source: str = Field(..., min_length=1, max_length=64)
    target: str = Field(..., min_length=1, max_length=64)


class FlowDefinition(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version: int = Field(default=1, ge=1)
    nodes: list[FlowNode] = Field(..., min_length=1, max_length=12)  # a run has 12 steps at most
    edges: list[FlowEdge] = Field(default_factory=list, max_length=60)


def default_flow_definition() -> FlowDefinition:
    """Default 4-node pipeline: Planner -> Researcher -> Reviewer -> Executor."""
    return FlowDefinition(
        version=1,
        nodes=[
            FlowNode(id="planner", agent_type="planner", position=FlowPosition(x=0, y=24)),
            FlowNode(id="researcher", agent_type="researcher", position=FlowPosition(x=264, y=24)),
            FlowNode(id="reviewer", agent_type="reviewer", position=FlowPosition(x=528, y=24)),
            FlowNode(id="executor", agent_type="executor", position=FlowPosition(x=792, y=24)),
        ],
        edges=[
            FlowEdge(id="e-planner-researcher", source="planner", target="researcher"),
            FlowEdge(id="e-researcher-reviewer", source="researcher", target="reviewer"),
            FlowEdge(id="e-reviewer-executor", source="reviewer", target="executor"),
        ],
    )


def validate_flow(flow: FlowDefinition) -> list[str]:
    """Validate DAG connectivity, single entry node, acyclicity, and HITL-before-executor.

    Returns the validated topological execution order (list of node IDs).
    """
    node_map: dict[str, FlowNode] = {}
    for node in flow.nodes:
        if node.id in node_map:
            raise FlowValidationError(f"Duplicate node id '{node.id}'.")
        node_map[node.id] = node

    adj: dict[str, list[str]] = {nid: [] for nid in node_map}
    rev: dict[str, list[str]] = {nid: [] for nid in node_map}
    in_deg: dict[str, int] = {nid: 0 for nid in node_map}
    undirected: dict[str, set[str]] = {nid: set() for nid in node_map}

    for edge in flow.edges:
        if edge.source not in node_map or edge.target not in node_map:
            raise FlowValidationError(
                f"Edge '{edge.id}' references unknown node ({edge.source!r} -> {edge.target!r})."
            )
        if edge.source == edge.target:
            raise FlowValidationError(f"Self-loop detected on node '{edge.source}'.")
        adj[edge.source].append(edge.target)
        rev[edge.target].append(edge.source)
        in_deg[edge.target] += 1
        undirected[edge.source].add(edge.target)
        undirected[edge.target].add(edge.source)

    # 1. Single entry node (in_degree == 0)
    entries = [nid for nid, deg in in_deg.items() if deg == 0]
    if len(entries) != 1:
        raise FlowValidationError(
            f"Flow must have exactly one entry node (found {len(entries)}: {entries})."
        )
    entry_id = entries[0]

    # 2. Connected DAG (no orphan nodes)
    visited: set[str] = set()
    q = deque([entry_id])
    while q:
        cur = q.popleft()
        if cur in visited:
            continue
        visited.add(cur)
        for nxt in undirected[cur]:
            if nxt not in visited:
                q.append(nxt)
    if len(visited) != len(node_map):
        orphans = sorted(set(node_map.keys()) - visited)
        raise FlowValidationError(f"Flow contains orphan/disconnected node(s): {orphans}.")

    # 3. Acyclic (Kahn's topological sort)
    in_deg_copy = dict(in_deg)
    tq = deque([entry_id])
    topo: list[str] = []
    while tq:
        cur = tq.popleft()
        topo.append(cur)
        for nxt in adj[cur]:
            in_deg_copy[nxt] -= 1
            if in_deg_copy[nxt] == 0:
                tq.append(nxt)
    if len(topo) != len(node_map):
        raise FlowValidationError("Flow contains a cycle; graphs must be a DAG.")

    # 4. NON-NEGOTIABLE INVARIANT: every path from entry to any `executor` node
    #    must pass through at least one `reviewer` (HITL gate) node upstream.
    def has_unreviewed_path(target_id: str) -> bool:
        stack = [entry_id]
        seen_unreviewed: set[str] = set()
        while stack:
            cur = stack.pop()
            if cur in seen_unreviewed:
                continue
            seen_unreviewed.add(cur)
            if cur == target_id:
                return True
            if node_map[cur].agent_type == "reviewer":
                # This path passed through a HITL reviewer gate; stop expanding.
                continue
            for nxt in adj[cur]:
                stack.append(nxt)
        return False

    for node in flow.nodes:
        if node.agent_type == "executor":
            if has_unreviewed_path(node.id):
                raise FlowValidationError(
                    f"Executor node '{node.id}' has a path that skips a Reviewer/HITL gate. "
                    "Every path to an executor must pass through a reviewer node first."
                )

    return topo
