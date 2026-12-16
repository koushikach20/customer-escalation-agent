"""Prepare approval requests, validate human decisions, and resume the graph."""

from asyncio import to_thread
from datetime import timedelta
from decimal import Decimal
from math import isfinite
from typing import Any

from langgraph.types import interrupt

from agent.nodes import GraphDeps, _add_reasons, _audit, _run_read
from agent.resolution import _facts, _order, bind_action, check_grounding, supports_item_refund
from agent.state import AgentState
from core.contracts import ApprovalDecision, ApprovalRequest, ApprovalStatus, AuditEventType, VerifierReport
from core.llm.errors import LLMInvalidOutput, LLMUnavailable
from domain.refunds.contracts import Decision, EscalationReason, GetRefundHistoryOut, ProposedAction, Resolution, ResolveStatus
from domain.refunds.decision import proposal_blocker
from domain.refunds.messaging import refund_preview
from domain.refunds.risk_policy import APPROVAL_TTL_HOURS, ApproverRole, required_approver

HUMAN_ROLES = {ApproverRole.SUPPORT_AGENT: 1, ApproverRole.MANAGER: 2}
DecisionPayload = dict[str, str]


class DecisionError(Exception):
    """A decision that cannot be accepted."""

    def __init__(self, status: int, detail: str) -> None:
        super().__init__(detail)
        self.status = status


def role_for(resolution: Resolution) -> ApproverRole | None:
    """Determine the highest role required by the proposed actions."""
    roles = [
        role for action in resolution.proposed_actions
        if (role := required_approver(action.tool, resolution.amount)) is not None
    ]
    return max(roles, key=HUMAN_ROLES.__getitem__, default=None)


def approval_id(request_id: str) -> str:
    """Derive a stable approval identifier from the request thread."""
    return f"appr_{request_id}"


def approval_gate(state: AgentState, deps: GraphDeps) -> AgentState:
    """Record the verified proposal before the graph interrupts."""
    resolution = state["resolution"]
    if resolution.decision != Decision.ELIGIBLE:
        if resolution.proposed_actions:
            raise PermissionError("Non-eligible decisions cannot authorize actions")
        resolution = resolution.model_copy(update={"amount": None})
        state["resolution"] = resolution
    role = role_for(resolution) if state["verifier"].passed else None
    state["status"] = ResolveStatus.COMPLETED
    if role is not None:
        action = next(
            action for action in resolution.proposed_actions
            if required_approver(action.tool, resolution.amount) == role
        )
        now = deps.now()
        approval = ApprovalRequest(
            approval_id=approval_id(resolution.request_id),
            request_id=resolution.request_id, tool=action.tool, args=action.args,
            risk_summary=resolution.reasoning, required_role=role,
            created_at=now, expires_at=now + timedelta(hours=APPROVAL_TTL_HOURS),
        )
        state["approval"] = approval
        state["status"] = ResolveStatus.PENDING_APPROVAL
        _audit(state, AuditEventType.APPROVAL_REQUESTED, node="approval_gate",
               approval_id=approval.approval_id, role=approval.required_role,
               expires_at=approval.expires_at.isoformat(),
               tools=[action.tool for action in resolution.proposed_actions])
    _audit(state, AuditEventType.RESPONSE_RETURNED, node="approval_gate",
           decision=resolution.decision.value, status=state["status"].value)
    return state


def _require_role(actual: ApproverRole, required: str) -> None:
    if HUMAN_ROLES[actual] < HUMAN_ROLES[ApproverRole(required)]:
        raise DecisionError(403, "Approver role is insufficient")


