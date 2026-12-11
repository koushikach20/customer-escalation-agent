"""Deterministic resolution of advisory refund information gaps."""

import re

from domain.refunds.contracts import GetPaymentsOut, GetRefundHistoryOut, Order, ParsedIntent, ReasonCode, RequestType
from domain.refunds.search_context import duplicate_amounts

_ITEM_REASONS = {ReasonCode.DAMAGED, ReasonCode.WRONG_ITEM, ReasonCode.CHANGED_MIND}
_WHOLE_ORDER_REASONS = {ReasonCode.LATE_DELIVERY, ReasonCode.NOT_RECEIVED}
_PARTIAL_REFUND = re.compile(r"\bpartial\s+refund\b|\brefund\s+part\s+of\b", re.IGNORECASE)


def effective_missing_fields(intent: ParsedIntent) -> list[str]:
    """Keep advisory gaps except when a usable value is already present."""
    supplied = {
        "order_id": bool(intent.order_id),
        "customer_id": bool(intent.customer_id),
        "amount_claimed": intent.amount_claimed is not None,
    }
    return list(dict.fromkeys(field for field in intent.missing_fields if not supplied.get(field, False)))


def missing_order_details(intent: ParsedIntent, missing: list[str]) -> bool:
    """Ask for identifiers before evidence reads when no lookup is possible."""
    return (
        intent.request_type in {RequestType.REFUND, RequestType.REPLACEMENT}
        and not intent.order_id and not intent.customer_id
        and intent.reason_code != ReasonCode.SUBSCRIPTION_CANCEL
        and "order_id" in missing
        and set(missing) <= {"order_id", "customer_id", "reason", "reason_code", "amount_claimed"}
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
