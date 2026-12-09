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
from agent.state import AgentState
from core.config import Settings
from core.contracts import AuditEventType, VerifierReport
from core.llm.base import JSONProvider, LLMClient, LLMResponse
from core.llm.errors import LLMUnavailable
from core.llm.fake import FakeLLM
from core.llm.router import FallbackLLM
from domain.refunds.contracts import TOOL_SPECS, ParsedIntent, PolicyHit, ResolveRequest, ResolveStatus, SearchPolicyOut
from domain.refunds.golden import load_golden
from domain.refunds.risk_policy import hard_escalation_reasons
from evaluation.agents import real
from evaluation.guarded_transport import evaluation_adapters
from evaluation.runner import run_evaluation, write_reports
from evaluation.scoring import score_case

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
            "get_order": lambda order_id: {
                "order_id": order_id, "customer_id": "C001", "placed_at": placed_at,
                "items": [], "total_amount": 2499, "status": "delivered",
            },
            "get_shipment": lambda order_id: {"order_id": order_id, "status": "damage_reported"},
            "get_payments": lambda order_id: {"payments": []},
            "get_refund_history": lambda customer_id: {"customer_id": customer_id, "refunds": []},
            "create_escalation_ticket": ticket, "issue_refund": forbidden, "send_customer_email": forbidden,
        },
    ))


def _run(graph: CompiledStateGraph, request_id: str = "request") -> AgentState:
    """Invoke a graph for the damage claim used by the draft fixture."""
    return asyncio.run(graph.ainvoke({
        "request": ResolveRequest(request_id=request_id, text="Order #4821 arrived damaged."),
    }))


def test_judge_failure_redrafts_once_then_escalates() -> None:
    """Use judge feedback once, then open a ticket for a second rejection."""
    llm = FakeLLM([INTENT, DRAFT, FAIL, DRAFT, FAIL])
    state = _run(_graph(llm))
    assert state["status"] == ResolveStatus.ESCALATED
    assert state["draft_produced"] and state["verification_reached"]
    assert state["resolution"].escalation_reasons == ["ungrounded_output"]
    assert "Photo claim" in llm.calls[3][1]
    assert sum(event.type == AuditEventType.VERIFIER_RESULT for event in state["audit_events"]) == 2
    assert list(state["tool_results"].values())[-1].tool == "create_escalation_ticket"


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
    outputs = [INTENT.model_dump_json(), DRAFT, PASS.model_dump_json()] * 3

    def respond(provider: str, request: httpx.Request) -> httpx.Response:
        calls.append(provider)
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
    cap = {"zero_budget": 0, "budget": 5, "fallback_budget": 5}.get(scenario, 12)
    settings = Settings(
        gemini_api_key="fake-gemini", gemini_model="fake-gemini-model",
        groq_api_key="fake-groq", groq_model="fake-groq-model", llm_cache=False,
        llm_primary_provider=primary, llm_fallback_provider=fallback,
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
        assert first.graph_latency_seconds <= first.case_execution_seconds
        assert first.cost_usd is None
        assert [entry.stage for entry in first.provider_usage] == [
            "ParsedIntent", "DraftResolution", "VerifierReport",
        ]
    assert not report["batch_timing"]["retrieval_worker_pending"]
    if scenario == "complete":
        assert calls == [primary] * 9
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
