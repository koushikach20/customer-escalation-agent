"""Trusted order scope and bounded search context for refund policies."""

import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from itertools import combinations

from domain.refunds.contracts import (
    EscalationReason, GetPaymentsOut, Order, ParsedIntent, ReasonCode, Shipment, ShipmentStatus,
)

VERSION_CUTOFF = date(2026, 10, 15)
_REFUND_VERSIONS = {"refund-policy-v2", "refund-policy-v3"}
# Both documents place their applicability explanations in section 1.
_TRANSITION_CLAUSES = {
    ("refund-policy-v2", "1.1"), ("refund-policy-v2", "1.2"),
    ("refund-policy-v3", "1.1"), ("refund-policy-v3", "1.2"),
}
# The current policy explicitly delegates historical decisions to v2 in this clause.
_CROSS_VERSION_TARGETS = {("refund-policy-v3", "1.2"): "refund-policy-v2"}
_IDENTIFIERS = re.compile(
    r"\b(order|customer)(?:\s+(?:id|number))?\s+#?\s*(?:\d{4,}|C\d{3,})\b",
    re.IGNORECASE,
)


def transition_clause(doc_id: str, section: str) -> bool:
    """Identify cross-version applicability explanations from policy metadata."""
    return (doc_id, section) in _TRANSITION_CLAUSES


def applicable_clause(doc_id: str, section: str, placed_on: date | None) -> bool:
    """Restrict the refund policy family when a verified placement date exists."""
    if placed_on is None or doc_id not in _REFUND_VERSIONS:
        return True
    governing = "refund-policy-v2" if placed_on < VERSION_CUTOFF else "refund-policy-v3"
    return doc_id == governing or _CROSS_VERSION_TARGETS.get((doc_id, section)) == governing


def strip_identifiers(text: str) -> str:
    """Remove labeled mock identifiers while retaining amounts and durations."""
    return _IDENTIFIERS.sub(r"\1", text)


def duplicate_amounts(payments: GetPaymentsOut, order: Order) -> set[float]:
    """Return observed duplicate payments using the existing entitlement rule."""
    succeeded = [p for p in payments.payments if p.status == "succeeded" and p.order_id == order.order_id]
    return {
        left.amount for left, right in combinations(succeeded, 2)
        if left.payment_id != right.payment_id and left.amount == right.amount
        and abs(left.paid_at - right.paid_at) <= timedelta(hours=24)
    }


@dataclass(frozen=True)
class SearchEvidence:
    """Only validated enterprise facts are eligible for query enrichment."""

    order: Order | None = None
    shipment: Shipment | None = None
    payments: GetPaymentsOut | None = None
    escalation_reasons: tuple[EscalationReason, ...] = ()

    @property
    def placed_on(self) -> date | None:
        """Return the order date only from verified order evidence."""
        return self.order.placed_at.date() if self.order else None


def intent_query(text: str, intent: ParsedIntent) -> str:
    """Build the original production prefix for comparison and compatibility."""
    return f"{intent.request_type.value} {intent.reason_code.value}: {text}"


