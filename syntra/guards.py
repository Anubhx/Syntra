"""Hard step, tool-call, and wall-clock timeout guards enforced by the Orchestrator."""

from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass
from typing import Awaitable, TypeVar

from pydantic import BaseModel, ConfigDict, Field


class RunLimitReached(RuntimeError):
    """This account can't start or resume work right now. `kind` is "minute", "running" or "day"."""

    def __init__(self, kind: str) -> None:
        self.kind = kind
        super().__init__(kind)


@dataclass(frozen=True)
class RunLimits:
    """What one account may do. Counted from stored runs, so it holds however many servers there are."""

    per_minute: int = 8
    running: int = 3
    per_day: int = 50


class BudgetExceeded(RuntimeError):
    """Raised when a run exceeds a configured step, tool-call, or timeout guard."""

    def __init__(self, guard: str, limit: float | int, actual: float | int, reason: str) -> None:
        self.guard = guard
        self.limit = limit
        self.actual = actual
        self.reason = reason
        super().__init__(reason)


T = TypeVar("T")


class RunBudgets(BaseModel):
    model_config = ConfigDict(extra="forbid")

    max_steps: int = Field(default=12, ge=1)
    max_tool_calls_per_agent: int = Field(default=5, ge=0)
    max_reruns_per_node: int = Field(default=3, ge=0)
    wall_clock_timeout_s: float = Field(default=60.0, gt=0.0)


class BudgetGuard:
    """Tracks resource usage for one run and raises BudgetExceeded on breach."""

    def __init__(self, budgets: RunBudgets | None = None, *, clock=time.monotonic) -> None:
        self.budgets = budgets or RunBudgets()
        self._clock = clock
        self._started_at = self._clock()
        self.steps_used = 0
        self.tool_calls: dict[str, int] = {}
        self.reruns_by_node: dict[str, int] = {}
        self._paused_at: float | None = None

    def left_s(self) -> float:
        return max(0.0, self.budgets.wall_clock_timeout_s - self.elapsed_s())

    async def within(self, work: Awaitable[T]) -> T:
        """Await one model or search call, but never past the run's time limit."""
        left = self.budgets.wall_clock_timeout_s - self.elapsed_s()
        try:
            return await asyncio.wait_for(work, max(left, 0))
        except TimeoutError:
            self.check_timeout()  # raises BudgetExceeded if it was the run's limit
            raise  # otherwise the call itself timed out

    def restart_clock(self) -> None:
        """A person just decided. The next stretch of work gets its own time, as it does after a restart."""
        self._started_at = self._clock()
        self._paused_at = None

    def pause(self) -> None:
        """Stop the clock while a person is deciding: their time is not the run's time."""
        self._paused_at = self._clock()

    def resume(self) -> None:
        if self._paused_at is not None:
            self._started_at += self._clock() - self._paused_at
            self._paused_at = None

    def elapsed_s(self) -> float:
        return max(0.0, self._clock() - self._started_at)

    def check_timeout(self) -> None:
        elapsed = self.elapsed_s()
        if elapsed >= self.budgets.wall_clock_timeout_s:
            raise BudgetExceeded(
                guard="wall_clock_timeout_s",
                limit=self.budgets.wall_clock_timeout_s,
                actual=round(elapsed, 3),
                reason=(
                    f"Run exceeded wall_clock_timeout_s={self.budgets.wall_clock_timeout_s} "
                    f"(elapsed={elapsed:.3f}s)."
                ),
            )

    def consume_step(self) -> int:
        self.check_timeout()
        next_step = self.steps_used + 1
        if next_step > self.budgets.max_steps:
            raise BudgetExceeded(
                guard="max_steps",
                limit=self.budgets.max_steps,
                actual=next_step,
                reason=f"Run exceeded max_steps={self.budgets.max_steps}.",
            )
        self.steps_used = next_step
        return self.steps_used

    def consume_tool_call(self, agent: str) -> int:
        self.check_timeout()
        next_count = self.tool_calls.get(agent, 0) + 1
        if next_count > self.budgets.max_tool_calls_per_agent:
            raise BudgetExceeded(
                guard="max_tool_calls_per_agent",
                limit=self.budgets.max_tool_calls_per_agent,
                actual=next_count,
                reason=(
                    f"Agent '{agent}' exceeded max_tool_calls_per_agent="
                    f"{self.budgets.max_tool_calls_per_agent}."
                ),
            )
        self.tool_calls[agent] = next_count
        return next_count

    def consume_rerun(self, node_id: str) -> int:
        self.check_timeout()
        next_count = self.reruns_by_node.get(node_id, 0) + 1
        if next_count > self.budgets.max_reruns_per_node:
            raise BudgetExceeded(
                guard="max_reruns_per_node",
                limit=self.budgets.max_reruns_per_node,
                actual=next_count,
                reason=(
                    "This step has been revised the maximum number of times — "
                    "try rephrasing your feedback or starting a new run."
                ),
            )
        self.reruns_by_node[node_id] = next_count
        return next_count

    def snapshot(self) -> dict[str, object]:
        return {
            "steps_used": self.steps_used,
            "max_steps": self.budgets.max_steps,
            "tool_calls": dict(self.tool_calls),
            "max_tool_calls_per_agent": self.budgets.max_tool_calls_per_agent,
            "reruns_by_node": dict(self.reruns_by_node),
            "max_reruns_per_node": self.budgets.max_reruns_per_node,
            "elapsed_s": round(self.elapsed_s(), 3),
            "wall_clock_timeout_s": self.budgets.wall_clock_timeout_s,
        }
