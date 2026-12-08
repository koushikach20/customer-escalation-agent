"""Wire the refund graph and bound the number of work steps."""

from asyncio import to_thread
from collections.abc import Awaitable, Callable
from inspect import isawaitable

from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph

from agent.nodes import (
    GraphDeps, approval_gate, draft_resolution, escalate, gather_evidence, hard_rule_check,
    needs_info, parse_intent, verify_grounding,
)
from agent.state import AgentState
from core.contracts import AuditEvent, AuditEventType
from domain.refunds.contracts import EscalationReason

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


def build_graph(deps: GraphDeps) -> CompiledStateGraph:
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
    for name, next_node in (
        ("draft_resolution", "verify_grounding"),
        ("approval_gate", END),
    ):
        graph.add_conditional_edges(name, _after_work(next_node), ["escalate", next_node])
    graph.add_conditional_edges(
        "verify_grounding", _after_verify, ["escalate", "approval_gate", "draft_resolution"],
    )
    graph.add_edge("needs_info", END)
    graph.add_edge("escalate", END)
    return graph.compile()
