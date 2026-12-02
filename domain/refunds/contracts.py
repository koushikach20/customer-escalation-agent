"""Contracts for the customer escalation / refund resolver domain.

Swapping the domain means replacing this package, not touching core/.
Money is a float rounded to 2 decimals (LLM-friendly); currency is INR.
"""
from __future__ import annotations

from datetime import datetime
from enum import Enum
from typing import Any, Literal, Optional

from pydantic import Field, field_validator, model_validator

from core.contracts import (
    ApprovalRequest,
    Contract,
    PolicyCitation,
    ToolEvidence,
    ToolKind,
    ToolSpec,
    VerifierReport,
    new_id,
)


# --------------------------------------------------------------------------
# Enums
# --------------------------------------------------------------------------
class RequestType(str, Enum):
    REFUND = "refund"
    REPLACEMENT = "replacement"
    ESCALATION = "escalation"
    INFO = "info"


class ReasonCode(str, Enum):
    DAMAGED = "damaged"
    WRONG_ITEM = "wrong_item"
    LATE_DELIVERY = "late_delivery"
    NOT_RECEIVED = "not_received"
    DUPLICATE_CHARGE = "duplicate_charge"
    SUBSCRIPTION_CANCEL = "subscription_cancel"
    CHANGED_MIND = "changed_mind"
    OTHER = "other"
    UNKNOWN = "unknown"


class Urgency(str, Enum):
    LOW = "low"
    NORMAL = "normal"
    HIGH = "high"


class Decision(str, Enum):
    ELIGIBLE = "eligible"
    NOT_ELIGIBLE = "not_eligible"
    NEEDS_INFO = "needs_info"
    ESCALATE = "escalate"


class EscalationReason(str, Enum):
    LEGAL_THREAT = "legal_threat"
    FRAUD_SUSPECTED = "fraud_suspected"
    REPEAT_REFUNDER = "repeat_refunder"
    LOW_CONFIDENCE = "low_confidence"
    POLICY_SILENT = "policy_silent"
    UNGROUNDED_OUTPUT = "ungrounded_output"
    TOOL_FAILURE = "tool_failure"
    STEP_LIMIT = "step_limit"
    INJECTION_SUSPECTED = "injection_suspected"
    AMOUNT_ABOVE_LIMIT = "amount_above_limit"


# --------------------------------------------------------------------------
# API input and parsed intent
# --------------------------------------------------------------------------
def _clean_id(v: Optional[str]) -> Optional[str]:
    if v is None:
        return None
    v = v.strip().lstrip("#").strip()
    return v or None


class ResolveRequest(Contract):
    """What the support agent submits to the service."""

    request_id: str = Field(default_factory=lambda: new_id("req"))
    text: str = Field(min_length=1, max_length=2000)
    customer_id: Optional[str] = None
    submitted_by: str = "support_agent"

    @field_validator("text")
    @classmethod
    def _not_blank(cls, v: str) -> str:
        if not v.strip():
            raise ValueError("text must not be blank")
        return v.strip()


class ParsedIntent(Contract):
    """Structured reading of the request text (LLM output, validated)."""

    request_type: RequestType
    order_id: Optional[str] = None
    customer_id: Optional[str] = None
    reason_code: ReasonCode = ReasonCode.UNKNOWN
    urgency: Urgency = Urgency.NORMAL
    amount_claimed: Optional[float] = Field(default=None, ge=0)
    missing_fields: list[str] = Field(default_factory=list)
    legal_threat: bool = False
    injection_suspected: bool = False
    confidence: float = Field(ge=0, le=1)

    @field_validator("order_id", "customer_id")
    @classmethod
    def _normalise_ids(cls, v: Optional[str]) -> Optional[str]:
        return _clean_id(v)

    @model_validator(mode="after")
    def _refund_needs_order(self) -> "ParsedIntent":
        needs_order = self.request_type in {RequestType.REFUND, RequestType.REPLACEMENT}
        if needs_order and not self.order_id and "order_id" not in self.missing_fields:
            self.missing_fields.append("order_id")
        return self


# --------------------------------------------------------------------------
# Backend entities (what the mock backend returns)
# --------------------------------------------------------------------------
class OrderItem(Contract):
    sku: str
    name: str
    category: str
    quantity: int = Field(ge=1)
    unit_price: float = Field(ge=0)


