"""Orchestrator routing: Planner -> Researcher -> Reviewer -> (HITL Gate) -> Executor."""

from __future__ import annotations

from typing import Any

from syntra.agents import ExecutorAgent, PlannerAgent, ResearcherAgent, ReviewerAgent
from syntra.contracts import AgentMessage, GateDecisionPayload, new_id
from syntra.event_log import EventLog
from syntra.gemini_client import AllKeysExhausted, GeminiClient
from syntra.guards import BudgetExceeded, BudgetGuard, RunBudgets
from syntra.state import RunState, StateStore


class Orchestrator:
    """Single-writer orchestrator coordinating all four Syntra agents."""

    def __init__(
        self,
        client: GeminiClient,
        *,
        event_log: EventLog | None = None,
        state_store: StateStore | None = None,
        hitl_engine: Any | None = None,
        budgets: RunBudgets | None = None,
    ) -> None:
        self.client = client
        self.event_log = event_log or client.event_log or EventLog()
        self.client.event_log = self.event_log
        self.state_store = state_store or StateStore()
        self.hitl_engine = hitl_engine
        self.budgets = budgets or RunBudgets()

        self.planner = PlannerAgent(client, event_log=self.event_log)
        self.researcher = ResearcherAgent(client, event_log=self.event_log)
        self.reviewer = ReviewerAgent(client, event_log=self.event_log)
        self.executor = ExecutorAgent(client, event_log=self.event_log)

    def _record_handoff(self, run_id: str, message: AgentMessage) -> None:
        self.state_store.append_message(run_id, message, writer="orchestrator")
        self.event_log.append(
            run_id=run_id,
            event_type="message_handoff",
            agent=message.from_agent,
            message=f"{message.from_agent} -> {message.to_agent}: {message.type} (risk={message.risk_level})",
            data={
                "message_id": message.id,
                "from_agent": message.from_agent,
                "to_agent": message.to_agent,
                "type": message.type,
                "risk_level": message.risk_level,
                "reasoning": message.reasoning,
                "parent_id": message.parent_id,
            },
        )

    def _set_active(self, run_id: str, agent: str | None, *, steps_taken: int | None = None) -> None:
        updates: dict[str, Any] = {"active_agent": agent}
        if steps_taken is not None:
            updates["steps_taken"] = steps_taken
        self.state_store.update(run_id, writer="orchestrator", **updates)
        self.event_log.append(
            run_id=run_id,
            event_type="state_transition",
            agent=agent or "orchestrator",
            message=f"Active agent set to {agent or 'idle'}",
            data=updates,
        )

    async def run(
        self,
        goal: str,
        *,
        run_id: str | None = None,
        hitl_responder: Any | None = None,
    ) -> RunState:
        rid = run_id or new_id("run")
        guard = BudgetGuard(self.budgets)
        self.state_store.create_run(goal, run_id=rid, writer="orchestrator")
        self.event_log.append(
            run_id=rid,
            event_type="run_started",
            agent="orchestrator",
            message=f"Run started for goal: {goal}",
            data={"goal": goal, "budgets": self.budgets.model_dump()},
        )

        try:
            # 1. Planner
            step = guard.consume_step()
            self._set_active(rid, "planner", steps_taken=step)
            plan_msg = await self.planner.run(run_id=rid, goal=goal)
            self._record_handoff(rid, plan_msg)
            if plan_msg.type == "degraded_fallback":
                return self._finish_degraded(rid, plan_msg.reasoning)
            self.state_store.update(
                rid,
                writer="orchestrator",
                plan=plan_msg.payload,
                risk_level=plan_msg.risk_level,
            )

            # 2. Researcher
            step = guard.consume_step()
            self._set_active(rid, "researcher", steps_taken=step)
            tool_count = guard.consume_tool_call("researcher")
            self.event_log.append(
                run_id=rid,
                event_type="tool_call",
                agent="researcher",
                message="Researcher gathered context findings",
                data={"tool_call_number": tool_count},
            )
            research_msg = await self.researcher.run(
                run_id=rid,
                goal=goal,
                plan_payload=plan_msg.payload,
                parent_id=plan_msg.id,
            )
            self._record_handoff(rid, research_msg)
            if research_msg.type == "degraded_fallback":
                return self._finish_degraded(rid, research_msg.reasoning)
            self.state_store.update(
                rid,
                writer="orchestrator",
                research=research_msg.payload,
                tool_calls_by_agent=dict(guard.tool_calls),
            )

            # 3. Reviewer
            step = guard.consume_step()
            self._set_active(rid, "reviewer", steps_taken=step)
            review_msg = await self.reviewer.run(
                run_id=rid,
                goal=goal,
                plan_payload=plan_msg.payload,
                research_payload=research_msg.payload,
                parent_id=research_msg.id,
            )
            self._record_handoff(rid, review_msg)
            if review_msg.type == "degraded_fallback":
                return self._finish_degraded(rid, review_msg.reasoning)

            review_payload = review_msg.payload
            final_risk = review_payload["risk_level"]
            proposed_action = review_payload["proposed_action"]
            self.state_store.update(
                rid,
                writer="orchestrator",
                review=review_payload,
                risk_level=final_risk,
            )

            # 4. HITL Gate (if engine configured)
            action_to_execute = proposed_action
            gate_parent_id = review_msg.id
            if self.hitl_engine is not None:
                gate_outcome = await self.hitl_engine.evaluate(
                    run_id=rid,
                    risk_level=final_risk,
                    proposed_action=proposed_action,
                    reasoning=review_msg.reasoning,
                    budget_state=guard.snapshot(),
                    reviewer_requires_hitl=bool(review_payload.get("requires_hitl", False)),
                    responder=hitl_responder,
                )
                decision_msg = AgentMessage(
                    from_agent="orchestrator",
                    to_agent="executor" if gate_outcome.decision != "reject" else "orchestrator",
                    type="gate_decision",
                    payload=GateDecisionPayload(
                        gate_id=gate_outcome.gate_id,
                        decision=gate_outcome.decision,
                        decided_by=gate_outcome.decided_by,
                        proposed_action=proposed_action,
                        edited_action=gate_outcome.edited_action,
                        notes=gate_outcome.notes,
                    ).model_dump(),
                    reasoning=gate_outcome.notes or f"HITL gate outcome: {gate_outcome.decision}",
                    risk_level=final_risk,
                    parent_id=review_msg.id,
                )
                self._record_handoff(rid, decision_msg)
                gate_parent_id = decision_msg.id

                if gate_outcome.decision == "reject":
                    self.event_log.append(
                        run_id=rid,
                        event_type="run_rejected",
                        agent="orchestrator",
                        message=f"Run rejected at HITL gate by {gate_outcome.decided_by}",
                        data={"gate_id": gate_outcome.gate_id, "notes": gate_outcome.notes},
                    )
                    return self.state_store.update(
                        rid,
                        writer="orchestrator",
                        status="rejected",
                        active_agent=None,
                        pending_gate=None,
                        stop_reason=gate_outcome.notes or "Rejected by human operator",
                    )

                if gate_outcome.decision == "edit" and gate_outcome.edited_action:
                    action_to_execute = gate_outcome.edited_action

            # 5. Executor
            step = guard.consume_step()
            self._set_active(rid, "executor", steps_taken=step)
            exec_msg = await self.executor.run(
                run_id=rid,
                approved_action=action_to_execute,
                risk_level=final_risk,
                research_payload=research_msg.payload,
                parent_id=gate_parent_id,
            )
            self._record_handoff(rid, exec_msg)
            if exec_msg.type == "degraded_fallback":
                return self._finish_degraded(rid, exec_msg.reasoning)

            self.event_log.append(
                run_id=rid,
                event_type="run_completed",
                agent="orchestrator",
                message="Run completed cleanly through Executor",
                data={"steps_used": guard.steps_used, "risk_level": final_risk},
            )
            return self.state_store.update(
                rid,
                writer="orchestrator",
                status="completed",
                active_agent=None,
                execution=exec_msg.payload,
                pending_gate=None,
            )

        except BudgetExceeded as exc:
            self.event_log.append(
                run_id=rid,
                event_type="budget_exceeded",
                agent="orchestrator",
                message=exc.reason,
                data={"guard": exc.guard, "limit": exc.limit, "actual": exc.actual},
            )
            return self.state_store.update(
                rid,
                writer="orchestrator",
                status="stopped_budget",
                active_agent=None,
                stop_reason=exc.reason,
            )
        except AllKeysExhausted as exc:
            self.event_log.append(
                run_id=rid,
                event_type="degraded_fallback",
                agent="orchestrator",
                message="Paused safely because all Gemini API keys are exhausted.",
                data={"error": str(exc), "attempts": exc.attempts},
            )
            return self.state_store.update(
                rid,
                writer="orchestrator",
                status="degraded",
                active_agent=None,
                stop_reason=str(exc),
            )
        except Exception as exc:
            self.event_log.append(
                run_id=rid,
                event_type="run_failed",
                agent="orchestrator",
                message=f"Run failed: {exc}",
                data={"error": str(exc)},
            )
            return self.state_store.update(
                rid,
                writer="orchestrator",
                status="failed",
                active_agent=None,
                stop_reason=str(exc),
            )

    def _finish_degraded(self, run_id: str, reason: str) -> RunState:
        return self.state_store.update(
            run_id,
            writer="orchestrator",
            status="degraded",
            active_agent=None,
            stop_reason=reason,
        )
