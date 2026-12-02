from datetime import datetime, timedelta, timezone

import pytest
from pydantic import ValidationError

from core.contracts import (
    ApprovalDecision,
    PolicyCitation,
    ToolEvidence,
    ToolKind,
    ToolResult,
    ToolSpec,
    VerifierReport,
    ToolError,
    ToolErrorCode,
)
from domain.refunds.contracts import (
    TOOL_IO,
    TOOL_SPECS,
    Decision,
    EscalationReason,
    ParsedIntent,
    ProposedAction,
    ReasonCode,
    RefundRecord,
    GetRefundHistoryOut,
    RequestType,
    ResolveRequest,
    ResolveResponse,
    ResolveStatus,
    Resolution,
)
from domain.refunds.risk_policy import (
    ApproverRole,
    hard_escalation_reasons,
    required_approver,
)

CITE = PolicyCitation(doc_id="refund_policy", section="2.1", chunk_id="rp-2-1")
EVID = ToolEvidence(tool="get_order", call_id="call_abc")


def make_resolution(**over):
    base = dict(
        request_id="req_1", intent=RequestType.REFUND, decision=Decision.ELIGIBLE,
        amount=2499.0, reasoning="Damaged within 30 days.", policy_citations=[CITE],
        tool_evidence=[EVID], confidence=0.9, requires_approval=True,
        proposed_actions=[ProposedAction(tool="issue_refund",
                                         args={"order_id": "4821", "amount": 2499.0})],
    )
    base.update(over)
    return Resolution(**base)


# ---- registry ----
def test_registry_and_io_in_sync():
    assert TOOL_SPECS.keys() == TOOL_IO.keys()


def test_money_and_customer_tools_need_approval():
    assert TOOL_SPECS["issue_refund"].requires_approval
    assert TOOL_SPECS["send_customer_email"].requires_approval
    assert not TOOL_SPECS["create_escalation_ticket"].requires_approval


def test_write_tool_must_be_idempotent():
    with pytest.raises(ValidationError):
        ToolSpec(name="x", description="d", kind=ToolKind.WRITE, idempotent=False)


def test_read_tool_cannot_require_approval():
    with pytest.raises(ValidationError):
        ToolSpec(name="x", description="d", kind=ToolKind.READ, requires_approval=True)


# ---- tool results ----
def test_tool_result_ok_xor_error():
    ToolResult(tool="get_order", ok=True, data={"a": 1})
    ToolResult(tool="get_order", ok=False,
               error=ToolError(code=ToolErrorCode.NOT_FOUND, message="no order"))
    with pytest.raises(ValidationError):
        ToolResult(tool="get_order", ok=True)
    with pytest.raises(ValidationError):
        ToolResult(tool="get_order", ok=False)


def test_retryable_errors():
    assert ToolError(code=ToolErrorCode.TIMEOUT, message="t").retryable
    assert not ToolError(code=ToolErrorCode.NOT_FOUND, message="n").retryable


# ---- request and intent ----
def test_blank_request_rejected():
    with pytest.raises(ValidationError):
        ResolveRequest(text="   ")


def test_intent_normalises_order_id_and_flags_missing():
    i = ParsedIntent(request_type=RequestType.REFUND, order_id=" #4821 ", confidence=0.9)
    assert i.order_id == "4821"
    j = ParsedIntent(request_type=RequestType.REFUND, confidence=0.9)
    assert "order_id" in j.missing_fields


def test_unknown_fields_rejected():
    with pytest.raises(ValidationError):
        ParsedIntent(request_type=RequestType.REFUND, confidence=0.9, surprise=1)


# ---- resolution grounding rules ----
def test_valid_eligible_resolution():
    assert make_resolution().decision is Decision.ELIGIBLE


def test_eligible_without_citation_is_invalid():
    with pytest.raises(ValidationError):
        make_resolution(policy_citations=[])


def test_eligible_without_evidence_is_invalid():
    with pytest.raises(ValidationError):
        make_resolution(tool_evidence=[])


def test_eligible_needs_amount():
    with pytest.raises(ValidationError):
        make_resolution(amount=None, proposed_actions=[])


def test_not_eligible_needs_citation():
    with pytest.raises(ValidationError):
        make_resolution(decision=Decision.NOT_ELIGIBLE, amount=None,
                        policy_citations=[], proposed_actions=[])


