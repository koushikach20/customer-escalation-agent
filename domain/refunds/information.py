"""Deterministic resolution of advisory refund information gaps."""

import re
from datetime import date

from domain.refunds.contracts import (
    GetPaymentsOut, GetRefundHistoryOut, Order, ParsedIntent, PolicyHit, ReasonCode, RequestType,
)
from domain.refunds.search_context import duplicate_amounts

_ITEM_REASONS = {ReasonCode.DAMAGED, ReasonCode.WRONG_ITEM, ReasonCode.CHANGED_MIND}
_WHOLE_ORDER_REASONS = {ReasonCode.LATE_DELIVERY, ReasonCode.NOT_RECEIVED}
_PARTIAL_REFUND = re.compile(r"\bpartial\s+refund\b|\brefund\s+part\s+of\b", re.IGNORECASE)

_ALIASES = {
    "reason": {"reason", "reason code", "refund reason", "return reason", "reason for refund"},
    "photo": {"photo", "photos", "photo evidence", "damage photo", "damage photos", "damage photo evidence",
              "photo evidence of damage", "photo of damage", "photo attachment", "photographic evidence",
              "photo of damaged item", "photo evidence recorded on the delivery record", "damage image"},
    "renewal_date": {"renewal date", "subscription renewal date", "date of renewal", "renewal age"},
}


def canonical_fields(fields: list[str]) -> list[str]:
    """Map known synonyms while retaining distinct, unrecognized evidence gaps."""
    result = []
    for field in fields:
        label = " ".join(field.lower().replace("_", " ").replace("-", " ").split())
        canonical = next((key for key, values in _ALIASES.items() if label in values), field)
        if canonical not in result:
            result.append(canonical)
    return result


def effective_missing_fields(intent: ParsedIntent) -> list[str]:
    """Keep advisory gaps except when a usable value is already present."""
    supplied = {
        "order_id": bool(intent.order_id),
        "customer_id": bool(intent.customer_id),
        "amount_claimed": intent.amount_claimed is not None,
    }
    return [field for field in canonical_fields(intent.missing_fields) if not supplied.get(field, False)]


def subscription_fields(fields: list[str], text: str, today: date) -> list[str]:
    """Use renewal timing for a policy inquiry without a store order."""
    remaining = [f for f in fields if f not in {"order_id", "customer_id", "renewal_date"}]
    timing = re.search(
        r"\brenew(?:ed|al|s)?(?:\s+(?:my|their|the|our|his|her|subscription|date|was|on|is)){0,4}"
        r"[:\s]+(?P<when>\d{1,4}\s+(?:days?|weeks?|months?|years?)\s+ago|yesterday|today|\d{4}-\d{2}-\d{2})\b",
        text, re.I,
    )
    if timing:
        when = timing.group("when")
        if "-" not in when:
            return remaining
        try:
            if date.fromisoformat(when) <= today:
                return remaining
        except ValueError:
            pass
    return [*remaining, "renewal_date"]


def single_charge(order: Order, payments: GetPaymentsOut | None, history: GetRefundHistoryOut | None) -> bool:
    """Require a coherent full payment read, matching history and no prior reversal."""
    if not payments or not history or history.customer_id != order.customer_id:
        return False
    rows = payments.payments
    if any(r.order_id == order.order_id for r in history.refunds):
        return False
    if len({p.payment_id for p in rows}) != len(rows) or any(p.order_id != order.order_id for p in rows):
        return False
    settled = [p for p in rows if p.status != "failed"]
    return (len(settled) == 1 and settled[0].status == "succeeded"
            and settled[0].amount == order.total_amount > 0)


def denial_fields(
    intent: ParsedIntent, missing: list[str], order: Order, payments: GetPaymentsOut | None,
    history: GetRefundHistoryOut | None, hits: list[PolicyHit], text: str,
) -> list[str]:
    """Release only immaterial gaps for evidence-backed negative decisions."""
    if (intent.request_type != RequestType.REFUND or intent.order_id != order.order_id
            or (intent.customer_id and intent.customer_id != order.customer_id)
            or _PARTIAL_REFUND.search(text) or not single_charge(order, payments, history)):
        return missing
    clauses = {(hit.doc_id, hit.section) for hit in hits}
    if (intent.reason_code == ReasonCode.DUPLICATE_CHARGE
            and clauses.intersection({("duplicate-charge-policy", "1.1"), ("duplicate-charge-policy", "1.3")})):
        return [field for field in missing if field != "amount_claimed"]
    if (intent.reason_code == ReasonCode.UNKNOWN and order.status == "delivered"
            and order.items and all(item.category == "gift_card" for item in order.items)
            and ("gift-card-policy", "1.1") in clauses):
        return [field for field in missing if field not in {"reason", "amount_claimed"}]
    return missing


def missing_order_details(intent: ParsedIntent, missing: list[str]) -> bool:
    """Ask for identifiers before evidence reads when no lookup is possible."""
    return (
        intent.request_type in {RequestType.REFUND, RequestType.REPLACEMENT}
        and not intent.order_id and not intent.customer_id
        and intent.reason_code != ReasonCode.SUBSCRIPTION_CANCEL
        and "order_id" in missing
        and set(missing) <= {"order_id", "customer_id", "reason", "amount_claimed"}
    )


def resolve_refund_fields(
    intent: ParsedIntent, missing: list[str], order: Order, payments: GetPaymentsOut | None,
    history: GetRefundHistoryOut | None, *, request_text: str,
) -> list[str]:
    """Remove gaps resolved by reliable order and payment facts, without deciding entitlement."""
    resolved = {"customer_id"} if order.customer_id.strip() else set()
    if (
        "amount_claimed" in missing
        and not _PARTIAL_REFUND.search(request_text)
        and _unique_refund_basis(intent, order, payments, history)
    ):
        resolved.add("amount_claimed")
    return [field for field in missing if field not in resolved]


def _unique_refund_basis(
    intent: ParsedIntent, order: Order, payments: GetPaymentsOut | None, history: GetRefundHistoryOut | None,
) -> bool:
    if intent.request_type != RequestType.REFUND or payments is None or history is None:
        return False
    if history.customer_id != order.customer_id or any(refund.order_id == order.order_id for refund in history.refunds):
        return False
    settled = [p for p in payments.payments if p.order_id == order.order_id and p.status != "failed"]
    if any(p.status != "succeeded" for p in settled):
        return False
    if intent.reason_code == ReasonCode.DUPLICATE_CHARGE:
        return len(settled) == 2 and any(amount > 0 for amount in duplicate_amounts(payments, order))
    if intent.reason_code in _ITEM_REASONS:
        # The affected item is ambiguous on multi-unit orders without additional details.
        if len(order.items) != 1 or order.items[0].quantity != 1:
            return False
    elif intent.reason_code not in _WHOLE_ORDER_REASONS:
        return False
    return len(settled) == 1 and settled[0].amount == order.total_amount and order.total_amount > 0