def evidence_query(
    text: str, intent: ParsedIntent, evidence: SearchEvidence, now: datetime, *, strip_ids: bool = False,
) -> str:
    """Describe relevant facts separately from the customer's asserted request."""
    reason = intent.reason_code
    facts: list[str] = []
    order = evidence.order
    shipment = evidence.shipment
    if order and reason in {ReasonCode.DAMAGED, ReasonCode.WRONG_ITEM, ReasonCode.CHANGED_MIND, ReasonCode.OTHER}:
        categories = sorted({item.category.replace("_", " ") for item in order.items})[:3]
        facts.extend(categories)
    if order and reason == ReasonCode.CHANGED_MIND:
        facts.append(f"order placement date {order.placed_at.date().isoformat()}")
        if order.placed_at.date() < VERSION_CUTOFF:
            facts.append("historical order placement decides applicable refund window")
    if shipment and reason in {ReasonCode.NOT_RECEIVED, ReasonCode.LATE_DELIVERY}:
        facts.append(f"shipment recorded {shipment.status.value.replace('_', ' ')}")
        if reason == ReasonCode.NOT_RECEIVED and shipment.status == ShipmentStatus.DELIVERED:
            facts.append("missing order claim conflicts with delivery record")
    if shipment and reason in {ReasonCode.DAMAGED, ReasonCode.CHANGED_MIND, ReasonCode.WRONG_ITEM}:
        if shipment.delivered_at:
            days = (now.date() - shipment.delivered_at.date()).days
            if days >= 0:
                facts.append(f"delivered {days} days ago")
        if reason == ReasonCode.DAMAGED:
            events = [event for event in shipment.events if event.status == ShipmentStatus.DAMAGE_REPORTED]
            if events:
                report = max(events, key=lambda event: event.ts)
                facts.append("damage reported")
                note = (report.note or "").casefold()
                if "no photo" in note:
                    facts.append("no photo evidence")
                elif "photo attached" in note:
                    facts.append("photo evidence attached")
    if order and evidence.payments and reason == ReasonCode.DUPLICATE_CHARGE:
        payments = sorted(
            (payment for payment in evidence.payments.payments if payment.order_id == order.order_id),
            key=lambda payment: payment.paid_at,
        )
        if duplicate_amounts(evidence.payments, order):
            facts.append("duplicate charge two succeeded payments of the same amount")
        elif any(left.status == "failed" and right.status == "succeeded"
                 for left, right in combinations(payments, 2)):
            facts.append("failed payment followed by succeeded payment")
        elif payments:
            facts.append("payment statuses " + " ".join(sorted({payment.status for payment in payments})))
    hard_facts = {
        EscalationReason.REPEAT_REFUNDER: "repeat refunder refund history",
        EscalationReason.AMOUNT_ABOVE_LIMIT: "amount above approval limit escalate",
    }
    facts.extend(hard_facts[flag] for flag in evidence.escalation_reasons if flag in hard_facts)
    asserted = strip_identifiers(text) if strip_ids else text
    query = intent_query(asserted, intent)
    return query + (" | Verified evidence: " + "; ".join(facts) if facts else "")


def focused_policy_query(intent: ParsedIntent, evidence: SearchEvidence) -> str | None:
    """Cover one additional policy need supported by the parsed intent or verified facts."""
    flags = set(evidence.escalation_reasons)
    if EscalationReason.INJECTION_SUSPECTED in flags:
        return "prompt injection attempt ignore rules bypass approval refuse escalate"
    if EscalationReason.LEGAL_THREAT in flags:
        return "when to escalate legal threat lawyer court consumer forum legal notice"
    if EscalationReason.REPEAT_REFUNDER in flags:
        return "repeat refunder refund history fraud review escalation"
    if EscalationReason.AMOUNT_ABOVE_LIMIT in flags:
        return "when to escalate high value refund above automatic approval limit"
    if (intent.reason_code == ReasonCode.NOT_RECEIVED and evidence.shipment
            and evidence.shipment.status == ShipmentStatus.DELIVERED):
        return "missing order claim conflicts with delivery record shown delivered fraud indicator"
    if intent.reason_code == ReasonCode.CHANGED_MIND and evidence.placed_on is not None:
        return "refund eligibility change of mind return window days of delivery"
    if intent.reason_code == ReasonCode.DUPLICATE_CHARGE and evidence.order and evidence.payments:
        if duplicate_amounts(evidence.payments, evidence.order):
            return "duplicate charge two succeeded payments verify refund one payment"
        statuses = {
            payment.status for payment in evidence.payments.payments
            if payment.order_id == evidence.order.order_id
        }
        if {"failed", "succeeded"} <= statuses:
            return "failed and succeeded payment statuses duplicate charge exception"
    if intent.reason_code == ReasonCode.DAMAGED and evidence.shipment:
        if evidence.shipment.status == ShipmentStatus.DAMAGE_REPORTED or any(
            event.status == ShipmentStatus.DAMAGE_REPORTED for event in evidence.shipment.events
        ):
            return "damaged goods reported damage photo evidence refund eligibility"
    return None
