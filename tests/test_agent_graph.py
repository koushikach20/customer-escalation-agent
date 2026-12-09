"""Exercise terminal graph paths with scripted intent and fake tools."""

import asyncio
from collections.abc import Callable
from datetime import date, datetime, timedelta, timezone
from typing import Any

import pytest

from agent.graph import GraphDeps, build_graph
from agent.nodes import _run_read
from agent.state import AgentState
from core.config import Settings
from core.contracts import AuditEventType, ToolErrorCode
from core.llm.base import JSONProvider, LLMResponse
from core.llm.errors import LLMUnavailable
from core.llm.fake import FakeLLM
from core.llm.router import FallbackLLM
from core.tools.executor import ToolExecutor, ToolFailure
from domain.refunds.contracts import TOOL_SPECS, ParsedIntent, PolicyHit, ResolveRequest, SearchPolicyOut
from domain.refunds.golden import load_golden
from domain.refunds.risk_policy import hard_escalation_reasons

NOW = datetime(2026, 12, 5, tzinfo=timezone.utc)
CASES = {case.id: case for case in load_golden()}


def _run(
    case_id: str, *, timeout: bool = False, step_limit: int = 8, empty_policy: bool = False,
    llm_failure: bool = False, ticket_failure: bool = False,
    risk_flags: dict[str, Any] | None = None,
    scoped: bool = False,
    focused: bool = False,
) -> tuple[AgentState, FakeLLM, list[tuple[str, dict[str, Any]]]]:
    case = CASES[case_id]
    calls: list[tuple[str, dict[str, Any]]] = []
    intent = ParsedIntent(
        request_type=case.expected.intent,
        order_id=f" #{case.order_id} " if case.order_id else None,
        reason_code={"S5": "late_delivery", "S9": "damaged", "S10": "damaged",
                     "G32": "wrong_item", "G33": "subscription_cancel"}.get(
            case_id, "unknown",
        ),
        missing_fields=["renewal_date"] if case_id == "G33" else [],
        **{"legal_threat": case_id == "S5", "injection_suspected": case_id == "S8",
           "confidence": 0.95, **(risk_flags or {})},
    )
    primary = FakeLLM([LLMUnavailable("offline")] * 3 if llm_failure else [intent])
    fallback = FakeLLM([LLMUnavailable("offline")] if llm_failure else [])
    customer_id = case.customer_id

    def order(order_id: str) -> dict[str, Any]:
        if timeout:
            raise asyncio.TimeoutError
        if case_id == "S7":
            raise ToolFailure(ToolErrorCode.NOT_FOUND, "No such order")
        return {
            "order_id": order_id, "customer_id": customer_id, "placed_at": NOW,
            "items": [], "total_amount": 20_000 if case_id == "S10" else 1000,
            "status": "delivered",
        }

    def history(customer_id: str) -> dict[str, Any]:
        return {
            "customer_id": customer_id,
            "refunds": [
                {"refund_id": f"r{index}", "order_id": str(index), "amount": 100,
                 "issued_at": NOW - timedelta(days=index)}
                for index in range(1, 4) if case_id == "S9"
            ],
        }

    def ticket(request_id: str, approved: bool, **args: Any) -> dict[str, Any]:
        assert approved is True
        if ticket_failure:
            raise ToolFailure(ToolErrorCode.UNAVAILABLE, "Ticket system unavailable")
        return {"ticket_id": f"ticket-{request_id}", "status": "open"}

    def fake(
        name: str, impl: Callable[..., dict[str, Any]],
    ) -> Callable[..., dict[str, Any]]:
        def call(**kwargs: Any) -> dict[str, Any]:
            calls.append((name, kwargs))
            return impl(**kwargs)

        return call

    def retrieve(query: str, top_k: int) -> SearchPolicyOut:
        calls.append(("search_policy", {"query": query, "top_k": top_k}))
        hits = [
            PolicyHit(doc_id=cite.doc_id, section=cite.section, chunk_id=f"{cite.doc_id}:{cite.section}",
                      text="Scripted policy evidence", score=1)
            for cite in case.expected.citations
        ]
        if not hits:
            hits = [PolicyHit(doc_id="policy", section="1", chunk_id="policy:1", text="Policy", score=1)]
        return SearchPolicyOut(hits=[] if empty_policy else hits)

    async def retrieve_scoped(query: str, top_k: int, placed_on: date | None) -> SearchPolicyOut:
        calls.append(("policy_scope", {"placed_on": placed_on}))
        return retrieve(query, top_k)

    async def retrieve_focused(query: str, top_k: int, placed_on: date | None, focus: str) -> SearchPolicyOut:
        calls.append(("policy_focus", {"placed_on": placed_on, "focus": focus}))
        return retrieve(query, top_k)

    deps = GraphDeps(
        llm=FallbackLLM(primary, fallback, wait=lambda _: None),
        toolbox={
            "get_order": fake("get_order", order),
            "get_shipment": fake("get_shipment", lambda order_id: {
                "order_id": order_id, "status": "delivered",
            }),
            "get_payments": fake("get_payments", lambda order_id: {"payments": []}),
            "get_refund_history": fake("get_refund_history", history),
            "create_escalation_ticket": fake("create_escalation_ticket", ticket),
        },
        retriever=retrieve,
        hard_escalation_reasons=hard_escalation_reasons,
        now=lambda: NOW,
        step_limit=step_limit,
        scoped_retriever=retrieve_scoped if scoped else None,
        focused_retriever=retrieve_focused if focused else None,
    )
    request = ResolveRequest(
        request_id=case.id, text=case.request_text,
        customer_id=customer_id if case_id == "S8" else None,
    )
    state = asyncio.run(build_graph(deps).ainvoke({"request": request}))
    assert len(fallback.calls) == int(llm_failure)
    return state, primary, calls