class Order(Contract):
    order_id: str
    customer_id: str
    placed_at: datetime
    items: list[OrderItem]
    total_amount: float = Field(ge=0)
    currency: str = "INR"
    status: Literal["placed", "shipped", "delivered", "cancelled", "returned"]


class ShipmentStatus(str, Enum):
    DISPATCHED = "dispatched"
    IN_TRANSIT = "in_transit"
    DELIVERED = "delivered"
    DELAYED = "delayed"
    LOST = "lost"
    DAMAGE_REPORTED = "damage_reported"


class DeliveryEvent(Contract):
    ts: datetime
    status: ShipmentStatus
    note: Optional[str] = None


class Shipment(Contract):
    order_id: str
    status: ShipmentStatus
    delivered_at: Optional[datetime] = None
    promised_by: Optional[datetime] = None
    events: list[DeliveryEvent] = Field(default_factory=list)


class Payment(Contract):
    payment_id: str
    order_id: str
    amount: float = Field(ge=0)
    status: Literal["succeeded", "failed", "refunded"]
    method: str
    paid_at: datetime


class RefundRecord(Contract):
    refund_id: str
    order_id: str
    amount: float = Field(gt=0)
    issued_at: datetime


class PolicyHit(Contract):
    doc_id: str
    section: str
    chunk_id: str
    text: str
    score: float
    version: Optional[str] = None

    def citation(self) -> PolicyCitation:
        return PolicyCitation(
            doc_id=self.doc_id, section=self.section,
            chunk_id=self.chunk_id, version=self.version,
        )


# --------------------------------------------------------------------------
# Tool inputs and outputs
# --------------------------------------------------------------------------
class GetOrderIn(Contract):
    order_id: str


class GetShipmentIn(Contract):
    order_id: str


class GetPaymentsIn(Contract):
    order_id: str


class GetPaymentsOut(Contract):
    payments: list[Payment]


class GetRefundHistoryIn(Contract):
    customer_id: str


class GetRefundHistoryOut(Contract):
    customer_id: str
    refunds: list[RefundRecord]


class SearchPolicyIn(Contract):
    query: str = Field(min_length=3)
    top_k: int = Field(default=5, ge=1, le=10)


class SearchPolicyOut(Contract):
    hits: list[PolicyHit]


class IssueRefundIn(Contract):
    order_id: str
    amount: float = Field(gt=0)
    reason_code: ReasonCode
    idempotency_key: str = Field(min_length=8)


class RefundReceipt(Contract):
    refund_id: str
    order_id: str
    amount: float
    status: Literal["succeeded", "failed"]
    idempotency_key: str
    issued_at: datetime


class SendEmailIn(Contract):
    customer_id: str
    subject: str = Field(min_length=1, max_length=200)
    body: str = Field(min_length=1, max_length=4000)
    idempotency_key: str = Field(min_length=8)


class EmailReceipt(Contract):
    message_id: str
    status: Literal["queued", "sent", "failed"]


class CreateTicketIn(Contract):
    request_id: str
    summary: str = Field(min_length=1, max_length=1000)
    reasons: list[EscalationReason] = Field(min_length=1)
    priority: Urgency = Urgency.NORMAL
    idempotency_key: str = Field(min_length=8)


class TicketReceipt(Contract):
    ticket_id: str
    status: Literal["open"]


# --------------------------------------------------------------------------
# Tool registry: single source of truth for names, kinds and approval rules
# --------------------------------------------------------------------------
TOOL_SPECS: dict[str, ToolSpec] = {
    s.name: s
    for s in [
        ToolSpec(name="search_policy", kind=ToolKind.READ,
                 description="Semantic + keyword search over policy documents."),
        ToolSpec(name="get_order", kind=ToolKind.READ,
                 description="Fetch an order by id."),
        ToolSpec(name="get_shipment", kind=ToolKind.READ,
                 description="Fetch delivery status and events for an order."),
        ToolSpec(name="get_payments", kind=ToolKind.READ,
                 description="Fetch payments recorded against an order."),
        ToolSpec(name="get_refund_history", kind=ToolKind.READ,
                 description="Fetch a customer's past refunds."),
        ToolSpec(name="issue_refund", kind=ToolKind.WRITE, requires_approval=True,
                 max_retries=1, description="Refund an order (moves money)."),
        ToolSpec(name="send_customer_email", kind=ToolKind.WRITE, requires_approval=True,
                 max_retries=1, description="Send a message to the customer."),
        ToolSpec(name="create_escalation_ticket", kind=ToolKind.WRITE, requires_approval=False,
                 description="Open a ticket for a human; low risk, no approval."),
    ]
}

