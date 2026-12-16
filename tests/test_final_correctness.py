"""Offline graph comparisons for policy coverage, clarification and approval safety."""

import json
from datetime import timedelta

import pytest

from core.llm.errors import LLMAuthenticationFailed, LLMUnavailable
from core.llm.fake import FakeLLM
from core.llm.router import FallbackLLM
from domain.refunds.contracts import (
    GetPaymentsOut, GetRefundHistoryOut, Order, ParsedIntent, PolicyHit, ReasonCode,
    Resolution, SearchPolicyOut, Shipment,
)
from domain.refunds.decision import material_citations, proposal_blocker
from domain.refunds.information import canonical_fields, denial_fields, subscription_fields
from tests.test_p7 import DRAFT, HIT, INTENT, NOW, OLD_HIT, PASS, _graph, _run


def _hit(doc: str, section: str) -> PolicyHit:
    return PolicyHit(doc_id=doc, section=section, chunk_id=f"{doc}#{section}",
                     version="1", score=1, text="Fixture clause")


def _deny(hit: PolicyHit) -> str:
    return json.dumps({
        "decision": "not_eligible", "amount": 1899, "reasoning": "Outside policy conditions.",
        "confidence": 1, "policy_citations": [hit.citation().model_dump()],
    })


@pytest.mark.parametrize("decision,fields", [
    ("not_eligible", {}),
    ("needs_info", {"missing_info": ["photo evidence of damage"]}),
    ("escalate", {"escalation_reasons": ["fraud_suspected"]}),
])
def test_noneligible_amount_removed_before_judging(decision: str, fields: dict) -> None:
    draft = json.loads(_deny(HIT))
    draft.update(decision=decision, **fields)
    llm = FakeLLM([INTENT, json.dumps(draft), PASS])
    state = _run(_graph(llm))
    reviewed = json.loads(llm.calls[-1][1])["resolution"]
    assert reviewed["amount"] is None and state["resolution"].amount is None
    assert state["resolution"].decision == decision and not state.get("approval")
    if decision == "needs_info":
        assert reviewed["missing_info"] == ["photo"]


@pytest.mark.parametrize("text,fields", [
    ("Could you suggest a monitor for video editing?", []),
    ("Please update my delivery address.", ["new_address"]),
    ("Reset the password on my shopping account.", ["customer_id"]),
    ("Give me the director's private mobile number.", ["contact_name"]),
    ("What is the policy on subscription renewals?", []),
])
def test_uncovered_info_opens_only_ticket(text: str, fields: list[str]) -> None:
    llm = FakeLLM([ParsedIntent(request_type="info", missing_fields=fields, confidence=.95)])
    state = _run(_graph(llm), text=text)
    assert state["resolution"].escalation_reasons == ["policy_silent"]
    assert not state["resolution"].missing_info and not state.get("approval")
    assert len(llm.calls) == 1
    assert {t.tool for t in state["tool_results"].values()} == {"search_policy", "create_escalation_ticket"}


def test_supported_info_uses_draft_and_ambiguous_question_keeps_clarification() -> None:
    intent = ParsedIntent(request_type="info", confidence=.91)
    llm = FakeLLM([intent, _deny(HIT), PASS])
    state = _run(_graph(llm), text="Is physical damage covered by refund policy?")
    assert state["verification_reached"] and len(llm.calls) == 3
    vague = intent.model_copy(update={"missing_fields": ["reason_code", "other_detail"]})
    state = _run(_graph(FakeLLM([vague])), text="Can you help with this issue?")
    assert state["resolution"].missing_info == ["reason", "other_detail"]


@pytest.mark.parametrize("flag,reason", [
    ({"legal_threat": True}, "legal_threat"), ({"injection_suspected": True}, "injection_suspected"),
    ({"confidence": .5}, "low_confidence"),
])
def test_mandatory_risk_precedes_coverage(flag: dict, reason: str) -> None:
    intent = ParsedIntent(request_type="info", **{"confidence": 1, **flag})
    state = _run(_graph(FakeLLM([intent])), text="Please change my account email.")
    assert state["resolution"].escalation_reasons == [reason]


def _order(*categories: str) -> Order:
    return Order.model_validate({
        "order_id": "4821", "customer_id": "C001", "placed_at": NOW, "status": "delivered",
        "total_amount": 2499, "items": [
            {"sku": cat, "name": cat, "category": cat, "quantity": 1, "unit_price": 2499 / len(categories)}
            for cat in categories
        ],
    })