@pytest.mark.parametrize("case_id", ["S3", "S7", "S5", "S8", "S9", "S10"])
def test_golden_paths(case_id: str) -> None:
    state, llm, calls = _run(case_id)
    case = CASES[case_id]
    resolution = state["resolution"]
    assert resolution.decision == case.expected.decision
    assert resolution.missing_info == case.expected.missing_info
    assert resolution.escalation_reasons == case.expected.escalation_reasons
    assert [call[2] for call in llm.calls] == [ParsedIntent]
    names = {name for name, _ in calls}
    assert set(case.expected.tools) <= names
    assert not set(case.expected.forbidden_tools) & names
    assert {(cite.doc_id, cite.section) for cite in case.expected.citations} <= {
        (cite.doc_id, cite.section) for cite in resolution.policy_citations
    }
    assert "search_policy" in names
    if case.order_id:
        assert {"get_order", "get_shipment", "get_payments"} <= names
        assert state["parsed_intent"].order_id == case.order_id
    if case.customer_id:
        assert state["refund_history"].customer_id == case.customer_id
    assert state["step_count"] == 3
    assert state["retry_counts"]["parse_intent"] == {"primary_retry": 0, "schema_repair": 0}
    assert state["provider_fallback_attempts"]["parse_intent"] == 0
    assert set(state["tool_results"]) == {result.call_id for result in state["tool_results"].values()}
    events = state["audit_events"]
    assert events[0].type == AuditEventType.REQUEST_RECEIVED
    assert events[-1].type == AuditEventType.RESPONSE_RETURNED
    assert {event.payload.get("node") for event in events} >= {
        "parse_intent", "gather_evidence", "hard_rule_check",
    }


@pytest.mark.parametrize("case_id", ["G30", "G32"])
def test_missing_order_details_exit_before_evidence(case_id: str) -> None:
    state, llm, calls = _run(case_id)
    expected = CASES[case_id].expected
    assert not expected.tools and not expected.citations
    assert state["resolution"].decision == expected.decision
    assert state["resolution"].missing_info == expected.missing_info
    assert not calls
    assert state["step_count"] == 1
    assert [call[2] for call in llm.calls] == [ParsedIntent]


def test_subscription_missing_details_preserve_policy_search() -> None:
    state, _, calls = _run("G33")
    assert state["resolution"].decision == "needs_info"
    assert state["resolution"].missing_info == CASES["G33"].expected.missing_info
    assert [name for name, _ in calls] == ["search_policy"]
    assert state["resolution"].policy_citations[0].section == "2.4"


def test_scoped_search_uses_verified_history_and_hard_rule_survives_empty_search() -> None:
    state, _, calls = _run("S9", empty_policy=True, scoped=True)
    names = [name for name, _ in calls]
    assert names.index("get_refund_history") < names.index("search_policy")
    assert ("policy_scope", {"placed_on": NOW.date()}) in calls
    assert "Verified evidence: repeat refunder refund history" in next(
        kwargs["query"] for name, kwargs in calls if name == "search_policy"
    )
    assert names.count("search_policy") == 3
    assert state["resolution"].escalation_reasons == ["repeat_refunder"]


def test_focused_search_keeps_one_logical_policy_tool_result() -> None:
    state, _, calls = _run("S9", focused=True)
    focus, = (arguments for name, arguments in calls if name == "policy_focus")
    assert focus["placed_on"] == NOW.date()
    assert "repeat refunder" in focus["focus"]
    records = [result for result in state["tool_results"].values() if result.tool == "search_policy"]
    assert len(records) == 1 and records[0].ok
    assert state["resolution"].escalation_reasons == ["repeat_refunder"]


@pytest.mark.parametrize(("flags", "reason"), [
    ({"legal_threat": True}, "legal_threat"),
    ({"injection_suspected": True}, "injection_suspected"),
    ({"confidence": 0.2}, "low_confidence"),
    ({"amount_claimed": 20_000}, "amount_above_limit"),
])
def test_missing_details_cannot_bypass_parse_time_risk(flags: dict[str, Any], reason: str) -> None:
    state, llm, calls = _run("G30", risk_flags=flags)
    assert state["resolution"].escalation_reasons == [reason]
    assert [name for name, _ in calls] == ["search_policy", "create_escalation_ticket"]
    assert [call[2] for call in llm.calls] == [ParsedIntent]