# name -> (input model, output model)
TOOL_IO: dict[str, tuple[type[Contract], type[Contract]]] = {
    "search_policy": (SearchPolicyIn, SearchPolicyOut),
    "get_order": (GetOrderIn, Order),
    "get_shipment": (GetShipmentIn, Shipment),
    "get_payments": (GetPaymentsIn, GetPaymentsOut),
    "get_refund_history": (GetRefundHistoryIn, GetRefundHistoryOut),
    "issue_refund": (IssueRefundIn, RefundReceipt),
    "send_customer_email": (SendEmailIn, EmailReceipt),
    "create_escalation_ticket": (CreateTicketIn, TicketReceipt),
}

assert TOOL_SPECS.keys() == TOOL_IO.keys(), "registry and IO map out of sync"


# --------------------------------------------------------------------------
# Final resolution (the structured response)
# --------------------------------------------------------------------------
class ProposedAction(Contract):
    tool: str
    args: dict[str, Any]

    @field_validator("tool")
    @classmethod
    def _known_write_tool(cls, v: str) -> str:
        spec = TOOL_SPECS.get(v)
        if spec is None or spec.kind is not ToolKind.WRITE:
            raise ValueError(f"'{v}' is not a known write tool")
        return v


class Resolution(Contract):
    request_id: str
    intent: RequestType
    decision: Decision
    amount: Optional[float] = Field(default=None, ge=0)
    currency: str = "INR"
    reasoning: str = Field(min_length=1)
    policy_citations: list[PolicyCitation] = Field(default_factory=list)
    tool_evidence: list[ToolEvidence] = Field(default_factory=list)
    confidence: float = Field(ge=0, le=1)
    requires_approval: bool
    escalation_reasons: list[EscalationReason] = Field(default_factory=list)
    missing_info: list[str] = Field(default_factory=list)
    proposed_actions: list[ProposedAction] = Field(default_factory=list)
    customer_message_draft: Optional[str] = None

    @model_validator(mode="after")
    def _grounding_and_consistency(self) -> "Resolution":
        d = self.decision
        if d is Decision.ELIGIBLE:
            if not self.amount:
                raise ValueError("eligible decision needs an amount > 0")
            if not self.policy_citations:
                raise ValueError("eligible decision needs at least one policy citation")
            if not self.tool_evidence:
                raise ValueError("eligible decision needs tool evidence")
        elif d is Decision.NOT_ELIGIBLE:
            if not self.policy_citations:
                raise ValueError("not_eligible decision needs a policy citation")
        elif d is Decision.NEEDS_INFO:
            if not self.missing_info:
                raise ValueError("needs_info decision must list missing_info")
        elif d is Decision.ESCALATE:
            if not self.escalation_reasons:
                raise ValueError("escalate decision needs escalation_reasons")

        if any(TOOL_SPECS[a.tool].requires_approval for a in self.proposed_actions):
            if not self.requires_approval:
                raise ValueError("proposed actions need approval, so requires_approval must be true")

        for a in self.proposed_actions:
            if a.tool == "issue_refund" and a.args.get("amount") != self.amount:
                raise ValueError("issue_refund amount must equal the resolution amount")
        return self


# --------------------------------------------------------------------------
# API response envelope
# --------------------------------------------------------------------------
class ResolveStatus(str, Enum):
    PENDING_APPROVAL = "pending_approval"
    COMPLETED = "completed"
    ESCALATED = "escalated"
    FAILED = "failed"


class ResolveResponse(Contract):
    request_id: str
    status: ResolveStatus
    resolution: Optional[Resolution] = None
    approval: Optional[ApprovalRequest] = None
    verifier: Optional[VerifierReport] = None
    error: Optional[str] = None

    @model_validator(mode="after")
    def _status_shape(self) -> "ResolveResponse":
        if self.status is ResolveStatus.PENDING_APPROVAL and self.approval is None:
            raise ValueError("pending_approval needs an approval request")
        if self.status is not ResolveStatus.FAILED and self.resolution is None:
            raise ValueError("non-failed responses need a resolution")
        if self.status is ResolveStatus.FAILED and not self.error:
            raise ValueError("failed responses need an error message")
        return self