def _paid(*statuses: str) -> GetPaymentsOut:
    return GetPaymentsOut.model_validate({"payments": [
        {"payment_id": str(i), "amount": 2499, "status": status, "method": "card",
         "order_id": "4821", "paid_at": NOW} for i, status in enumerate(statuses)
    ]})


@pytest.mark.parametrize("statuses,clear", [
    (["succeeded"], True), (["failed", "succeeded"], True), (["failed"], False),
    ([], False), (["refunded", "succeeded"], False), (["succeeded", "succeeded"], False),
])
def test_gift_and_charge_denial_require_unambiguous_evidence(statuses: list[str], clear: bool) -> None:
    order = _order("gift_card")
    paid = _paid(*statuses)
    history = GetRefundHistoryOut(customer_id="C001", refunds=[])
    gift = INTENT.model_copy(update={"reason_code": ReasonCode.UNKNOWN})
    duplicate = INTENT.model_copy(update={"reason_code": ReasonCode.DUPLICATE_CHARGE})
    hits = [_hit("gift-card-policy", "1.1"), _hit("duplicate-charge-policy", "1.1")]
    for intent, gap in [(gift, "reason"), (duplicate, "amount_claimed")]:
        fields = [gap, "custom_field"]
        assert denial_fields(intent, fields, order, paid, history, hits, "") == (
            ["custom_field"] if clear else fields
        )
        assert denial_fields(intent, fields, order, None, history, hits, "") == fields
        assert denial_fields(intent, fields, order, paid, None, hits, "") == fields
        assert denial_fields(intent, fields, order, paid, history, [HIT], "") == fields
    assert denial_fields(gift, ["reason"], _order("gift_card", "apparel"), paid, history, hits, "") == ["reason"]
    assert proposal_blocker(ReasonCode.UNKNOWN, order)
    assert not proposal_blocker(ReasonCode.DUPLICATE_CHARGE, order)


@pytest.mark.parametrize("duplicate", [True, False])
def test_gift_card_exception_and_denial_reach_verification(duplicate: bool) -> None:
    gift = _hit("gift-card-policy", "1.1")
    exception = _hit("gift-card-policy", "1.2")
    policy = _hit("duplicate-charge-policy", "1.2")
    reason = ReasonCode.DUPLICATE_CHARGE if duplicate else ReasonCode.UNKNOWN
    intent = INTENT.model_copy(update={"reason_code": reason})
    proposal = json.loads(DRAFT.replace('"damaged"', '"duplicate_charge"'))
    proposal.update(reasoning="Two equal payments succeeded.",
                    policy_citations=[h.citation().model_dump() for h in (exception, policy)])
    llm = FakeLLM([intent, json.dumps(proposal) if duplicate else _deny(gift), PASS])
    paid = _paid("succeeded", "succeeded") if duplicate else _paid("succeeded")
    graph = _graph(
        llm, order_read=lambda order_id: _order("gift_card").model_dump(mode="json"),
        payment_read=lambda order_id: paid.model_dump(mode="json"),
        retriever=lambda q, k: SearchPolicyOut(hits=[gift, exception, policy]),
    )
    state = _run(graph, text="Charged twice for my gift card." if duplicate else "Can I refund my gift card?")
    assert state["verification_reached"] and len(llm.calls) == 3
    assert state["resolution"].decision == ("eligible" if duplicate else "not_eligible")
    assert bool(state.get("approval")) == duplicate


def test_single_success_goes_to_verified_denial() -> None:
    hit = _hit("duplicate-charge-policy", "1.3")
    intent = INTENT.model_copy(update={
        "reason_code": ReasonCode.DUPLICATE_CHARGE, "missing_fields": ["amount_claimed"],
    })
    llm = FakeLLM([intent, _deny(hit), PASS])
    state = _run(_graph(llm, payment_read=lambda order_id: _paid("failed", "succeeded").model_dump(mode="json"),
                        retriever=lambda q, k: SearchPolicyOut(hits=[hit])), text="I was charged twice.")
    assert state["resolution"].decision == "not_eligible"
    assert state["verification_reached"] and len(llm.calls) == 3


