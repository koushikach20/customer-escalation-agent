"""Refund-specific proposal consistency and material policy evidence."""

from datetime import timedelta

from domain.refunds.contracts import (
    Decision, Order, PolicyHit, ReasonCode, Resolution, Shipment, ShipmentStatus,
)
from domain.refunds.damage_evidence import recorded_damage_photo
from domain.refunds.search_context import VERSION_CUTOFF, transition_clause


def proposal_blocker(reason: ReasonCode, order: Order | None) -> str | None:
    """Prevent approval where the available records cannot establish issuance conditions."""
    if reason == ReasonCode.CHANGED_MIND:
        return ("Change-of-mind returns require confirmation of unused condition and original packaging. "
                "Ask for missing confirmation. Refund issuance also requires a scheduled pickup, "
                "which the available tools cannot verify. Do not propose issuance.")
    if reason == ReasonCode.SUBSCRIPTION_CANCEL:
        return "A subscription refund requires verified renewal and service usage evidence."
    if (order and order.status == "delivered" and order.items
            and all(item.category == "gift_card" for item in order.items)
            and reason != ReasonCode.DUPLICATE_CHARGE):
        return "Issued gift cards are non-refundable except for a verified duplicate charge."
    return None


def _timely_damage(order: Order, shipment: Shipment | None) -> bool:
    if (not shipment or shipment.order_id != order.order_id or not shipment.delivered_at
            or recorded_damage_photo(shipment) != "attached"):
        return False
    reported = max(e.ts for e in shipment.events if e.status == ShipmentStatus.DAMAGE_REPORTED)
    if (reported.tzinfo is None) != (shipment.delivered_at.tzinfo is None):
        return False
    return timedelta(0) <= reported - shipment.delivered_at <= timedelta(hours=48)


def material_citations(
    draft: Resolution, reason: ReasonCode, order: Order | None, shipment: Shipment | None,
    applicable: list[PolicyHit],
) -> Resolution:
    """Supplement a cited governing rule only with retrieved supporting clauses."""
    if not order or draft.decision not in {Decision.ELIGIBLE, Decision.NOT_ELIGIBLE}:
        return draft
    cited = {(c.doc_id, c.section) for c in draft.policy_citations}
    wanted = set()
    if order.placed_at.date() < VERSION_CUTOFF and any(
        doc == "refund-policy-v2" and not transition_clause(doc, section) for doc, section in cited
    ):
        wanted.add(("refund-policy-v3", "1.2"))
    if (draft.decision == Decision.ELIGIBLE and reason == ReasonCode.DAMAGED
            and order.items and all(item.category == "electronics" for item in order.items)
            and any((doc, "2.1") in cited for doc in ("refund-policy-v2", "refund-policy-v3"))
            and _timely_damage(order, shipment)):
        wanted.add(("electronics-policy", "1.1"))
    extra = [hit.citation() for hit in applicable if (hit.doc_id, hit.section) in wanted - cited]
    return draft.model_copy(update={"policy_citations": [*draft.policy_citations, *extra]})
