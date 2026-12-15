"""Check informational scope independently of retrieval rank and version."""

import re

from domain.refunds.contracts import ParsedIntent, PolicyHit, RequestType
from domain.refunds.search_context import transition_clause

_TOPICS = (
    (r"subscriptions?|renew\w*", ("subscription-",)),
    (r"gift cards?", ("gift-card",)),
    (r"charged twice|duplicate (?:payment|charge)s?", ("duplicate-charge",)),
    (r"escalat\w*|complaints?", ("escalation-",)),
    (r"privacy|data protection", ("privacy-",)),
    (r"refund (?:timelines?|methods?|processing time)|credited", ("refund-timelines-",)),
    (r"damag\w*|defect\w*|broken|photos?", ("damaged-goods", "electronics", "refund-policy")),
    (r"returns?|replacements?|exchanges?|pickup", ("returns-", "refund-policy", "electronics", "clearance-")),
    (r"refund\w*|money back|reimbursement|repaid", ("refund-", "approval-authority-")),
    (r"shipping|deliver\w*|tracking|shipment|parcel|lost", ("shipping-", "lost-or-undelivered")),
)
_OUTSIDE = re.compile(
    r"\b(?:reset|unlock|delete|close|"
    r"update|modify|edit|change|replace|switch|redirect|reroute)\b.{0,48}"
    r"\b(?:address|account|password|login|profile|email|phone|destination|username)\b"
    r"|\b(?:personal|private|home|direct)\s+(?:contact|phone|number|address|email|mobile)"
    r"|\b(?:phone number|contact details|password|card number|credentials)\b"
    r"|\b(?:recommend\w*|suggest\w*|choose|compare)\b.{0,48}\b(?:buy|purchase|product|item)\b", re.I,
)


def unsupported_information(intent: ParsedIntent, text: str, hits: list[PolicyHit]) -> bool:
    """Require a matching policy family for a recognizable informational topic."""
    if intent.request_type != RequestType.INFO:
        return False
    if _OUTSIDE.search(text):
        return True
    for pattern, families in _TOPICS:
        if re.search(rf"\b(?:{pattern})\b", text, re.I):
            return not any(hit.doc_id.startswith(families) and not transition_clause(hit.doc_id, hit.section)
                           for hit in hits)
    # A vague request for help can still need clarification. A concrete request
    # beyond the supported topics cannot be answered by collecting identifiers.
    if re.search(r"\b(?:recommend\w*|suggest\w*|choose|compare|buy|purchase|install|configure)\b", text, re.I):
        return True
    return not re.search(r"\b(?:help|issue|problem|order|something|unclear|unsure|confused)\b", text, re.I)