def test_needs_info_must_list_fields():
    with pytest.raises(ValidationError):
        make_resolution(decision=Decision.NEEDS_INFO, amount=None,
                        proposed_actions=[], missing_info=[])


def test_escalate_needs_reason():
    with pytest.raises(ValidationError):
        make_resolution(decision=Decision.ESCALATE, amount=None, proposed_actions=[])
    r = make_resolution(decision=Decision.ESCALATE, amount=None, proposed_actions=[],
                        policy_citations=[], tool_evidence=[],
                        escalation_reasons=[EscalationReason.POLICY_SILENT])
    assert r.escalation_reasons


def test_write_action_forces_requires_approval():
    with pytest.raises(ValidationError):
        make_resolution(requires_approval=False)


def test_refund_action_amount_must_match():
    with pytest.raises(ValidationError):
        make_resolution(proposed_actions=[ProposedAction(
            tool="issue_refund", args={"order_id": "4821", "amount": 1.0})])


def test_proposed_action_must_be_write_tool():
    with pytest.raises(ValidationError):
        ProposedAction(tool="get_order", args={})
    with pytest.raises(ValidationError):
        ProposedAction(tool="nope", args={})


# ---- envelope, approval, verifier ----
def test_response_shape_rules():
    with pytest.raises(ValidationError):
        ResolveResponse(request_id="r", status=ResolveStatus.FAILED)
    with pytest.raises(ValidationError):
        ResolveResponse(request_id="r", status=ResolveStatus.COMPLETED)
    ResolveResponse(request_id="r", status=ResolveStatus.FAILED, error="llm down")


def test_edit_decision_needs_args():
    with pytest.raises(ValidationError):
        ApprovalDecision(approval_id="a", decision="edit", approver="m")
    with pytest.raises(ValidationError):
        ApprovalDecision(approval_id="a", decision="approve", approver="m",
                         edited_args={"amount": 1})
    ApprovalDecision(approval_id="a", decision="edit", approver="m",
                     edited_args={"amount": 1})


def test_passing_verifier_cannot_list_unsupported_claims():
    with pytest.raises(ValidationError):
        VerifierReport(passed=True, groundedness_score=0.9, unsupported_claims=["x"])


# ---- risk policy ----
def test_required_approver_by_amount():
    assert required_approver("issue_refund", 1500) is ApproverRole.SUPPORT_AGENT
    assert required_approver("issue_refund", 5000) is ApproverRole.MANAGER
    assert required_approver("send_customer_email") is ApproverRole.SUPPORT_AGENT
    assert required_approver("create_escalation_ticket") is None
    assert required_approver("get_order") is None
    with pytest.raises(ValueError):
        required_approver("issue_refund")


def _intent(**kw):
    base = dict(request_type=RequestType.REFUND, order_id="4821", confidence=0.9)
    base.update(kw)
    return ParsedIntent(**base)


def test_hard_escalations():
    assert hard_escalation_reasons(_intent()) == []
    assert EscalationReason.LEGAL_THREAT in hard_escalation_reasons(_intent(legal_threat=True))
    assert EscalationReason.INJECTION_SUSPECTED in hard_escalation_reasons(
        _intent(injection_suspected=True))
    assert EscalationReason.LOW_CONFIDENCE in hard_escalation_reasons(_intent(confidence=0.3))
    assert EscalationReason.AMOUNT_ABOVE_LIMIT in hard_escalation_reasons(_intent(), amount=50_000)


def test_repeat_refunder_window():
    now = datetime(2026, 11, 15, tzinfo=timezone.utc)
    recent = [RefundRecord(refund_id=f"rf{i}", order_id=f"o{i}", amount=100,
                           issued_at=now - timedelta(days=10 * i + 1)) for i in range(3)]
    old = [RefundRecord(refund_id=f"rf{i}", order_id=f"o{i}", amount=100,
                        issued_at=now - timedelta(days=200 + i)) for i in range(3)]
    hit = GetRefundHistoryOut(customer_id="c1", refunds=recent)
    miss = GetRefundHistoryOut(customer_id="c1", refunds=old)
    assert EscalationReason.REPEAT_REFUNDER in hard_escalation_reasons(_intent(), hit, now)
    assert EscalationReason.REPEAT_REFUNDER not in hard_escalation_reasons(_intent(), miss, now)
