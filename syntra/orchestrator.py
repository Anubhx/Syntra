"""Generic DAG-driven Orchestrator with manual checkpoints & feedback-driven reruns."""

from __future__ import annotations

from typing import Any

from syntra.agents import ExecutorAgent, PlannerAgent, ResearcherAgent, ReviewerAgent
from syntra.contracts import AgentMessage, GateDecisionPayload, new_id, validate_deliverable_shape
from syntra.event_log import EventLog
from syntra.flow import (
    FlowDefinition,
    FlowValidationError,
    default_flow_definition,
    validate_flow,
)
from syntra.gemini_client import AllKeysExhausted, GeminiClient
from syntra.guards import BudgetExceeded, BudgetGuard, RunBudgets
from syntra.link_check import JOB_GOAL, LinkChecker, plain_goal, usable
from syntra.search_tool import JOB_SITES
from syntra.security import scrub_secrets_from_text, wrap_untrusted_data
from syntra.state import RunState, StateStore


class Orchestrator:
    """Single-writer orchestrator walking a validated FlowDefinition DAG."""

    def __init__(
        self,
        client: GeminiClient,
        *,
        event_log: EventLog | None = None,
        state_store: StateStore | None = None,
        hitl_engine: Any | None = None,
        budgets: RunBudgets | None = None,
        verifier: Any | None = None,
        search_tool: Any | None = None,
        link_checker: LinkChecker | None = None,
    ) -> None:
        self.client = client
        self.event_log = event_log or client.event_log or EventLog()
        self.client.event_log = self.event_log
        self.state_store = state_store or StateStore()
        self.hitl_engine = hitl_engine
        self.budgets = budgets or RunBudgets()
        self.verifier = verifier
        self.search_tool = search_tool
        self.link_checker = link_checker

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

    def _mark_superseded(
        self,
        run_id: str,
        node_ids_to_supersede: list[str],
        latest_msg_by_node: dict[str, str],
        reason: str,
    ) -> None:
        for nid in node_ids_to_supersede:
            old_id = latest_msg_by_node.get(nid)
            if old_id:
                self.event_log.append(
                    run_id=run_id,
                    event_type="state_transition",
                    agent="orchestrator",
                    message=f"Output from node '{nid}' superseded by revision rerun",
                    data={
                        "node_id": nid,
                        "superseded_message_id": old_id,
                        "superseded_by": f"pending_rerun:{nid}",
                        "reason": reason,
                    },
                )

    async def run(
        self,
        goal: str,
        *,
        run_id: str | None = None,
        flow: FlowDefinition | None = None,
        hitl_responder: Any | None = None,
        untrusted_flagged: bool = False,
        resume_outcome: Any | None = None,
    ) -> RunState:
        """Walk the flow. With `resume_outcome`, continue a saved run from its gate decision."""
        active_flow = flow or default_flow_definition()
        topo_order = validate_flow(active_flow)
        node_map = {n.id: n for n in active_flow.nodes}
        flow_dict = active_flow.model_dump(mode="json")

        rid = run_id or new_id("run")
        guard = BudgetGuard(self.budgets)
        try:
            self.state_store.get(rid)
            self.state_store.update(rid, writer="orchestrator", flow_definition=flow_dict)
        except KeyError:
            self.state_store.create_run(
                goal,
                run_id=rid,
                flow_definition=flow_dict,
                writer="orchestrator",
            )

        saved = self.state_store.get(rid) if resume_outcome is not None else None
        if saved is None:
            self.event_log.append(
                run_id=rid,
                event_type="run_started",
                agent="orchestrator",
                message=f"Run started for goal: {goal}",
                data={
                    "goal": goal,
                    "budgets": self.budgets.model_dump(),
                    "flow_version": active_flow.version,
                    "execution_order": topo_order,
                    "untrusted_flagged": untrusted_flagged,
                },
            )

        plan_payload: dict[str, Any] = {"goal": goal, "steps": [], "assumptions": [], "overall_risk_level": "low"}
        research_payload: dict[str, Any] = {"findings": [], "open_questions": [], "tool_calls_used": 0}
        raw_evidence: list[dict[str, Any]] = []
        left_out: list[dict[str, Any]] = []
        is_grounded = True
        last_msg_id: str | None = None
        action_to_execute = goal
        final_risk = "low"
        verification_summary: dict[str, Any] | None = None
        latest_msg_by_node: dict[str, str] = {}
        feedback_by_node: dict[str, str] = {}
        revisions: list[dict[str, Any]] = []
        revision_num = 1

        try:
            idx = 0
            if saved is not None:
                ctx = resume_outcome.context
                node_id = ctx.node_id or next(n.id for n in active_flow.nodes if n.agent_type == "reviewer")
                idx = topo_order.index(node_id)
                plan_payload = saved.plan or plan_payload
                research_payload = saved.research or research_payload
                raw_evidence = usable(saved.raw_evidence)
                left_out = [e for e in saved.raw_evidence if e not in raw_evidence]
                is_grounded = saved.grounded
                verification_summary = saved.verification
                final_risk = (saved.review or {}).get("risk_level", ctx.risk_level)
                action_to_execute = (saved.review or {}).get("proposed_action", ctx.proposed_action)
                last_msg_id = saved.messages[-1].id if saved.messages else None
                revisions = list(saved.revisions)
                revision_num = len(revisions) + 1
                guard.steps_used = saved.steps_taken
                guard.tool_calls = dict(saved.tool_calls_by_agent)
                for rev in revisions:
                    target = rev["rerun_from"]
                    guard.reruns_by_node[target] = guard.reruns_by_node.get(target, 0) + 1
                for nid in topo_order[: idx + 1]:
                    for message in saved.messages:
                        if message.from_agent == node_map[nid].agent_type:
                            latest_msg_by_node[nid] = message.id

                last_msg_id = self._record_decision(
                    rid, resume_outcome, ctx.proposed_action, ctx.risk_level, last_msg_id
                )
                if resume_outcome.decision == "reject":
                    return self._finish_rejected(rid, resume_outcome)
                if resume_outcome.decision == "edit":
                    action_to_execute = resume_outcome.edited_action
                if resume_outcome.decision == "send_back":
                    idx, revision = self._send_back(
                        rid, resume_outcome, node_id, idx, topo_order, guard,
                        latest_msg_by_node, feedback_by_node, revisions, revision_num,
                    )
                    revision_num = revision
                else:
                    idx += 1
                    self.state_store.update(rid, writer="orchestrator", status="running", pending_gate=None)

            while idx < len(topo_order):
                node_id = topo_order[idx]
                node = node_map[node_id]
                step = guard.consume_step()
                self._set_active(rid, node.agent_type, steps_taken=step)

                feedback_block = ""
                if node_id in feedback_by_node:
                    feedback_block = "\n\n" + wrap_untrusted_data("human_feedback", feedback_by_node.pop(node_id))

                node_proposed_action = action_to_execute
                node_reasoning = ""
                node_risk = final_risk
                reviewer_requires_hitl = False

                if node.agent_type == "planner":
                    msg = await guard.within(
                        self.planner.run(run_id=rid, goal=f"{goal}{feedback_block}", parent_id=last_msg_id)
                    )
                    self._record_handoff(rid, msg)
                    if msg.type == "degraded_fallback":
                        return self._finish_degraded(rid, msg.reasoning)
                    plan_payload = msg.payload
                    final_risk = msg.risk_level
                    last_msg_id = msg.id
                    latest_msg_by_node[node_id] = msg.id
                    node_proposed_action = f"Proceed with plan ({len(plan_payload.get('steps', []))} steps)"
                    node_reasoning = msg.reasoning
                    node_risk = msg.risk_level
                    self.state_store.update(rid, writer="orchestrator", plan=plan_payload, risk_level=final_risk)

                elif node.agent_type == "researcher":
                    tool_count = guard.consume_tool_call("researcher")
                    if self.search_tool is not None:
                        check_links = self.link_checker is not None and self.link_checker.applies(plan_payload)
                        query = plain_goal(goal)
                        recent = check_links and bool(JOB_GOAL.search(query))
                        search_args = {"recent": True} if recent else {}
                        search_resp = await guard.within(self.search_tool.search(query, run_id=rid, **search_args))
                        raw_evidence = [r.model_dump() for r in search_resp.results]
                        is_grounded = search_resp.grounded
                        left_out = []
                        if check_links and raw_evidence:

                            async def search_more(query: str) -> list[dict[str, Any]]:
                                if recent:
                                    found = await self.search_tool.search(query, run_id=rid, recent=True, sites=JOB_SITES)
                                else:
                                    found = await self.search_tool.search(f"{query} official site", run_id=rid)
                                return [r.model_dump() for r in found.results]

                            # Three model calls still have to fit after this.
                            raw_evidence, left_out = await guard.within(
                                self.link_checker.refine(
                                    query, raw_evidence, run_id=rid, more=search_more, seconds=min(18.0, guard.left_s() - 16.0)
                                )
                            )
                        self.state_store.update(
                            rid,
                            writer="orchestrator",
                            raw_evidence=raw_evidence + left_out,
                            grounded=is_grounded,
                        )
                        if left_out and not raw_evidence:
                            return self._finish_degraded(rid, self._nothing_open(goal, left_out))
                    self.event_log.append(
                        run_id=rid,
                        event_type="tool_call",
                        agent="researcher",
                        message="Researcher gathered context findings",
                        data={
                            "tool_call_number": tool_count,
                            "node_id": node_id,
                            "raw_evidence_count": len(raw_evidence),
                            "grounded": is_grounded,
                        },
                    )
                    effective_goal = f"{goal}{feedback_block}"
                    msg = await guard.within(
                        self.researcher.run(
                            run_id=rid,
                            goal=effective_goal,
                            plan_payload=plan_payload,
                            raw_evidence=raw_evidence,
                            parent_id=last_msg_id,
                        )
                    )
                    self._record_handoff(rid, msg)
                    if msg.type == "degraded_fallback":
                        return self._finish_degraded(rid, msg.reasoning)
                    research_payload = msg.payload
                    last_msg_id = msg.id
                    latest_msg_by_node[node_id] = msg.id
                    node_proposed_action = f"Proceed with {len(research_payload.get('findings', []))} gathered findings"
                    node_reasoning = msg.reasoning
                    node_risk = msg.risk_level
                    self.state_store.update(
                        rid,
                        writer="orchestrator",
                        research=research_payload,
                        tool_calls_by_agent=dict(guard.tool_calls),
                    )

                elif node.agent_type == "reviewer":
                    msg = await guard.within(
                        self.reviewer.run(
                            run_id=rid,
                            goal=f"{goal}{feedback_block}",
                            plan_payload=plan_payload,
                            research_payload=research_payload,
                            parent_id=last_msg_id,
                        )
                    )
                    self._record_handoff(rid, msg)
                    if msg.type == "degraded_fallback":
                        return self._finish_degraded(rid, msg.reasoning)

                    review_payload = msg.payload
                    final_risk = review_payload["risk_level"]
                    action_to_execute = review_payload["proposed_action"]
                    last_msg_id = msg.id
                    latest_msg_by_node[node_id] = msg.id
                    node_proposed_action = action_to_execute
                    node_reasoning = msg.reasoning
                    node_risk = final_risk
                    # A goal that tried to steer the agents is never waved through on the agents' own say.
                    reviewer_requires_hitl = bool(review_payload.get("requires_hitl", False)) or untrusted_flagged
                    self.state_store.update(
                        rid,
                        writer="orchestrator",
                        review=review_payload,
                        risk_level=final_risk,
                    )

                    if self.verifier is not None:
                        verification_summary = self.verifier.verify(
                            run_id=rid,
                            draft_text=action_to_execute,
                            raw_evidence=raw_evidence,
                        )
                        self.state_store.update(
                            rid,
                            writer="orchestrator",
                            verification=verification_summary,
                        )

                elif node.agent_type == "executor":
                    msg = await guard.within(
                        self.executor.run(
                            run_id=rid,
                            approved_action=f"{action_to_execute}{feedback_block}",
                            risk_level=final_risk,
                            research_payload=research_payload,
                            raw_evidence=raw_evidence,
                            plan_payload=plan_payload,
                            parent_id=last_msg_id,
                        )
                    )
                    self._record_handoff(rid, msg)
                    if msg.type == "degraded_fallback":
                        return self._finish_degraded(rid, msg.reasoning)
                    last_msg_id = msg.id
                    latest_msg_by_node[node_id] = msg.id
                    exec_payload = dict(msg.payload)
                    nothing_found = "Couldn't find specific company listings matching this request."
                    link_result: dict[str, Any] | None = None
                    if self.link_checker is not None and self.link_checker.applies(plan_payload) and any(
                        "link_status" in e for e in raw_evidence
                    ):
                        items, summary, link_result = self.link_checker.enforce(
                            goal, exec_payload.get("items") or [], plan_payload.get("required_item_fields") or [], raw_evidence, left_out
                        )
                        exec_payload["items"], exec_payload["result_summary"] = items, summary
                        nothing_found = self._nothing_open(goal, left_out)

                    # Hard-boundary deliverable-shape validation (Stage 13c)
                    try:
                        validate_deliverable_shape(plan_payload, exec_payload)
                    except ValueError as val_exc:
                        honest_msg = nothing_found
                        self.event_log.append(
                            run_id=rid,
                            event_type="deliverable_validation_failed",
                            agent="executor",
                            message=str(val_exc),
                            data={"reason": str(val_exc), "deliverable_type": plan_payload.get("deliverable_type")},
                        )
                        exec_payload["status"] = "failed"
                        exec_payload["grounded"] = False
                        exec_payload["result_summary"] = honest_msg
                        self.state_store.update(
                            rid,
                            writer="orchestrator",
                            execution=exec_payload,
                            grounded=False,
                            status="degraded",
                            active_agent=None,
                            stop_reason=honest_msg,
                        )
                        return self.state_store.get(rid)

                    if link_result is not None:
                        self.state_store.update(rid, writer="orchestrator", verification=link_result)
                    elif self.verifier is not None and verification_summary is not None:
                        exec_check = self.verifier.verify(
                            run_id=rid,
                            draft_text=exec_payload.get("result_summary", ""),
                            raw_evidence=raw_evidence,
                        )
                        exec_payload["result_summary"] = exec_check["final_text"]
                        self.state_store.update(rid, writer="orchestrator", verification=exec_check)
                    node_proposed_action = exec_payload.get("result_summary", action_to_execute)
                    node_reasoning = msg.reasoning
                    node_risk = msg.risk_level
                    self.state_store.update(rid, writer="orchestrator", execution=exec_payload)

                # Gate evaluation: automatic (on reviewer) OR user-placed manual_checkpoint on ANY node
                if self.hitl_engine is not None and (node.agent_type == "reviewer" or node.manual_checkpoint):
                    upstream = topo_order[: idx + 1]
                    budget_state = guard.snapshot()
                    guard.pause()
                    gate_outcome = await self.hitl_engine.evaluate(
                        run_id=rid,
                        risk_level=node_risk,
                        proposed_action=node_proposed_action,
                        reasoning=node_reasoning,
                        budget_state=budget_state,
                        reviewer_requires_hitl=reviewer_requires_hitl,
                        force_gate=bool(node.manual_checkpoint),
                        node_id=node_id,
                        upstream_nodes=upstream,
                        responder=hitl_responder,
                    )
                    guard.resume()
                    if gate_outcome.decision != "auto_pass":
                        guard.restart_clock()
                        last_msg_id = self._record_decision(
                            rid, gate_outcome, node_proposed_action, node_risk, last_msg_id
                        )

                    if gate_outcome.decision == "reject":
                        return self._finish_rejected(rid, gate_outcome)

                    if gate_outcome.decision == "edit" and gate_outcome.edited_action:
                        action_to_execute = gate_outcome.edited_action

                    if gate_outcome.decision == "send_back":
                        idx, revision_num = self._send_back(
                            rid, gate_outcome, node_id, idx, topo_order, guard,
                            latest_msg_by_node, feedback_by_node, revisions, revision_num,
                        )
                        continue

                idx += 1

            self.event_log.append(
                run_id=rid,
                event_type="run_completed",
                agent="orchestrator",
                message="Run completed cleanly through FlowDefinition DAG",
                data={"steps_used": guard.steps_used, "risk_level": final_risk, "flow_version": active_flow.version},
            )
            return self.state_store.update(
                rid,
                writer="orchestrator",
                status="completed",
                active_agent=None,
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
                stop_reason=(
                    "This run took too long, so it was stopped. What was found so far is kept. You can run it again."
                    if exc.guard == "wall_clock_timeout_s"
                    else exc.reason
                ),
            )
        except AllKeysExhausted as exc:
            safe_err = scrub_secrets_from_text(str(exc))
            self.event_log.append(
                run_id=rid,
                event_type="degraded_fallback",
                agent="orchestrator",
                message="Paused safely because all Gemini API keys are exhausted.",
                data={"error": safe_err, "attempts": exc.attempts},
            )
            return self.state_store.update(
                rid,
                writer="orchestrator",
                status="degraded",
                active_agent=None,
                stop_reason="The AI service has no capacity left right now. Try again in a few minutes.",
            )
        except FlowValidationError:
            raise
        except Exception as exc:
            safe_err = scrub_secrets_from_text(str(exc))
            self.event_log.append(
                run_id=rid,
                event_type="run_failed",
                agent="orchestrator",
                message=f"Run failed: {safe_err}",
                data={"error": safe_err},
            )
            return self.state_store.update(
                rid,
                writer="orchestrator",
                status="failed",
                active_agent=None,
                stop_reason="The AI request failed, so this run stopped here. The activity log has the details.",
            )

    def _record_decision(
        self, run_id: str, outcome: Any, proposed_action: str, risk: str, parent_id: str | None
    ) -> str:
        message = AgentMessage(
            from_agent="orchestrator",
            to_agent="executor" if outcome.decision in ("approve", "edit") else "orchestrator",
            type="gate_decision",
            payload=GateDecisionPayload(
                gate_id=outcome.gate_id,
                decision="reject" if outcome.decision == "send_back" else outcome.decision,
                decided_by=outcome.decided_by,
                proposed_action=proposed_action,
                edited_action=outcome.edited_action,
                notes=outcome.notes or outcome.feedback,
            ).model_dump(),
            reasoning=outcome.feedback or outcome.notes or f"HITL gate outcome: {outcome.decision}",
            risk_level=risk,
            parent_id=parent_id,
        )
        self._record_handoff(run_id, message)
        return message.id

    def _finish_rejected(self, run_id: str, outcome: Any) -> RunState:
        self.event_log.append(
            run_id=run_id,
            event_type="run_rejected",
            agent="orchestrator",
            message=f"Run rejected at HITL gate by {outcome.decided_by_email or outcome.decided_by}",
            data={"gate_id": outcome.gate_id, "notes": outcome.notes},
        )
        return self.state_store.update(
            run_id,
            writer="orchestrator",
            status="rejected",
            active_agent=None,
            pending_gate=None,
            stop_reason=outcome.notes or "Rejected by human operator",
        )

    def _send_back(
        self,
        run_id: str,
        outcome: Any,
        node_id: str,
        idx: int,
        topo_order: list[str],
        guard: BudgetGuard,
        latest_msg_by_node: dict[str, str],
        feedback_by_node: dict[str, str],
        revisions: list[dict[str, Any]],
        revision_num: int,
    ) -> tuple[int, int]:
        """Record a revision and return the node index to rerun from."""
        target_id = outcome.rerun_from or node_id
        if target_id not in topo_order:
            target_id = node_id
        guard.consume_rerun(target_id)
        target_idx = topo_order.index(target_id)
        self._mark_superseded(run_id, topo_order[target_idx : idx + 1], latest_msg_by_node, outcome.feedback)
        revision_num += 1
        revisions.append(
            {
                "revision": revision_num,
                "sent_back_from": node_id,
                "rerun_from": target_id,
                "feedback": outcome.feedback,
            }
        )
        feedback_by_node[target_id] = outcome.feedback
        self.state_store.update(
            run_id,
            writer="orchestrator",
            revisions=list(revisions),
            status="running",
            pending_gate=None,
        )
        return target_idx, revision_num

    @staticmethod
    def _nothing_open(goal: str, left_out: list[dict[str, Any]]) -> str:
        noun = "openings" if JOB_GOAL.search(plain_goal(goal)) else "results"
        return (
            f"No {noun} that are still open were found. {len(left_out)} {'link was' if len(left_out) == 1 else 'links were'} "
            "opened and left out because they were closed, expired or unsuitable. Try a wider search."
        )

    def _finish_degraded(self, run_id: str, reason: str) -> RunState:
        return self.state_store.update(
            run_id,
            writer="orchestrator",
            status="degraded",
            active_agent=None,
            stop_reason=reason,
        )