def _edit(resolution: Resolution, fields: dict[str, Any]) -> Resolution:
    if fields.keys() - {"amount", "customer_message"}:
        raise DecisionError(422, "Only amount and customer_message may be edited")
    data = resolution.model_dump(mode="json")
    for field, tool, argument in (
        ("amount", "issue_refund", "amount"),
        ("customer_message", "send_customer_email", "body"),
    ):
        if field not in fields:
            continue
        value = fields[field]
        if (field == "amount" and (
            type(value) not in (float, int) or resolution.amount is None or not 0 < value
            or (type(value) is float and not isfinite(value))
            or 100 % Decimal(str(value)).as_integer_ratio()[1] != 0
        )) or (
            field == "customer_message" and (not isinstance(value, str) or not value.strip())
        ):
            raise DecisionError(422, f"Invalid {field}")
        action = next((action for action in data["proposed_actions"] if action["tool"] == tool), None)
        if action is None:
            raise DecisionError(422, f"No proposed action supports editing {field}")
        action["args"][argument] = value
        if field == "amount":
            data["amount"] = value
            data["customer_message_draft"] = refund_preview(value, resolution.currency)
        elif not any(a.tool == "issue_refund" for a in resolution.proposed_actions):
            data["customer_message_draft"] = value
    try:
        data["proposed_actions"] = [
            bind_action(resolution.request_id, ProposedAction.model_validate(action))
            for action in data["proposed_actions"]
        ]
        return Resolution.model_validate(data)
    except (ValueError, OverflowError) as exc:
        raise DecisionError(422, "Edited resolution or action arguments are invalid") from exc


async def _refresh_refund_evidence(state: AgentState, deps: GraphDeps) -> None:
    refund = next((a for a in state["resolution"].proposed_actions if a.tool == "issue_refund"), None)
    if refund is None:
        return
    email = next((a for a in state["resolution"].proposed_actions if a.tool == "send_customer_email"), None)
    args = {"order_id": refund.args["order_id"]}
    order = await _run_read(state, deps, "get_order", args)
    if deps.audit:
        deps.audit.append(state["audit_events"])
    if not order.ok:
        raise DecisionError(503, "Could not refresh the order")
    customer_id = order.data["customer_id"]
    if email is not None and customer_id != email.args["customer_id"]:
        raise DecisionError(422, "Order ownership no longer matches the proposal")
    payments = await _run_read(state, deps, "get_payments", args)
    history = await _run_read(state, deps, "get_refund_history", {"customer_id": customer_id})
    if deps.audit:
        deps.audit.append(state["audit_events"])
    if not payments.ok or not history.ok:
        raise DecisionError(503, "Could not verify the remaining refundable balance")
    state["refund_history"] = GetRefundHistoryOut.model_validate(history.data)


async def prepare_decision(
    state: AgentState, deps: GraphDeps, decision: ApprovalDecision, role: ApproverRole,
) -> DecisionPayload:
    """Validate authority and bind the accepted decision to a verified resolution."""
    approval = state["approval"]
    if approval.approval_id != decision.approval_id or approval.request_id != state["request"].request_id:
        raise DecisionError(404, "Approval does not belong to this request")
    if approval.status != ApprovalStatus.PENDING or state["status"] != ResolveStatus.PENDING_APPROVAL:
        raise DecisionError(409, "Approval is closed")
    if approval.expires_at is None or deps.now() >= approval.expires_at:
        raise DecisionError(410, "Approval expired")
    _require_role(role, approval.required_role)
    original = state["resolution"]
    if decision.decision != "reject" and (
        original.decision != Decision.ELIGIBLE
        or proposal_blocker(state["parsed_intent"].reason_code, _order(_facts(state)))
    ):
        raise DecisionError(422, "Refund issuance requirements are not established")
    candidate = original
    payload = {"decision": decision.model_dump_json(), "role": role.value}
    if decision.decision == "edit":
        candidate = _edit(original, decision.edited_args or {})
        required = role_for(candidate)
        assert required is not None
        edited_state = {**state, "resolution": candidate}
        _require_role(role, required)
        if "amount" in (decision.edited_args or {}):
            assert candidate.amount is not None and original.amount is not None
            if candidate.amount > original.amount:
                raise DecisionError(422, "An increase requires a new verified resolution")
            if candidate.amount < original.amount and not supports_item_refund(state, candidate):
                raise DecisionError(422, "The original evidence does not support this reduction")
        if any(action.tool == "issue_refund" for action in candidate.proposed_actions):
            original_order = _order(_facts(state))
            if original_order is None or candidate.amount is None or candidate.amount > original_order.total_amount:
                raise DecisionError(422, "Edit exceeds the original order total or lacks order evidence")
        await _refresh_refund_evidence(edited_state, deps)
        reasons = deps.hard_escalation_reasons(
            state["parsed_intent"], edited_state.get("refund_history"), deps.now(), candidate.amount,
        )
        if reasons:
            raise DecisionError(422, "Edit violates the risk policy")
        try:
            report, _, _ = await to_thread(
                check_grounding, edited_state, deps.judge or deps.llm, deps.now(), human_edit=True,
            )
        except (LLMInvalidOutput, LLMUnavailable) as exc:
            raise DecisionError(503, "Could not verify the edit") from exc
        if not report.passed:
            raise DecisionError(422, "Edit did not pass grounding verification")
        payload["verifier"] = report.model_dump_json()
    payload["resolution"] = candidate.model_dump_json()
    if deps.now() >= approval.expires_at:
        raise DecisionError(410, "Approval expired")
    return payload