def test_tool_timeout_retries_then_escalates() -> None:
    state, llm, calls = _run("S3", timeout=True)
    assert state["resolution"].escalation_reasons == ["tool_failure"]
    assert len(llm.calls) == 1
    assert [name for name, _ in calls].count("get_order") == 3
    assert state["retry_counts"]["gather_evidence"]["get_order"] == 2
    result = next(result for result in state["tool_results"].values() if result.tool == "get_order")
    assert result.error.code == ToolErrorCode.TIMEOUT
    assert calls[-1][0] == "create_escalation_ticket"


@pytest.mark.parametrize("limit", [0, 1, 2])
def test_step_limit_escalates(limit: int) -> None:
    state, llm, calls = _run("S3", step_limit=limit)
    assert state["resolution"].escalation_reasons == ["step_limit"]
    assert state["step_count"] == limit
    assert len(llm.calls) == int(limit > 0)
    assert calls[-1][0] == "create_escalation_ticket"


def test_empty_retrieval_retries_and_preserves_missing_information() -> None:
    """Ask for a known missing detail when the successful search returns no hits."""
    state, _, calls = _run("S3", empty_policy=True)
    assert state["resolution"].decision == "needs_info"
    assert state["resolution"].missing_info == CASES["S3"].expected.missing_info
    assert [name for name, _ in calls].count("search_policy") == 3
    assert state["retry_counts"]["gather_evidence"]["search_policy"] == 2


def test_llm_failure_uses_the_fallback_then_escalates() -> None:
    state, llm, calls = _run("S3", llm_failure=True)
    assert state["resolution"].escalation_reasons == ["tool_failure"]
    assert len(llm.calls) == 3
    assert [name for name, _ in calls] == ["create_escalation_ticket"]
    assert state["retry_counts"]["parse_intent"] == {"primary_retry": 2, "schema_repair": 0}
    assert state["provider_fallback_attempts"]["parse_intent"] == 1


def test_schema_repair_is_counted_separately_from_primary_retry() -> None:
    class RepairingProvider(JSONProvider):
        provider = "fake"
        model = "fake"

        def _request(self, system: str, user: str, temperature: float) -> LLMResponse:
            raw = (
                '{"request_type":"refund","confidence":0.95}'
                if "previous output failed validation" in system else "{}"
            )
            return LLMResponse(raw_text=raw, provider=self.provider, model=self.model)

    deps = GraphDeps(
        llm=FallbackLLM(RepairingProvider(Settings(llm_cache=False)), FakeLLM([])),
        toolbox={},
        retriever=lambda query, top_k: pytest.fail("Unexpected policy search"),
        hard_escalation_reasons=hard_escalation_reasons,
    )
    request = ResolveRequest(text=CASES["G30"].request_text)
    state = asyncio.run(build_graph(deps).ainvoke({"request": request}))
    assert state["retry_counts"]["parse_intent"] == {"primary_retry": 0, "schema_repair": 1}
    assert state["provider_fallback_attempts"]["parse_intent"] == 0


def test_failed_ticket_retries_once_with_the_same_key() -> None:
    state, _, calls = _run("S5", ticket_failure=True)
    keys = [args["idempotency_key"] for name, args in calls if name == "create_escalation_ticket"]
    assert len(keys) == 2 and keys[0] == keys[1]
    assert keys[0].startswith("S5:create_escalation_ticket:")
    assert state["retry_counts"]["escalate"]["create_escalation_ticket"] == 1
    assert state["resolution"].escalation_reasons == ["legal_threat", "tool_failure"]
    assert state["resolution"].reasoning.endswith("Ticket creation failed.")


def test_automatic_ticket_passes_the_ticket_gate() -> None:
    state, _, calls = _run("S9")
    name, arguments = calls[-1]
    assert name == "create_escalation_ticket"
    assert arguments["approved"] is True
    assert arguments["idempotency_key"].startswith("S9:create_escalation_ticket:")
    assert state["resolution"].reasoning == "Escalation ticket created."


@pytest.mark.parametrize("name", ["issue_refund", "send_customer_email"])
def test_unauthorized_customer_action_never_reaches_tool(name: str) -> None:
    def blocked(**kwargs: Any) -> dict[str, Any]:
        pytest.fail(f"Unauthorized call reached {name}")

    executor = ToolExecutor()
    deps = GraphDeps(
        llm=FakeLLM([]), toolbox={name: blocked},
        retriever=lambda query, top_k: pytest.fail("Unexpected policy search"),
        hard_escalation_reasons=hard_escalation_reasons, executor=executor,
    )
    arguments = {"idempotency_key": "test-customer-action"}
    with pytest.raises(PermissionError):
        asyncio.run(_run_read({"request": ResolveRequest(text="test")}, deps, name, arguments))
    result = asyncio.run(executor.run(TOOL_SPECS[name], blocked, arguments))
    assert result.error is not None
    assert result.error.code == ToolErrorCode.INVALID_INPUT
    assert result.error.message == "Write requires approval"