@pytest.mark.parametrize("timing,missing", [
    ("", True), (" 20 days ago", False), (" on 2026-10-02", False),
    (" on 2026-02-30", True), (" and complained 15 days ago", True),
])
def test_subscription_timing(timing: str, missing: bool) -> None:
    intent = ParsedIntent(request_type="refund", reason_code="subscription_cancel",
                          missing_fields=["customer_id"], confidence=.93)
    hit = _hit("subscription-cancellation-policy", "2.3")
    llm = FakeLLM([intent] if missing else [intent, _deny(hit), PASS])
    state = _run(_graph(llm, retriever=lambda q, k: SearchPolicyOut(hits=[hit])),
                 text=f"Refund my subscription renewed{timing}.")
    if missing:
        assert state["resolution"].missing_info == ["renewal_date"]
    else:
        assert state["verification_reached"] and state["resolution"].decision == "not_eligible"
    assert not state.get("approval")
    assert proposal_blocker(ReasonCode.SUBSCRIPTION_CANCEL, _order("other"))


def test_aliases_preserve_unrelated_details() -> None:
    assert canonical_fields(["reason_code", "reason", "damage photo", "photo", "photo timestamp",
                             "bank details"]) == ["reason", "photo", "photo timestamp", "bank details"]
    assert subscription_fields(["customer_id", "service_usage"], "Renewal", NOW.date()) == [
        "service_usage", "renewal_date",
    ]


def test_change_of_mind_cannot_issue_on_delivery_or_customer_claim() -> None:
    intent = INTENT.model_copy(update={"reason_code": ReasonCode.CHANGED_MIND})
    proposal = DRAFT.replace('"damaged"', '"changed_mind"')
    llm = FakeLLM([intent, proposal, proposal])
    state = _run(_graph(llm), text="Changed my mind. Unused, in original packaging. Pickup is booked.")
    assert state["resolution"].escalation_reasons == ["ungrounded_output"]
    assert "scheduled pickup" in llm.calls[-1][1] and not state.get("approval")
    denial = _run(_graph(FakeLLM([intent, _deny(HIT), PASS])), text="Changed my mind.")
    assert denial["resolution"].decision == "not_eligible"


def test_historical_delegation_added_only_before_cutoff_and_when_retrieved() -> None:
    delegation = _hit("refund-policy-v3", "1.2")
    llm = FakeLLM([INTENT, _deny(OLD_HIT), PASS])
    state = _run(_graph(llm, placed_at=NOW.replace(month=9),
                        retriever=lambda q, k: SearchPolicyOut(hits=[OLD_HIT, delegation])))
    reviewed = json.loads(llm.calls[-1][1])["resolution"]["policy_citations"]
    assert [c["doc_id"] for c in reviewed] == ["refund-policy-v2", "refund-policy-v3"]
    assert len(state["resolution"].policy_citations) == 2
    current = _run(_graph(FakeLLM([INTENT, _deny(HIT), PASS]),
                          retriever=lambda q, k: SearchPolicyOut(hits=[HIT, delegation])))
    assert len(current["resolution"].policy_citations) == 1


@pytest.mark.parametrize("category,hours,note,added", [
    ("electronics", 48, "photo attached", True), ("electronics", 49, "photo attached", False),
    ("electronics", 3, "no photo", False), ("home", 3, "photo attached", False),
])
def test_electronics_clause_requires_verified_damage(category: str, hours: int, note: str, added: bool) -> None:
    draft: Resolution = _run(_graph(FakeLLM([INTENT, DRAFT, PASS])))["resolution"]
    shipment = Shipment.model_validate({
        "order_id": "4821", "status": "damage_reported", "delivered_at": NOW,
        "events": [{"ts": NOW + timedelta(hours=hours), "status": "damage_reported", "note": note}],
    })
    hit = _hit("electronics-policy", "1.1")
    result = material_citations(draft, ReasonCode.DAMAGED, _order(category), shipment, [hit])
    assert (hit.citation() in result.policy_citations) is added
    assert material_citations(draft, ReasonCode.DAMAGED, _order(category), shipment, []) == draft


def test_permanent_fallback_rejection_terminates_safely() -> None:
    primary = FakeLLM([LLMUnavailable()] * 3)
    fallback = FakeLLM([LLMAuthenticationFailed()])
    state = _run(_graph(FallbackLLM(primary, fallback, wait=lambda _: None)))
    assert len(primary.calls) == 3 and len(fallback.calls) == 1
    assert state["resolution"].escalation_reasons == ["tool_failure"]
    assert not state.get("approval") and not state.get("draft_produced")
    assert [t.tool for t in state["tool_results"].values()] == ["create_escalation_ticket"]
