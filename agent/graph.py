"""Wire the refund graph and bound the number of work steps."""

from asyncio import to_thread
from collections.abc import Awaitable, Callable
from inspect import isawaitable

from langchain_core.runnables import RunnableConfig
from langchain_core.runnables.config import set_config_context
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph

from agent.approval import approval_gate, wait_for_approval
from agent.nodes import (
    GraphDeps, draft_resolution, escalate, execute_actions, gather_evidence, hard_rule_check,
    needs_info, parse_intent, verify_grounding,
)
from agent.state import AgentState
from core.contracts import ApprovalStatus, AuditEvent, AuditEventType
from domain.refunds.contracts import EscalationReason, ResolveStatus

_Work = Callable[[AgentState], AgentState | Awaitable[AgentState]]


def _bounded(node: _Work, name: str, limit: int) -> Callable[[AgentState], Awaitable[AgentState]]:
    async def run(state: AgentState) -> AgentState:
        state = state.copy()
        steps = state.get("step_count", 0)
        state["step_count"] = steps
        if steps >= limit:
            state["escalation_reasons"] = [
                *state.get("escalation_reasons", []), EscalationReason.STEP_LIMIT,
            ]
            state["audit_events"] = [
                *state.get("audit_events", []),
                AuditEvent(request_id=state["request"].request_id, type=AuditEventType.ESCALATED,
                           actor="agent", payload={"node": name, "reason": "step_limit"}),
            ]
            return state
        state["step_count"] = steps + 1
        update = node(state)
        return await update if isawaitable(update) else update

    return run


def _after_parse(state: AgentState) -> str:
    reasons = state.get("escalation_reasons", [])
    if EscalationReason.STEP_LIMIT in reasons or EscalationReason.TOOL_FAILURE in reasons:
        return "escalate"
    return "needs_info" if state.get("early_needs_info") else "gather_evidence"


def _after_evidence(state: AgentState) -> str:
    if EscalationReason.STEP_LIMIT in state.get("escalation_reasons", []):
        return "escalate"
    return "hard_rule_check"


def _after_risk(state: AgentState) -> str:
    if state.get("escalation_reasons"):
        return "escalate"
    return "needs_info" if state.get("missing_info") else "draft_resolution"


def _after_verify(state: AgentState) -> str:
    if state.get("escalation_reasons"):
        return "escalate"
    return "approval_gate" if state["verifier"].passed else "draft_resolution"


def _after_work(next_node: str) -> Callable[[AgentState], str]:
    def route(state: AgentState) -> str:
        return "escalate" if state.get("escalation_reasons") else next_node

    return route


def build_graph(deps: GraphDeps, checkpointer: BaseCheckpointSaver | None = None) -> CompiledStateGraph:
    """Compile the async refund graph with injected services."""
    if deps.step_limit < 0:
        raise ValueError("step_limit must be nonnegative")
    graph = StateGraph(AgentState)

    async def parse(state: AgentState) -> AgentState:
        return await to_thread(parse_intent, state, deps)

    work: dict[str, _Work] = {
        "parse_intent": parse,
        "gather_evidence": lambda state: gather_evidence(state, deps),
        "hard_rule_check": lambda state: hard_rule_check(state, deps),
        "draft_resolution": lambda state: to_thread(draft_resolution, state, deps),
        "verify_grounding": lambda state: to_thread(verify_grounding, state, deps),
        "approval_gate": lambda state: approval_gate(state, deps),
    }
    for name, node in work.items():
        graph.add_node(name, _bounded(node, name, deps.step_limit))

    async def open_ticket(state: AgentState) -> AgentState:
        return await escalate(state, deps)

    graph.add_node("escalate", open_ticket)
    graph.add_node("needs_info", needs_info)
    graph.add_edge(START, "parse_intent")
    graph.add_conditional_edges(
        "parse_intent", _after_parse, ["escalate", "gather_evidence", "needs_info"],
    )
    graph.add_conditional_edges("gather_evidence", _after_evidence, ["escalate", "hard_rule_check"])
    graph.add_conditional_edges(
        "hard_rule_check", _after_risk, ["escalate", "needs_info", "draft_resolution"],
    )
    graph.add_conditional_edges(
        "draft_resolution", _after_work("verify_grounding"), ["escalate", "verify_grounding"],
    )
    if checkpointer is None:
        graph.add_conditional_edges("approval_gate", _after_work(END), ["escalate", END])
    graph.add_conditional_edges(
        "verify_grounding", _after_verify, ["escalate", "approval_gate", "draft_resolution"],
    )
    if checkpointer is not None:
        def wait(state: AgentState, config: RunnableConfig) -> AgentState:
            # LangGraph's async runner does not propagate this context on Python 3.10.
            with set_config_context(config) as context:
                return context.run(wait_for_approval, state, deps)

        graph.add_node("wait_for_approval", wait)

        async def apply_actions(state: AgentState) -> AgentState:
            return await execute_actions(state, deps)

        graph.add_node("execute_actions", apply_actions)

        def after_gate(state: AgentState) -> str:
            if state.get("escalation_reasons"):
                return "escalate"
            return "wait_for_approval" if state["status"] == ResolveStatus.PENDING_APPROVAL else END

        def after_decision(state: AgentState) -> str:
            if state.get("escalation_reasons"):
                return "escalate"
            return END if state["approval"].status == ApprovalStatus.REJECTED else "execute_actions"

        graph.add_conditional_edges("approval_gate", after_gate, ["escalate", "wait_for_approval", END])
        graph.add_conditional_edges("wait_for_approval", after_decision, ["escalate", "execute_actions", END])
        graph.add_conditional_edges("execute_actions", _after_work(END), ["escalate", END])
    graph.add_edge("needs_info", END)
    graph.add_edge("escalate", END)
    return graph.compile(checkpointer=checkpointer)