def wait_for_approval(state: AgentState, deps: GraphDeps) -> AgentState:
    """Interrupt and consume the decision recorded by the service."""
    approval = state["approval"]
    interrupt({"approval_id": approval.approval_id})
    record = deps.approval_record
    payload = record(approval.request_id) if record else None
    if not payload or not state["verifier"].passed:
        raise PermissionError("A recorded decision and verified proposal are required")
    if payload.get("expiry") == approval.approval_id:
        outcome = "expired"
        _add_reasons(state, EscalationReason.TOOL_FAILURE)
        _audit(state, AuditEventType.APPROVAL_DECIDED, outcome=outcome, approval_id=approval.approval_id)
    else:
        decision = ApprovalDecision.model_validate_json(payload["decision"])
        if decision.approval_id != approval.approval_id or approval.status != ApprovalStatus.PENDING:
            raise PermissionError("Approval identity or status mismatch")
        outcomes = {"approve": "approved", "edit": "edited", "reject": "rejected"}
        outcome = outcomes[decision.decision]
        proposed = Resolution.model_validate_json(payload["resolution"])
        if proposed.request_id != approval.request_id:
            raise PermissionError("Proposal does not belong to this request")
        state["resolution"] = proposed
        role = role_for(proposed)
        assert role is not None
        _require_role(ApproverRole(payload["role"]), role)
        primary = next(
            action for action in proposed.proposed_actions
            if required_approver(action.tool, proposed.amount) == role
        )
        approval = approval.model_copy(update={"required_role": role.value, "tool": primary.tool, "args": primary.args})
        if decision.decision == "edit":
            state["verifier"] = VerifierReport.model_validate_json(payload["verifier"])
            _audit(state, AuditEventType.VERIFIER_RESULT, node="approval_edit",
                   passed=True, score=state["verifier"].groundedness_score, content_source="human")
        _audit(state, AuditEventType.APPROVAL_DECIDED, actor=decision.approver,
               approval_id=approval.approval_id, outcome=outcome, role=payload["role"],
               comment_provided=bool(decision.comment), edited_fields=sorted(decision.edited_args or {}),
               content_source="human" if outcome == "edited" else "agent",
               amount=proposed.amount if outcome == "edited" else None)
    state["approval"] = approval.model_copy(update={"status": ApprovalStatus(outcome)})
    if outcome == "rejected":
        state["resolution"] = state["resolution"].model_copy(
            update={"proposed_actions": [], "requires_approval": False},
        )
        state["status"] = ResolveStatus.COMPLETED
        _audit(state, AuditEventType.RESPONSE_RETURNED, status=state["status"].value, outcome=outcome)
    return state
