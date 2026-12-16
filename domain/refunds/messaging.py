"""Customer copy for a proposed refund and its dependent notification."""

from domain.refunds.contracts import ReasonCode


def refund_preview(amount: float, currency: str) -> str:
    """Describe a proposal without implying authorization or execution."""
    return f"A refund is proposed for {currency} {amount:,.2f}. It requires approval."


def refund_email(reason: ReasonCode) -> dict[str, str]:
    """Keep the approved notification valid even after an amount-only edit."""
    topic = {
        ReasonCode.DAMAGED: "your damaged item",
        ReasonCode.DUPLICATE_CHARGE: "the duplicate charge",
    }.get(reason, "your order")
    return {
        "subject": "Refund information",
        "body": f"Thank you for contacting us. This refund relates to {topic}.",
    }
