"""Coordinate request checkpoints, approval decisions, and audit persistence."""

from typing import cast

from langchain_core.runnables import RunnableConfig
from langgraph.graph.state import CompiledStateGraph
from langgraph.types import Command, StateSnapshot

from agent.approval import DecisionError, prepare_decision
from agent.nodes import GraphDeps
from agent.state import AgentState
from domain.refunds.messaging import refund_preview
from core.audit import AuditStore
from core.contracts import ApprovalDecision, ApprovalStatus, AuditEvent, AuditEventType
from domain.refunds.contracts import ResolveRequest, ResolveResponse
from domain.refunds.risk_policy import ApproverRole
from service.storage import RequestStore


class Workflow:
    """Drive a checkpointed request under the durable decision protocol."""

    def __init__(self, graph: CompiledStateGraph, store: RequestStore, audit: AuditStore, deps: GraphDeps) -> None:
        self.graph = graph
        self.store = store
        self.audit = audit
        self.deps = deps

    async def _run(self, config: RunnableConfig, value: AgentState | Command | None) -> None:
        await self.graph.ainvoke(value, config, durability="sync")

    async def _snapshot(self, config: RunnableConfig) -> StateSnapshot:
        snapshot = await self.graph.aget_state(config)
        self.audit.append(snapshot.values.get("audit_events", []))
        return snapshot

    async def current(self, request: ResolveRequest) -> AgentState:
        """Continue unfinished work, detect expiry, and return the checkpointed state."""
        config: RunnableConfig = {"configurable": {"thread_id": request.request_id}}
        snapshot = await self._snapshot(config)
        if not snapshot.values:
            await self._run(config, {"request": request})
            snapshot = await self._snapshot(config)
        elif snapshot.next and not snapshot.interrupts:
            await self._run(config, None)
            snapshot = await self._snapshot(config)
        state = cast(AgentState, snapshot.values)
        if snapshot.interrupts:
            approval = state["approval"]
            accepted = self.store.decision(request.request_id)
            if not accepted and approval.expires_at and self.deps.now() >= approval.expires_at:
                accepted = {"expiry": approval.approval_id}
                self.store.accept(request.request_id, accepted)
            if accepted:
                await self._run(config, Command(resume=approval.approval_id))
                state = cast(AgentState, (await self._snapshot(config)).values)
        return state

    async def decide(self, request: ResolveRequest, decision: ApprovalDecision, role: ApproverRole) -> AgentState:
        """Validate and durably accept the decision before resuming execution."""
        state = await self.current(request)
        approval = state.get("approval")
        if approval is None or approval.approval_id != decision.approval_id:
            raise DecisionError(404, "Unknown approval")
        if approval.status == ApprovalStatus.EXPIRED:
            raise DecisionError(410, "Approval expired")
        accepted = self.store.decision(request.request_id)
        if accepted is not None:
            previous = ApprovalDecision.model_validate_json(accepted["decision"])
            if previous == decision and accepted["role"] == role.value:
                return state
            raise DecisionError(409, "A different decision was recorded")
        try:
            payload = await prepare_decision(state, self.deps, decision, role)
        except DecisionError as exc:
            if exc.status == 410:
                await self.current(request)
            raise
        self.store.accept(request.request_id, payload)
        return await self.current(request)

    def denied(self, request_id: str, status: int) -> None:
        """Audit a rejected decision submission without storing its raw payload."""
        self.audit.append([AuditEvent(
            request_id=request_id, type=AuditEventType.APPROVAL_DECIDED, actor="service",
            payload={"outcome": "submission_blocked", "http_status": status}, ts=self.deps.now(),
        )])


def response(state: AgentState) -> ResolveResponse:
    """Render the existing public response contract."""
    resolution = state.get("resolution")
    if resolution is not None and resolution.customer_message_draft is not None:
        refund = next((action for action in resolution.proposed_actions if action.tool == "issue_refund"), None)
        if refund is not None and not any(
            event.type == AuditEventType.ACTION_EXECUTED
            and event.actor == "tool:issue_refund"
            and event.payload.get("idempotency_key") == refund.args["idempotency_key"]
            and event.payload.get("outcome") == "confirmed"
            for event in state.get("audit_events", [])
        ):
            resolution = resolution.model_copy(update={
                "customer_message_draft": refund_preview(resolution.amount, resolution.currency),
            })
    return ResolveResponse(
        request_id=state["request"].request_id, status=state["status"],
        resolution=resolution, approval=state.get("approval"), verifier=state.get("verifier"),
    )
