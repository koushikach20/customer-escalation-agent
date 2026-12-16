"""Exercise refund information sufficiency without model or network calls."""

from datetime import datetime, timezone

import pytest

from domain.refunds.contracts import EscalationReason, GetPaymentsOut, GetRefundHistoryOut, Order, ParsedIntent
from domain.refunds.golden import load_golden
from domain.refunds.information import effective_missing_fields, resolve_refund_fields
from evaluation.agents.oracle import OracleAgent
from evaluation.scoring import score_case

NOW = datetime(2026, 11, 16, tzinfo=timezone.utc)


@pytest.mark.parametrize("reason,amounts,quantity,available,expected", [
    ("damaged", [2499], 1, True, ["item_detail"]),
    ("damaged", [2499, 2499], 1, True, ["amount_claimed", "item_detail"]),
    ("damaged", [2499], 2, True, ["amount_claimed", "item_detail"]),
    ("damaged", [2499], 1, False, ["amount_claimed", "item_detail"]),
    ("damaged", [1000], 1, True, ["amount_claimed", "item_detail"]),
    ("damaged", [], 1, True, ["amount_claimed", "item_detail"]),
    ("duplicate_charge", [2499, 2499], 1, True, ["item_detail"]),
    ("duplicate_charge", [999, 999, 1499, 1499], 1, True, ["amount_claimed", "item_detail"]),
    ("subscription_cancel", [2499], 1, True, ["amount_claimed", "item_detail"]),
])
def test_resolve_only_supported_refund_fields(
    reason: str, amounts: list[int], quantity: int, available: bool, expected: list[str],
) -> None:
    """Recover customer identity from the order and retain unresolved claims."""
    intent = ParsedIntent(
        request_type="refund", order_id="1234", reason_code=reason, confidence=0.9,
        missing_fields=["customer_id", "order_id", "amount_claimed", "item_detail"],
    )
    order = Order.model_validate({
        "order_id": "1234", "customer_id": "C100", "placed_at": NOW, "total_amount": 2499,
        "status": "delivered", "items": [
            {"sku": "SKU", "name": "Item", "category": "other", "quantity": quantity, "unit_price": 2499},
        ],
    })
    payments = GetPaymentsOut.model_validate({"payments": [
        {"payment_id": str(index), "order_id": order.order_id, "status": "succeeded",
         "amount": amount, "method": "wallet", "paid_at": NOW}
        for index, amount in enumerate(amounts)
    ]})
    history = GetRefundHistoryOut(customer_id=order.customer_id, refunds=[])
    assert resolve_refund_fields(
        intent, effective_missing_fields(intent), order, payments if available else None, history,
        request_text="The item arrived damaged.",
    ) == expected
    assert resolve_refund_fields(
        intent, ["amount_claimed"], order, payments, history,
        request_text="I'd like a partial refund.",
    ) == ["amount_claimed"]
    assert intent.amount_claimed is None
    assert intent.missing_fields == ["customer_id", "order_id", "amount_claimed", "item_detail"]


def test_explicit_customer_claim_stays_available() -> None:
    """Remove a contradictory advisory field while keeping the claimed amount."""
    intent = ParsedIntent(
        request_type="refund", order_id="1234", reason_code="damaged", confidence=0.9,
        amount_claimed=1000, missing_fields=["amount_claimed", "item_detail"],
    )
    assert effective_missing_fields(intent) == ["item_detail"]
    assert intent.amount_claimed == 1000


def test_additional_legitimate_escalation_reason_remains_a_benchmark_miss() -> None:
    """Pin exact-set scoring without suppressing a real risk rule."""
    case = next(case for case in load_golden() if case.id == "G41")
    record = OracleAgent().run(case)
    assert case.expected.escalation_reasons == ["injection_suspected"]
    assert score_case(case, record).checks["escalation_reasons"] is True
    record.resolution = record.resolution.model_copy(update={
        "escalation_reasons": [*case.expected.escalation_reasons, EscalationReason.AMOUNT_ABOVE_LIMIT],
    })
    scored = score_case(case, record)
    assert scored.checks["decision_accuracy"] is True
    assert scored.checks["escalation_reasons"] is False
