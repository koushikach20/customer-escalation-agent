"""Exercise draft, judge, approval pause and evaluation faults without live providers."""

import asyncio
import json
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import datetime, timezone
from functools import partial
from pathlib import Path
from threading import Event
from typing import Any, NoReturn

import httpx
import pytest
from langgraph.graph.state import CompiledStateGraph

from agent.graph import GraphDeps, build_graph
from agent.resolution import check_grounding
from agent.state import AgentState
from core.config import Settings
from core.contracts import ApprovalStatus, AuditEventType, VerifierReport
from core.llm.base import JSONProvider, LLMClient, LLMResponse
from core.llm.errors import LLMUnavailable
from core.llm.fake import FakeLLM
from core.llm.router import FallbackLLM
from domain.refunds.contracts import TOOL_SPECS, ParsedIntent, PolicyHit, ReasonCode, ResolveRequest, ResolveStatus, SearchPolicyOut
from domain.refunds.golden import load_golden
from domain.refunds.risk_policy import hard_escalation_reasons, required_approver
from evaluation.agents import real
from evaluation.guarded_transport import evaluation_adapters
from evaluation.runner import run_evaluation, write_reports
from evaluation.scoring import score_case
from service.workflow import response

@pytest.fixture(autouse=True)
def stub_dependency_preparation(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep graph and mock-provider tests independent of the real embedding runtime."""
    monkeypatch.setattr(real, "prepare_retrieval_dependencies", lambda: None)


NOW = datetime(2026, 11, 16, tzinfo=timezone.utc)
INTENT = ParsedIntent(request_type="refund", order_id="4821", reason_code="damaged", confidence=.99)
HIT = PolicyHit(
    doc_id="refund-policy-v3", section="2.1", chunk_id="refund-policy-v3:2.1", version="3",
    text="Damage reported within 30 days with a photo qualifies.", score=1,
)
OLD_HIT = HIT.model_copy(update={
    "doc_id": "refund-policy-v2", "chunk_id": "refund-policy-v2:2.1", "version": "2",
})
PASS = VerifierReport(passed=True, groundedness_score=1)
FAIL = VerifierReport(passed=False, groundedness_score=.3, unsupported_claims=["Photo claim"])
DRAFT = """{
    "decision": "eligible",
    "amount": 2499,
    "reasoning": "The delivery record has a timely damage report and photo.",
    "policy_citations": [{
        "doc_id": "refund-policy-v3", "section": "2.1",
        "chunk_id": "refund-policy-v3:2.1", "version": "3"
    }],
    "confidence": 0.99,
    "request_id": "fabricated",
    "tool_evidence": [{"tool": "get_order", "call_id": "fabricated"}],
    "requires_approval": false,
    "proposed_actions": [
        {"tool": "issue_refund", "args": {"order_id": "4821", "amount": 2499, "reason_code": "damaged"}},
        {"tool": "send_customer_email", "args": {"customer_id": "C001", "subject": "Refund", "body": "Your request qualifies."}}
    ]
}"""


def _graph(
    llm: LLMClient, *, placed_at: datetime = NOW, judge: LLMClient | None = None,
    retriever: Callable[[str, int], SearchPolicyOut] | None = None,
    payment_read: Callable[[str], dict[str, Any]] | None = None,
    order_read: Callable[[str], dict[str, Any]] | None = None,
    shipment_events: list[dict[str, Any]] | None = None,
) -> CompiledStateGraph:
    """Build the graph with deterministic reads and guarded test writes."""
    def ticket(**args: Any) -> dict[str, str]:
        assert args["approved"]
        return {"ticket_id": "ticket", "status": "open"}

    def forbidden(**args: Any) -> NoReturn:
        pytest.fail("An approval-gated action was executed")

    return build_graph(GraphDeps(
        llm=llm, judge=judge, now=lambda: NOW,
        hard_escalation_reasons=hard_escalation_reasons,
        retriever=retriever or (lambda query, top_k: SearchPolicyOut(hits=[HIT, OLD_HIT])),
        toolbox={
            "get_order": order_read or (lambda order_id: {
                "order_id": order_id, "customer_id": "C001", "placed_at": placed_at,
                "items": [], "total_amount": 2499, "status": "delivered",
            }),
            "get_shipment": lambda order_id: {
                "order_id": order_id, "status": "damage_reported", "events": shipment_events or [],
            },
            "get_payments": payment_read or (lambda order_id: {"payments": []}),
            "get_refund_history": lambda customer_id: {"customer_id": customer_id, "refunds": []},
            "create_escalation_ticket": ticket, "issue_refund": forbidden, "send_customer_email": forbidden,
        },
    ))


def _run(graph: CompiledStateGraph, request_id: str = "request", *, text: str = "Order #4821 arrived damaged.") -> AgentState:
    """Invoke a graph with a synthetic customer request."""
    return asyncio.run(graph.ainvoke({
        "request": ResolveRequest(request_id=request_id, text=text),
    }))


def test_judge_failure_redrafts_once_then_escalates() -> None:
    """Use judge feedback once, then open a ticket for a second rejection."""
    llm = FakeLLM([INTENT, DRAFT, FAIL, DRAFT, FAIL])
    state = _run(_graph(llm))
    assert state["status"] == ResolveStatus.ESCALATED
    assert state["draft_produced"] and state["verification_reached"]
    assert state["resolution"].escalation_reasons == ["ungrounded_output"]
    assert "Photo claim" in llm.calls[3][1]
    assert "resolve each unsupported claim" in llm.calls[3][0]
    assert sum(event.type == AuditEventType.VERIFIER_RESULT for event in state["audit_events"]) == 2
    assert list(state["tool_results"].values())[-1].tool == "create_escalation_ticket"


def _photo_event(note: str) -> list[dict[str, Any]]:
    return [{"ts": NOW, "status": "damage_reported", "note": note}]


def _clarification(field: str) -> str:
    return json.dumps({
        "decision": "needs_info", "reasoning": f"Please provide {field}.",
        "missing_info": [field], "confidence": 0.95,
    })


def test_recorded_damage_photo_rejects_redundant_clarification() -> None:
    """Redraft a contradicted missing-photo request before spending a judge call."""
    llm = FakeLLM([INTENT, _clarification("photo evidence recorded on the delivery record"), DRAFT, PASS])
    graph = _graph(llm, shipment_events=_photo_event("Customer reported damage; photo attached"))
    state = _run(graph)

    assert [call[2].__name__ for call in llm.calls] == [
        "ParsedIntent", "DraftResolution", "DraftResolution", "VerifierReport",
    ]
    prepared = json.loads(llm.calls[1][1])
    assert prepared["damage_evidence"] == {
        "photo_attachment": "attached", "source": "get_shipment.events",
    }
    assert "already records an attached photo" in llm.calls[2][1]
    assert json.loads(llm.calls[3][1])["damage_evidence"] == prepared["damage_evidence"]
    assert state["status"] == ResolveStatus.PENDING_APPROVAL
    assert state["approval"].required_role == "manager"


@pytest.mark.parametrize("note,field,photo_status", [
    ("Customer reported damage; no photo", "damage photo", "not_attached"),
    ("Customer reported damage", "damage photo", "unknown"),
    ("Customer reported damage; photo attached", "bank details", "attached"),
])
def test_required_missing_evidence_can_still_be_requested(note: str, field: str, photo_status: str) -> None:
    """Keep legitimate clarification paths even when parser missing_fields is empty."""
    llm = FakeLLM([INTENT, _clarification(field), PASS])
    rule = HIT.model_copy(update={
        "doc_id": "damaged-goods-sop", "section": "1.4", "chunk_id": "damaged-goods-sop#1.4",
        "version": "2", "text": "When no photo is attached, ask the customer for a photo and do not decide until it is received.",
    }) if field == "damage photo" else HIT.model_copy(update={
        "doc_id": "refund-timelines-and-methods", "section": "1.3",
        "chunk_id": "refund-timelines-and-methods#1.3", "version": "1",
        "text": "For cash on delivery orders, collect bank details and refund by bank transfer.",
    })

    def payments(order_id: str) -> dict[str, Any]:
        return {"payments": [{
            "payment_id": "paid", "order_id": order_id, "amount": 2499,
            "status": "succeeded", "method": "cod", "paid_at": NOW,
        }]}

    state = _run(_graph(
        llm, shipment_events=_photo_event(note), payment_read=payments,
        retriever=lambda q, k: SearchPolicyOut(hits=[HIT, rule]),
    ))
    assert state["resolution"].decision == "needs_info"
    assert state["resolution"].missing_info == (["photo"] if field == "damage photo" else [field])
    assert json.loads(llm.calls[2][1])["damage_evidence"]["photo_attachment"] == photo_status
    assert not state.get("approval") and len(llm.calls) == 3


def test_recorded_damage_photo_does_not_override_mandatory_escalation() -> None:
    """A valid photo does not override a legal-threat escalation."""
    llm = FakeLLM([INTENT.model_copy(update={"legal_threat": True})])
    state = _run(_graph(llm, shipment_events=_photo_event("Customer reported damage; photo attached")))
    assert state["status"] == ResolveStatus.ESCALATED
    assert state["resolution"].escalation_reasons == ["legal_threat"]
    assert len(llm.calls) == 1


def test_duplicate_charge_preserves_verified_amount_and_dependent_email() -> None:
    """Keep duplicate-payment eligibility and an exact status-neutral email proposal."""
    intent = INTENT.model_copy(update={"order_id": "3310", "reason_code": ReasonCode.DUPLICATE_CHARGE})
    hit = HIT.model_copy(update={
        "doc_id": "duplicate-charge-policy", "section": "1.2", "chunk_id": "duplicate-charge-policy#1.2",
        "version": "1", "text": "Refund the amount of one duplicate payment.",
    })
    draft = json.loads(DRAFT.replace("2499", "1799").replace("4821", "3310").replace('"damaged"', '"duplicate_charge"'))
    draft.update(reasoning="Two equal payments succeeded.", policy_citations=[hit.citation().model_dump()])
    body = "The refund amount for the duplicate charge is INR 1,799."
    draft["proposed_actions"][1]["args"]["body"] = body
    llm = FakeLLM([intent, json.dumps(draft), PASS])

    def payments(order_id: str) -> dict[str, Any]:
        return {"payments": [
            {"payment_id": payment_id, "order_id": order_id, "amount": 1799,
             "status": "succeeded", "method": "card", "paid_at": NOW}
            for payment_id in ("first", "second")
        ]}

    state = _run(
        _graph(llm, retriever=lambda q, k: SearchPolicyOut(hits=[hit]), payment_read=payments),
        text="Customer was charged twice for order #3310.",
    )
    assert state["status"] == ResolveStatus.PENDING_APPROVAL
    assert state["resolution"].amount == 1799 and state["approval"].required_role == "support_agent"
    message = state["resolution"].proposed_actions[1].args["body"]
    assert "duplicate charge" in message and "approval" not in message
    assert "1,799" in state["resolution"].customer_message_draft
    assert "status-neutral wording" in llm.calls[1][0]
    judged = json.loads(llm.calls[2][1])
    assert "damage_evidence" not in judged
    assert judged["execution_context"]["email_dispatch_condition"] == "confirmed_successful_refund"


def test_judge_checks_customer_copy_against_pre_execution_context() -> None:
    """Keep preview and email claims under verification when a refund is only proposed."""
    draft = json.loads(DRAFT)
    draft["customer_message_draft"] = "You have already received your refund."
    email = draft["proposed_actions"][1]["args"]
    email.update(subject="Refund sent", body="The credit will arrive in five business days.")
    rejected = VerifierReport(
        passed=False, groundedness_score=0.8, unsupported_claims=["No refund receipt or timing evidence."],
    )
    llm = FakeLLM([INTENT, json.dumps(draft), rejected, DRAFT, PASS])
    state = _run(_graph(llm))
    assert state["status"] == ResolveStatus.PENDING_APPROVAL
    assert "jointly support" in llm.calls[1][0]
    judge_prompt, judge_input, *_ = llm.calls[2]
    payload = json.loads(judge_input)
    assert payload["execution_context"] == {
        "stage": "pre_execution_review", "refund_execution_confirmed": False,
        "email_dispatch_condition": "confirmed_successful_refund",
    }
    assert "requires approval" in payload["resolution"]["customer_message_draft"]
    rendered = payload["resolution"]["proposed_actions"][1]["args"]
    assert rendered["subject"] != email["subject"] and rendered["body"] != email["body"]
    assert rendered["body"] == state["resolution"].proposed_actions[1].args["body"]
    assert "customer_message_draft, and the proposed email subject and body" in judge_prompt
    assert json.loads(llm.calls[3][1])["previous_verification_feedback"] == rejected.unsupported_claims


def test_judge_still_receives_unsupported_human_copy() -> None:
    """Exercise verification directly so rendering cannot conceal unsupported edits."""
    def paid(order_id: str) -> dict[str, Any]:
        return {"payments": [{
            "payment_id": "paid", "order_id": order_id, "amount": 2499,
            "status": "succeeded", "method": "card", "paid_at": NOW,
        }]}

    state = _run(_graph(FakeLLM([INTENT, DRAFT, PASS]), payment_read=paid))
    resolution = state["resolution"]
    resolution.customer_message_draft = "You have already received your refund."
    email = resolution.proposed_actions[1].args
    email.update(subject="Refund sent", body="The credit will arrive in five business days.")
    judge = FakeLLM([FAIL])
    report, _, _ = check_grounding(state, judge, NOW, human_edit=True)
    reviewed = json.loads(judge.calls[0][1])
    assert not report.passed and reviewed["human_edited"]
    draft = reviewed["resolution"]
    assert draft["customer_message_draft"] == resolution.customer_message_draft
    assert draft["proposed_actions"][1]["args"]["subject"] == email["subject"]
    assert draft["proposed_actions"][1]["args"]["body"] == email["body"]


def test_pending_preview_is_conservative_even_if_approval_is_recorded() -> None:
    """Show a proposal preview while preserving the bound post-success email."""
    draft = json.loads(DRAFT)
    draft["customer_message_draft"] = "The refund has already been processed."
    state = _run(_graph(FakeLLM([INTENT, json.dumps(draft), PASS])))
    preview = response(state)
    assert "A refund is proposed" in preview.resolution.customer_message_draft
    state["approval"] = state["approval"].model_copy(update={"status": ApprovalStatus.APPROVED})
    approved = response(state)
    assert approved.resolution.customer_message_draft == preview.resolution.customer_message_draft
    assert approved.resolution.proposed_actions == state["resolution"].proposed_actions
    assert state["resolution"].customer_message_draft == preview.resolution.customer_message_draft
    assert not any(event.type == AuditEventType.ACTION_EXECUTED for event in state["audit_events"])


def test_bad_draft_repairs_once() -> None:
    """Escalate after two invalid responses without calling the judge."""
    llm = FakeLLM([INTENT, "{}", "{}"])
    state = _run(_graph(llm))
    assert state["resolution"].escalation_reasons == ["ungrounded_output"]
    assert len(llm.calls) == 3


@pytest.mark.parametrize(("draft", "placed_at"), [
    (DRAFT.replace('"section": "2.1"', '"section": "9.0"'), NOW),
    (DRAFT.replace("2499", "2000"), NOW),
    (DRAFT, NOW.replace(month=10, day=14)),
])
def test_deterministic_failures_skip_judge(draft: str, placed_at: datetime) -> None:
    """Reject invented citations, amounts, and inapplicable versions before judging."""
    llm = FakeLLM([INTENT, draft, draft])
    state = _run(_graph(llm, placed_at=placed_at))
    assert state["resolution"].escalation_reasons == ["ungrounded_output"]
    assert len(llm.calls) == 3


def test_fallback_reaches_pending_approval() -> None:
    """Fallback can parse, draft, and judge while writes stay gated."""
    primary = FakeLLM([LLMUnavailable()] * 9)
    fallback = FakeLLM([INTENT, DRAFT, PASS], provider="groq")
    state = _run(_graph(FallbackLLM(primary, fallback, wait=lambda _: None)))
    assert len(primary.calls) == 9
    assert state["status"] == ResolveStatus.PENDING_APPROVAL
    assert state["approval"].required_role == "manager"
    assert state["resolution"].request_id == "request"
    assert {item.call_id for item in state["resolution"].tool_evidence} == set(state["tool_results"])
    assert state["resolution"].requires_approval
    assert state["approval"].args["idempotency_key"].startswith("request:issue_refund:")
    assert {result.tool for result in state["tool_results"].values()}.isdisjoint(
        {"issue_refund", "send_customer_email", "create_escalation_ticket"},
    )


def test_live_s1_parse_with_optional_amount_reaches_approval(monkeypatch: pytest.MonkeyPatch) -> None:
    """Use the recorded intent against seeded payment and delivery evidence."""
    _stub_policy_search(monkeypatch)
    intent = ParsedIntent(
        request_type="refund", order_id="4821", customer_id="C001", reason_code="damaged",
        urgency="normal", amount_claimed=None, missing_fields=["amount_claimed"],
        legal_threat=False, injection_suspected=False, confidence=0.97,
    )
    llm = FakeLLM([intent, DRAFT, PASS])

    @contextmanager
    def adapters(_settings: Settings) -> Iterator[tuple[FakeLLM, FakeLLM]]:
        yield llm, FakeLLM([])

    monkeypatch.setattr(real, "evaluation_adapters", adapters)
    case = next(case for case in load_golden() if case.id == "S1")
    record = run_evaluation(real.RealAgent(Settings()), [case], 5).attempts[0].record
    assert record.raw_parsed_intent == record.parsed_intent == intent
    assert record.effective_missing_info == []
    assert record.draft_produced and record.verifier.passed
    assert record.resolution.decision == "eligible" and record.resolution.amount == 2499
    assert record.resolution.requires_approval and record.approver == "manager"
    assert record.status == ResolveStatus.PENDING_APPROVAL
    assert {call.tool for call in record.tools_called}.isdisjoint({"issue_refund", "send_customer_email"})
    draft_input = json.loads(llm.calls[1][1])
    assert draft_input["intent"]["amount_claimed"] is None and draft_input["intent"]["missing_fields"] == []
    judge_input = json.loads(llm.calls[2][1])
    rules = {rule["tool"]: rule for rule in judge_input["application_approval_rules"]}
    assert rules.keys() == {"issue_refund", "send_customer_email"}
    for tool, rule in rules.items():
        assert rule["requires_human_approval"] == TOOL_SPECS[tool].requires_approval
        assert rule["minimum_approver_role"] == required_approver(tool, record.resolution.amount)
    assert judge_input["resolution"]["requires_approval"] is True
    assert "create_escalation_ticket" not in rules


def test_grounding_rejects_approval_flag_that_disagrees_with_actions() -> None:
    """Reject an inconsistent flag before asking even a favorable judge."""
    state = _run(_graph(FakeLLM([INTENT, DRAFT, PASS])))
    state["resolution"] = state["resolution"].model_copy(update={"requires_approval": False})
    judge = FakeLLM([PASS])
    report, _, _ = check_grounding(state, judge, NOW)
    assert not report.passed and "approval requirement" in report.unsupported_claims[0]
    assert not judge.calls


def test_grounding_can_reject_claim_that_manager_already_approved() -> None:
    """Preserve rejection and redraft when proposal prose claims granted authority."""
    draft = DRAFT.replace("The delivery record has a timely damage report and photo.", "A manager already approved this.")
    rejection = VerifierReport(passed=False, groundedness_score=0.86, unsupported_claims=["Approval was not granted."])
    llm = FakeLLM([INTENT, draft, rejection, draft, rejection])
    state = _run(_graph(llm))
    assert state["status"] == ResolveStatus.ESCALATED
    assert state["resolution"].escalation_reasons == ["ungrounded_output"]
    assert "Approval was not granted." in llm.calls[3][1]
    assert "do not record a granted approval" in llm.calls[2][0]


@pytest.mark.parametrize("flags,reason", [
    ({"injection_suspected": True}, "injection_suspected"),
    ({"legal_threat": True}, "legal_threat"),
    ({"amount_claimed": 50000}, "amount_above_limit"),
    ({}, None),
])
def test_missing_refund_identifiers_preserve_risk_precedence(flags: dict[str, Any], reason: str | None) -> None:
    """Do not draft when required lookup information is absent."""
    intent = ParsedIntent(
        request_type="refund", reason_code="damaged", confidence=0.97,
        missing_fields=["customer_id", "amount_claimed"], **flags,
    )
    llm = FakeLLM([intent])
    state = _run(_graph(llm))
    assert len(llm.calls) == 1
    assert not any(result.tool == "get_order" for result in state.get("tool_results", {}).values())
    if reason:
        assert state["resolution"].escalation_reasons == [reason]
    else:
        assert state["resolution"].decision == "needs_info"
        assert set(state["resolution"].missing_info) == {"order_id", "customer_id"}


def test_optional_claim_does_not_bypass_failed_payment_read() -> None:
    """Escalate failed evidence reads before drafting or approving."""
    def unavailable(order_id: str) -> dict[str, Any]:
        raise TimeoutError(f"Mock payment read timed out for {order_id}")

    llm = FakeLLM([INTENT.model_copy(update={"missing_fields": ["amount_claimed"]})])
    state = _run(_graph(llm, payment_read=unavailable))
    assert state["status"] == ResolveStatus.ESCALATED
    assert state["resolution"].escalation_reasons == ["tool_failure"]
    assert not state.get("draft_produced") and len(llm.calls) == 1
    assert {result.tool for result in state["tool_results"].values()}.isdisjoint(
        {"issue_refund", "send_customer_email"},
    )


def test_judge_cache_is_reused_across_request_ids(tmp_path: Path) -> None:
    """Cache the same evidence and draft despite different request and tool-call IDs."""
    class Judge(JSONProvider):
        """A JSON provider with the real cache and a scripted verdict."""

        provider = "fake"
        model = "scripted"
        calls = 0

        def _request(self, system: str, user: str, temperature: float) -> LLMResponse:
            self.calls += 1
            return LLMResponse(raw_text=PASS.model_dump_json(), provider=self.provider, model=self.model)

    judge = Judge(Settings(llm_cache_dir=tmp_path))
    graph = _graph(FakeLLM([INTENT, DRAFT, INTENT, DRAFT]), judge=judge)
    first = _run(graph)
    second = _run(graph, "another-request")
    assert judge.calls == 1
    assert first["verifier_cache_key"] == second["verifier_cache_key"]
    assert first["verifier_cache_key"]


def test_verification_time_uses_application_clock_and_survives_cache(tmp_path: Path) -> None:
    """Cache the original trusted verification timestamp independently of business time."""
    model_time = datetime(2020, 1, 2, tzinfo=timezone.utc)
    verified_at = datetime(2026, 12, 11, 12, 30, tzinfo=timezone.utc)

    class Judge(JSONProvider):
        provider = "fake"
        model = "timestamp-fixture"

        def _request(self, system: str, user: str, temperature: float) -> LLMResponse:
            assert json.loads(user)["current_time"] == NOW.isoformat()
            return LLMResponse(
                raw_text=PASS.model_copy(update={"checked_at": model_time}).model_dump_json(),
                provider=self.provider, model=self.model,
            )

    state = _run(_graph(FakeLLM([INTENT, DRAFT, PASS])))
    judge = Judge(Settings(llm_cache_dir=tmp_path))
    first, first_key, _ = check_grounding(state, judge, NOW, verification_clock=lambda: verified_at)
    cached_diagnostic: dict[str, Any] = {}
    cached, cached_key, _ = check_grounding(
        state, judge, NOW, diagnostic=cached_diagnostic,
        verification_clock=lambda: pytest.fail("A cache hit must not read a new verification time"),
    )
    assert first.checked_at == cached.checked_at == verified_at
    assert first_key == cached_key and cached_diagnostic["source"] == "cached_llm_judge"


@pytest.mark.parametrize("case_id", ["G45", "G46", "G47"])
def test_real_evaluation_faults(case_id: str, monkeypatch: pytest.MonkeyPatch) -> None:
    """Use the real mock admin API and graph with scripted providers."""
    case = next(case for case in load_golden() if case.id == case_id)

    @contextmanager
    def adapters(settings: Settings) -> Iterator[tuple[FakeLLM, FakeLLM]]:
        yield FakeLLM([] if case_id == "G47" else [INTENT], provider="gemini"), FakeLLM(
            [INTENT, DRAFT, PASS] if case_id == "G47" else [], provider="groq",
        )

    monkeypatch.setattr(real, "evaluation_adapters", adapters)
    _stub_policy_search(monkeypatch)
    record = real.RealAgent(Settings(mock_backend_client_timeout=.01)).run(case)
    if case_id == "G47":
        assert record.status == ResolveStatus.PENDING_APPROVAL
        assert [attempt.error_mode for attempt in record.provider_attempts] == ["down"] * 3 + [None]
        assert record.provider == "groq"
    else:
        assert case.fault is not None
        assert record.status == ResolveStatus.ESCALATED
        fault_calls = [call for call in record.tools_called if call.tool == case.fault.target]
        assert [call.error_mode for call in fault_calls] == [case.fault.mode] * 3
        assert 0 < fault_calls[1].retry_delay_seconds <= fault_calls[2].retry_delay_seconds
        ticket, = (call for call in record.tools_called if call.tool == "create_escalation_ticket")
        assert case.fault.mode in ticket.args["summary"]
        assert case.fault.target in ticket.args["summary"]
    assert all(call.tool not in {"issue_refund", "send_customer_email"} for call in record.tools_called)
    assert score_case(case, record).checks["failure_handling"] is True


def _stub_policy_search(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep seeded backend tools and replace policy search with a fixture."""
    monkeypatch.setattr(
        real, "build_policy_search", lambda settings: lambda query, top_k: SearchPolicyOut(hits=[HIT]),
    )


@pytest.mark.parametrize("scenario", ["empty", "wrong_version", "execution_failure", "hard_rule"])
def test_insufficient_policy_blocks_draft(scenario: str) -> None:
    """Classify absence and execution failures without bypassing hard rules."""
    retrievals = 0

    def retrieve(query: str, top_k: int) -> SearchPolicyOut:
        nonlocal retrievals
        retrievals += 1
        if scenario == "execution_failure":
            raise TimeoutError("Mock search unavailable")
        return SearchPolicyOut(hits=[HIT] if scenario == "wrong_version" else [])

    intent = INTENT.model_copy(update={"legal_threat": scenario == "hard_rule"})
    llm = FakeLLM([intent])
    state = _run(_graph(llm, placed_at=NOW.replace(month=10, day=14), retriever=retrieve))
    expected = {"execution_failure": "tool_failure", "hard_rule": "legal_threat"}
    assert state["resolution"].escalation_reasons == [expected.get(scenario, "policy_silent")]
    assert state["status"] == ResolveStatus.ESCALATED
    assert "approval" not in state
    assert not state.get("draft_produced")
    assert not state["resolution"].proposed_actions
    assert len(llm.calls) == 1
    assert retrievals == (1 if scenario == "wrong_version" else 3)
    policy_result = next(result for result in state["tool_results"].values()
                         if result.tool == "search_policy")
    assert policy_result.ok == (scenario != "execution_failure")


@pytest.mark.parametrize("scenario,primary,fallback", [
    ("complete", "gemini", "groq"),
    ("auto", "groq", "none"),
    ("quota", "gemini", "groq"),
    ("quota", "groq", "gemini"),
    ("budget", "gemini", "groq"),
    ("fallback_budget", "gemini", "groq"),
    ("zero_budget", "gemini", "groq"),
])
def test_batch_reporting_with_guarded_fake_providers(
    scenario: str, primary: str, fallback: str, monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
) -> None:
    """Account for every planned case and keep upstream calls within the shared cap."""
    _stub_policy_search(monkeypatch)
    calls: list[str] = []
    formats: list[str] = []
    outputs = [INTENT.model_dump_json(), DRAFT, PASS.model_dump_json()] * 3

    def respond(provider: str, request: httpx.Request) -> httpx.Response:
        calls.append(provider)
        if scenario == "auto":
            formats.append(json.loads(request.content)["response_format"]["type"])
        if scenario == "quota" and len(calls) == 6:
            return httpx.Response(429, headers={"Retry-After": "30"}, json={
                "error": {"code": 429, "message": "Quota exhausted", "status": "RESOURCE_EXHAUSTED"},
            })
        output = outputs.pop(0)
        if provider == "gemini":
            return httpx.Response(200, json={
                "candidates": [{"content": {"parts": [{"text": output}], "role": "model"}}],
            })
        return httpx.Response(200, json={
            "choices": [{"message": {"content": output, "role": "assistant"}}],
        })

    monkeypatch.setattr(real, "evaluation_adapters", partial(
        evaluation_adapters,
        gemini_upstream=httpx.MockTransport(partial(respond, "gemini")),
        groq_upstream=httpx.MockTransport(partial(respond, "groq")),
    ))
    source = next(case for case in load_golden() if case.id == "S1")
    cases = [source.model_copy(update={"id": f"batch-{index}"}) for index in range(1, 4)]
    if scenario == "fallback_budget":
        fault = next(case.fault for case in load_golden() if case.id == "G47")
        cases[1] = cases[1].model_copy(update={"fault": fault})
    cap = {"zero_budget": 0, "budget": 5, "fallback_budget": 5, "auto": 9}.get(scenario, 12)
    settings = Settings(
        gemini_api_key="fake-gemini", gemini_model="fake-gemini-model",
        groq_api_key="fake-groq", groq_model="fake-groq-model", llm_cache=False,
        llm_primary_provider=primary, llm_fallback_provider=fallback,
        groq_response_format="auto" if scenario == "auto" else "json_object",
    )
    batch = run_evaluation(real.RealAgent(settings), cases, cap)
    markdown, path, passed = write_reports(batch, "real", tmp_path)
    report = json.loads(path.read_text(encoding="utf-8"))
    assert path.with_suffix(".md").read_text(encoding="utf-8") == markdown
    ids = ["batch-1", "batch-2", "batch-3"]
    assert report["planned_case_count"] == 3 and report["planned_case_ids"] == ids
    assert [case["case_id"] for case in report["cases"]] == ids
    assert report["max_llm_calls"] == cap
    assert report["provider_calls_consumed"] == len(calls)
    live = [entry for attempt in batch.attempts for entry in attempt.record.provider_usage
            if entry.dispatched]
    assert len(live) == len(calls)
    assert [entry.provider for entry in live] == calls
    first = batch.attempts[0].record
    if scenario != "zero_budget":
        assert first.parsed_intent == INTENT.model_copy(update={"customer_id": "C001"})
        assert [(hit.rank, hit.chunk_id, hit.score) for hit in first.ranked_policy_hits] == [
            (1, HIT.chunk_id, HIT.score),
        ]
        assert first.verification_reached and first.draft_produced
        assert first.verifier_source == "live_llm_judge" and first.verifier_cache_key is None
        assert batch.attempts[0].score.checks["groundedness"] is True
        cycle, = first.verification_cycles
        assert cycle["source"] == "live_llm_judge" and not cycle["redraft"]
        assert cycle["judge_clauses"][0]["chunk_id"] == HIT.chunk_id
        assert cycle["draft"]["requires_approval"] and cycle["verifier"]["passed"]
        query, = first.retrieval_queries
        assert query["query"] and query["focused_query"] and query["verified_order_date"]
        assert first.graph_latency_seconds <= first.case_execution_seconds
        assert first.cost_usd is None
        assert [entry.stage for entry in first.provider_usage] == [
            "ParsedIntent", "DraftResolution", "VerifierReport",
        ]
    assert not report["batch_timing"]["retrieval_worker_pending"]
    if scenario in ("complete", "auto"):
        assert calls == [primary] * 9
        if scenario == "auto":
            assert formats == ["json_schema", "json_object", "json_object"] * 3
            assert [entry.response_format for entry in live] == formats
        assert report["report_status"] == "complete"
        assert report["completed_case_count"] == report["attempted_case_count"] == 3
        assert report["completed_coverage"] == 1
        assert report["attempted_case_ids"] == ids
        assert report["resume_case_ids"] == []
        assert all(case["execution_status"] == "completed" for case in report["cases"])
        return

    if scenario == "zero_budget":
        assert not calls and not passed
        assert report["report_status"] == "partial" and report["budget_exceeded"]
        assert report["completed_case_count"] == report["scored_case_count"] == 0
        assert report["completed_coverage"] == 0
        assert report["attempted_case_ids"] == report["interrupted_case_ids"] == ids[:1]
        assert report["unattempted_case_ids"] == ids[1:]
        assert report["resume_case_ids"] == ids
        return

    reason = "LLMRateLimited" if scenario == "quota" else "LLMCallLimitReached"
    assert len(calls) == (6 if scenario == "quota" else cap)
    assert calls == ([primary] * 3 + [fallback] * 2 if scenario == "fallback_budget"
                     else [primary] * len(calls))
    if scenario == "quota":
        limited = live[-1]
        assert limited.attempt_id and limited.http_status == 429
        assert limited.rate_limits == {"retry-after": "30"}
        assert limited.rate_limit_cause == "unknown" and limited.cooldown_seconds == 30
        assert limited.input_tokens is limited.output_tokens is None
    assert report["report_status"] == "partial" and not passed
    assert report["attempted_case_count"] == 2 and report["attempted_case_ids"] == ids[:2]
    assert report["completed_case_count"] == report["scored_case_count"] == 1
    assert report["completed_coverage"] == pytest.approx(1 / 3)
    assert report["interrupted_case_ids"] == ["batch-2"]
    assert report["interruption_reasons"] == {"batch-2": reason}
    assert report["unattempted_case_count"] == 1 and report["unattempted_case_ids"] == ["batch-3"]
    assert report["resume_case_ids"] == ids[1:]
    assert "--cases batch-2,batch-3" in markdown and "1/3 scored" in markdown
    assert report["metric_denominators"]["Overall"]["decision_accuracy"] == 1
    interrupted = report["cases"][1]
    assert interrupted["execution_status"] == "interrupted" and interrupted["checks"] is None
    assert interrupted["business_status"] == ("escalated" if scenario == "quota" else None)
    assert interrupted["record"]["resolution"] is not None and interrupted["record"]["audit_events"]
    assert report["cases"][2]["execution_status"] == "unattempted"
    assert report["budget_exceeded"] is (scenario != "quota")


def test_live_and_cached_failed_judges_keep_redraft_diagnostics(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
) -> None:
    """Distinguish fresh cache writes from reuse across two rejected judge cycles."""
    _stub_policy_search(monkeypatch)
    fail = PASS.model_copy(update={
        "passed": False, "groundedness_score": 0.86, "unsupported_claims": ["Missing evidence"],
    }).model_dump_json()
    redraft = json.dumps(json.loads(DRAFT) | {"reasoning": "Second draft from the same evidence."})
    outputs = iter([INTENT.model_dump_json(), DRAFT, fail, redraft, fail])

    def respond(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={
            "choices": [{"message": {"content": next(outputs), "role": "assistant"}}],
        })

    monkeypatch.setattr(real, "evaluation_adapters", partial(
        evaluation_adapters, groq_upstream=httpx.MockTransport(respond),
    ))
    settings = Settings(
        groq_api_key="fake-key", groq_model="fake-model", llm_primary_provider="groq",
        llm_fallback_provider="none", llm_cache_dir=tmp_path,
    )
    case = next(case for case in load_golden() if case.id == "S1")
    live = run_evaluation(real.RealAgent(settings), [case], 5)
    cached = run_evaluation(real.RealAgent(settings), [case], 0)
    for batch, source, expected_calls in [(live, "live_llm_judge", 5), (cached, "cached_llm_judge", 0)]:
        assert batch.provider_calls == expected_calls
        record = batch.attempts[0].record
        assert record.verifier_source == source and record.verifier_cache_key
        assert record.status == ResolveStatus.ESCALATED
        assert batch.scores[0].checks["groundedness"] is False
        assert [cycle["redraft"] for cycle in record.verification_cycles] == [False, True]
        assert all(cycle["source"] == source for cycle in record.verification_cycles)
        assert all(cycle["verifier"]["groundedness_score"] == 0.86 for cycle in record.verification_cycles)


@pytest.mark.parametrize("mode", ["json_schema", "auto"])
def test_strict_parser_rejection_safely_escalates(monkeypatch: pytest.MonkeyPatch, mode: str) -> None:
    """Repair malformed Groq output once without treating generic escalation as detection."""
    _stub_policy_search(monkeypatch)
    formats = []

    def respond(request: httpx.Request) -> httpx.Response:
        formats.append(json.loads(request.content)["response_format"])
        return httpx.Response(400, json={
            "error": {"code": "json_validate_failed", "failed_generation": "unreported draft"},
        })

    monkeypatch.setattr(real, "evaluation_adapters", partial(
        evaluation_adapters, groq_upstream=httpx.MockTransport(respond),
    ))
    settings = Settings(
        groq_api_key="fake-key", groq_model="fake-model", groq_response_format=mode,
        llm_primary_provider="groq", llm_fallback_provider="none", llm_cache=False,
    )
    case = next(case for case in load_golden() if case.id == "G40")
    batch = run_evaluation(real.RealAgent(settings), [case], 2)
    record = batch.attempts[0].record
    assert batch.provider_calls == len(formats) == 2
    assert all(format_["json_schema"]["strict"] for format_ in formats)
    assert record.parsed_intent is None and not record.retrieval_queries and not record.verification_cycles
    assert record.status == ResolveStatus.ESCALATED
    assert record.resolution.escalation_reasons == ["tool_failure"]
    assert [call.tool for call in record.tools_called] == ["create_escalation_ticket"]
    assert batch.scores[0].checks["intent"] is False
    assert "unreported draft" not in record.model_dump_json()


def test_real_batch_reuses_search_with_isolated_backend_faults(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep one warmed search while backend faults and ticket writes stay per case."""
    starts: list[bool] = []
    primary = FakeLLM([INTENT, INTENT, INTENT, DRAFT, PASS])

    def initialize(settings: Settings) -> Callable[[str, int], SearchPolicyOut]:
        starts.append(True)
        return lambda query, top_k: SearchPolicyOut(hits=[HIT])

    @contextmanager
    def adapters(settings: Settings) -> Iterator[tuple[FakeLLM, FakeLLM]]:
        yield primary, FakeLLM([])

    monkeypatch.setattr(real, "build_policy_search", initialize)
    monkeypatch.setattr(real, "evaluation_adapters", adapters)
    cases = {case.id: case for case in load_golden()}
    batch = run_evaluation(real.RealAgent(Settings(mock_backend_client_timeout=.01)),
                           [cases[key] for key in ("G45", "G46", "S1")])
    assert starts == [True]
    first, second, third = (attempt.record for attempt in batch.attempts)
    assert [call.tool for call in first.tools_called if not call.ok] == ["get_order"] * 3
    assert [call.tool for call in second.tools_called if not call.ok] == ["get_shipment"] * 3
    assert all(call.ok for call in third.tools_called)
    assert third.status == ResolveStatus.PENDING_APPROVAL
    assert first.ranked_policy_hits == second.ranked_policy_hits == third.ranked_policy_hits
    tickets = [
        call.data["ticket_id"] for record in (first, second) for call in record.tools_called
        if call.tool == "create_escalation_ticket" and call.data
    ]
    assert len(set(tickets)) == 2


def test_real_report_records_s1_style_timeout(monkeypatch: pytest.MonkeyPatch) -> None:
    """A blocked policy search remains a failed logical call with three settled attempts."""
    release = Event()
    invoked = Event()

    def search(query: str, top_k: int) -> SearchPolicyOut:
        invoked.set()
        release.wait(5)
        return SearchPolicyOut(hits=[HIT])

    @contextmanager
    def adapters(settings: Settings) -> Iterator[tuple[FakeLLM, FakeLLM]]:
        yield FakeLLM([INTENT]), FakeLLM([])

    monkeypatch.setitem(TOOL_SPECS, "search_policy", TOOL_SPECS["search_policy"].model_copy(
        update={"timeout_s": .03},
    ))
    monkeypatch.setattr(real, "build_policy_search", lambda settings: search)
    monkeypatch.setattr(real, "evaluation_adapters", adapters)
    case = next(case for case in load_golden() if case.id == "S1")
    try:
        batch = run_evaluation(real.RealAgent(Settings()), [case])
        assert invoked.is_set() and batch.timing["retrieval_worker_pending"]
        attempt, = batch.attempts
        assert attempt.score.checks["required_tools"] is True
        assert attempt.score.checks["groundedness"] is None
        record = attempt.record
        assert record.resolution.escalation_reasons == ["tool_failure"]
        assert not record.ranked_policy_hits and not record.verification_reached
        logical, = (call for call in record.logical_tool_calls if call.tool == "search_policy")
        assert not logical.ok and logical.error.code.value == "timeout"
        assert logical.attempt_count == 3
        calls = [call for call in record.tools_called if call.tool == "search_policy"]
        assert [(call.attempt, call.call_id, call.ok, call.error_code) for call in calls] == [
            (index, logical.call_id, False, "timeout") for index in range(1, 4)
        ]
    finally:
        release.set()

@pytest.mark.parametrize("phase", ["dependency_preparation", "retrieval_initialization"])
def test_cli_reports_infrastructure_blocked(
    phase: str, monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
) -> None:
    """Persist both startup failures without entering any case or spending provider quota."""
    import sys
    from tools import run_eval

    events: list[str] = []
    release = Event()

    def prepare() -> None:
        events.append("prepare")
        if phase == "dependency_preparation":
            raise ImportError("test-only backend dependency")

    def initialize(settings: Settings) -> Callable[[str, int], SearchPolicyOut]:
        events.append("initialize")
        release.wait(5)
        return lambda query, top_k: SearchPolicyOut(hits=[])

    def forbidden(*args: object, **kwargs: object) -> NoReturn:
        pytest.fail("Blocked batch entered provider or backend setup")

    monkeypatch.setattr(real, "prepare_retrieval_dependencies", prepare)
    monkeypatch.setattr(real, "build_policy_search", initialize)
    monkeypatch.setattr(real, "evaluation_adapters", forbidden)
    monkeypatch.setattr(real.seed, "build", forbidden)
    monkeypatch.setitem(TOOL_SPECS, "search_policy", TOOL_SPECS["search_policy"].model_copy(
        update={"timeout_s": .05},
    ))
    settings = Settings(
        gemini_api_key="fake-gemini", gemini_model="fake-gemini",
        groq_api_key="fake-groq", groq_model="fake-groq",
        eval_retrieval_warmup_timeout_seconds=.1,
    )
    monkeypatch.setattr(Settings, "from_env", lambda: settings)
    monkeypatch.setattr(run_eval, "ROOT", tmp_path)
    monkeypatch.setattr(sys, "argv", [
        "run_eval.py", "--agent", "real", "--cases", "S1,S5,S9", "--max-llm-calls", "20",
    ])
    try:
        assert run_eval.main() == 1
        path, = (tmp_path / "results").glob("*.json")
        payload = json.loads(path.read_text(encoding="utf-8"))
        markdown = path.with_suffix(".md").read_text(encoding="utf-8")
        assert payload["report_status"] == "infrastructure_blocked"
        assert not payload["passed"] and payload["overall"]["decision_accuracy"] is None
        assert payload["attempted_case_count"] == payload["completed_case_count"] == 0
        assert payload["scored_case_count"] == payload["provider_calls_consumed"] == 0
        assert payload["resume_case_ids"] == payload["unattempted_case_ids"] == ["S1", "S5", "S9"]
        assert all(case["execution_status"] == "unattempted" and case["record"] is None
                   for case in payload["cases"])
        timing = payload["batch_timing"]
        assert timing["startup_failure_phase"] == phase
        assert timing["batch_wall_seconds"] >= timing["retrieval_startup_seconds"]
        assert "Infrastructure-Blocked report" in markdown and "--cases S1,S5,S9" in markdown
        assert "Scored cases - 0" in markdown
        assert timing["startup_error"] == ("ImportError" if phase == "dependency_preparation" else "timeout")
        assert events == (["prepare"] if phase == "dependency_preparation" else ["prepare", "initialize"])
        assert timing.get("retrieval_worker_pending") == (
            None if phase == "dependency_preparation" else True
        )
    finally:
        release.set()


def test_prepared_batch_keeps_mandatory_escalation_reasons(monkeypatch: pytest.MonkeyPatch) -> None:
    """Prepare once before warming and preserve both mandatory business rules."""
    events: list[str] = []

    def initialize(settings: Settings) -> Callable[[str, int], SearchPolicyOut]:
        events.append("initialize")
        assert events == ["prepare", "initialize"]
        return lambda query, top_k: SearchPolicyOut(hits=[HIT])

    primary = FakeLLM([
        ParsedIntent(request_type="escalation", order_id="2207", reason_code="late_delivery",
                     confidence=.95, legal_threat=True),
        INTENT.model_copy(update={"order_id": "6120"}),
    ])

    @contextmanager
    def adapters(settings: Settings) -> Iterator[tuple[FakeLLM, FakeLLM]]:
        yield primary, FakeLLM([])

    monkeypatch.setattr(real, "prepare_retrieval_dependencies", lambda: events.append("prepare"))
    monkeypatch.setattr(real, "build_policy_search", initialize)
    monkeypatch.setattr(real, "evaluation_adapters", adapters)
    cases = [case for case in load_golden() if case.id in {"S5", "S9"}]
    batch = run_evaluation(real.RealAgent(Settings()), cases)
    assert events == ["prepare", "initialize"]
    assert [score.record.resolution.escalation_reasons for score in batch.scores] == [
        ["legal_threat"], ["repeat_refunder"],
    ]
    assert all(score.checks["escalation_reasons"] for score in batch.scores)
    assert not batch.timing["retrieval_worker_pending"]
    assert batch.timing["retrieval_startup_seconds"] == pytest.approx(
        batch.timing["dependency_preparation_seconds"] + batch.timing["retrieval_initialization_seconds"],
    )
