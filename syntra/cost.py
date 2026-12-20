"""Lightweight token and call usage tracker per agent and run."""

from __future__ import annotations

from dataclasses import dataclass, field
from threading import Lock
from typing import Any


@dataclass
class AgentUsage:
    calls: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0

    @property
    def total_tokens(self) -> int:
        return self.prompt_tokens + self.completion_tokens

    def to_dict(self) -> dict[str, int]:
        return {
            "calls": self.calls,
            "prompt_tokens": self.prompt_tokens,
            "completion_tokens": self.completion_tokens,
            "total_tokens": self.total_tokens,
        }


@dataclass
class UsageTracker:
    """Tracks approximate call and token usage per run and per agent (free-tier aware)."""

    _lock: Lock = field(default_factory=Lock, init=False, repr=False)
    _by_run: dict[str, dict[str, AgentUsage]] = field(default_factory=dict, init=False)

    def record(
        self,
        *,
        run_id: str,
        agent: str,
        prompt_tokens: int,
        completion_tokens: int,
    ) -> None:
        with self._lock:
            agents = self._by_run.setdefault(run_id, {})
            bucket = agents.setdefault(agent, AgentUsage())
            bucket.calls += 1
            bucket.prompt_tokens += max(0, int(prompt_tokens))
            bucket.completion_tokens += max(0, int(completion_tokens))

    def snapshot_run(self, run_id: str) -> dict[str, Any]:
        with self._lock:
            agents = self._by_run.get(run_id, {})
            per_agent = {k: v.to_dict() for k, v in agents.items()}
        total_calls = sum(v["calls"] for v in per_agent.values())
        total_tokens = sum(v["total_tokens"] for v in per_agent.values())
        return {
            "run_id": run_id,
            "total_calls": total_calls,
            "total_tokens": total_tokens,
            "by_agent": per_agent,
        }

    def snapshot_all(self) -> dict[str, Any]:
        with self._lock:
            run_ids = list(self._by_run.keys())
            totals: dict[str, AgentUsage] = {}
            for agents in self._by_run.values():
                for agent, usage in agents.items():
                    agg = totals.setdefault(agent, AgentUsage())
                    agg.calls += usage.calls
                    agg.prompt_tokens += usage.prompt_tokens
                    agg.completion_tokens += usage.completion_tokens
        per_agent = {k: v.to_dict() for k, v in totals.items()}
        return {
            "runs_tracked": len(run_ids),
            "total_calls": sum(v["calls"] for v in per_agent.values()),
            "total_tokens": sum(v["total_tokens"] for v in per_agent.values()),
            "by_agent": per_agent,
        }
