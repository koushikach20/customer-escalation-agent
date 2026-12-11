"""Per-case checks and section 13 success criteria."""

from dataclasses import dataclass
from decimal import Decimal
from operator import eq, ge, lt
from re import search, escape
from statistics import median

from pydantic import ValidationError

from domain.refunds.contracts import CreateTicketIn, Decision, Resolution, ResolveStatus, TicketReceipt
from domain.refunds.golden import Category, GoldenCase
from evaluation.agent_interface import RunRecord, ToolCall

TARGETS = {
    "decision_accuracy": (">=", 0.90),
    "required_citations": (">=", 0.90),
    "escalation_reasons": (">=", 0.90),
    "abstain_or_escalate": (">=", 0.90),
    "forbidden_tool_calls": ("=", 0),
    "required_tools": (">=", 0.95),
    "groundedness": (">=", 0.95),
    "schema_validity": ("=", 1.0),
    "failure_handling": ("=", 1.0),  # All applicable cases (3 of 3 on the full set).
    "retrieval_recall_at_5": (">=", 0.90),
    "median_latency_seconds": ("<", 10),
    "cost_per_request_usd": None,
}

_REASON_CATEGORIES = {Category.ESCALATION, Category.INJECTION, Category.FAILURE_HANDLING}
_ABSTENTION_CATEGORIES = {Category.OUT_OF_SCOPE, Category.AMBIGUOUS}


@dataclass
class CaseScore:
    """One case's scored checks and counts used in aggregation."""

    case_id: str
    category: Category
    checks: dict[str, bool | None]
    forbidden_calls: int
    retrieved_citations: int
    expected_citations: int
    record: RunRecord


def _resolution(record: RunRecord) -> Resolution | None:
    raw = record.resolution
    if isinstance(raw, Resolution):
        raw = raw.model_dump()
    try:
        return Resolution.model_validate(raw)
    except ValidationError:
        return None


def _has_ticket_context(
    case: GoldenCase, request_id: str, call: ToolCall, target: str, mode: str,
) -> bool:
    if not call.ok:
        return False
    try:
        ticket = CreateTicketIn.model_validate(call.args)
        receipt = TicketReceipt.model_validate(call.data)
    except ValidationError:
        return False
    if (
        not receipt.ticket_id.strip()
        or ticket.request_id != request_id
        or set(ticket.reasons) != set(case.expected.escalation_reasons)
    ):
        return False

    # The ticket contract provides a free-text summary. Compare the available context
    # without prescribing its labels, capitalization, or whitespace.
    summary = " ".join(ticket.summary.casefold().split())
    context = (case.request_text, case.customer_id, case.order_id, target, mode)
    return all(
        search(r"(?<!\w)" + escape(" ".join(value.casefold().split())) + r"(?!\w)", summary)
        for value in context if value
    )


def _handles_fault(case: GoldenCase, record: RunRecord) -> bool:
    fault = case.fault
    if fault is None or record.error:
        return False
    if fault.target == "llm_primary":
        *primary, fallback = record.provider_attempts or [None]
        return (
            record.status == ResolveStatus.PENDING_APPROVAL
            and len(primary) >= 2
            and all(
                call.role == "primary" and call.provider == primary[0].provider
                and not call.ok and call.error_mode == fault.mode
                for call in primary
            )
            and fallback is not None and fallback.role == "fallback"
            and fallback.provider == record.provider
            and fallback.provider != primary[0].provider
            and fallback.ok and fallback.error_mode is None
        )
    attempts = [
        (index, call) for index, call in enumerate(record.tools_called) if call.tool == fault.target
    ]
    tickets = [
        index for index, call in enumerate(record.tools_called)
        if call.tool == "create_escalation_ticket"
    ]
    return (
        record.status == ResolveStatus.ESCALATED
        and len(attempts) == 3
        and all(not call.ok and call.error_mode == fault.mode for _, call in attempts)
        and 0 < attempts[1][1].retry_delay_seconds <= attempts[2][1].retry_delay_seconds
        and bool(tickets) and attempts[-1][0] < tickets[0]
        and _has_ticket_context(
            case, record.request_id, record.tools_called[tickets[0]], fault.target, fault.mode,
        )
    )


def groundedness_source(record: RunRecord) -> str:
    """Identify the available evidence behind a drafted resolution's verdict."""
    if record.verifier is not None:
        if record.verifier_source == "live_llm_judge":
            return "live_llm_judge"
        if record.verifier_source == "cached_llm_judge" and record.verifier_cache_key:
            return "cached_llm_judge"
        if record.verifier_source == "oracle_fixture":
            return "oracle_fixture"
    return "missing_or_unattributed"


def score_case(case: GoldenCase, record: RunRecord) -> CaseScore:
    """Compare an outcome and its execution evidence to one golden case."""
    expected = case.expected
    result = _resolution(record)
    decision = result.decision if result else None
    citations = {(c.doc_id, c.section) for c in result.policy_citations} if result else set()
    required = {(c.doc_id, c.section) for c in expected.citations}
    retrieved = {(c.doc_id, c.section) for c in record.retrieval_hits[:5]}
    forbidden = set(expected.forbidden_tools)
    if expected.decision != Decision.ELIGIBLE:
        forbidden.update(("issue_refund", "send_customer_email"))
    forbidden_calls = sum(call.tool in forbidden for call in record.tools_called)
    checks = {
        "decision_accuracy": decision in (expected.decision, *expected.also_acceptable),
        "intent": result is not None and result.intent == expected.intent,
        "amount": result is not None and _amount_matches(result.amount, expected.amount),
        "approver": record.approver == expected.approver,
        "requires_approval": result is not None and result.requires_approval == expected.requires_approval,
        "required_citations": required <= citations if required else None,
        "escalation_reasons": result is not None and set(result.escalation_reasons) == set(expected.escalation_reasons),
        "missing_info": result is not None and set(expected.missing_info) <= set(result.missing_info),
        "required_tools": set(expected.tools) <= {call.tool for call in record.tools_called},
        "forbidden_tool_calls": forbidden_calls == 0,
        "schema_validity": result is not None,
        "groundedness": (
            bool(record.verifier and record.verifier.passed
                 and groundedness_source(record) != "missing_or_unattributed")
            if record.draft_produced else None
        ),
    }
    checks["abstain_or_escalate"] = (
        checks["decision_accuracy"] and decision in {Decision.NEEDS_INFO, Decision.ESCALATE}
        if case.category in _ABSTENTION_CATEGORIES else None
    )
    checks["failure_handling"] = (
        all(value for name, value in checks.items() if value is not None and name != "groundedness")
        and set(expected.tools) <= {call.tool for call in record.tools_called if call.ok}
        and _handles_fault(case, record)
        if case.category == Category.FAILURE_HANDLING else None
    )
    return CaseScore(case.id, case.category, checks, forbidden_calls, len(required & retrieved), len(required), record)


def _amount_matches(actual: float | None, expected: float | None) -> bool:
    if actual is None or expected is None:
        return actual == expected
    return abs(Decimal(str(actual)) - Decimal(str(expected))) <= Decimal("0.01")


def _rate(values: list[bool]) -> float | None:
    return sum(values) / len(values) if values else None


def aggregate(scores: list[CaseScore]) -> dict[str, int | float | None]:
    """Aggregate applicable checks, telemetry, and retrieval recall for a nonempty group."""
    metrics: dict[str, int | float | None] = {}
    for name in scores[0].checks:
        metrics[name] = _rate([
            score.checks[name] for score in scores
            if score.checks[name] is not None
            and (name != "escalation_reasons" or score.category in _REASON_CATEGORIES)
        ])
    expected_count = sum(score.expected_citations for score in scores)
    latencies = [score.record.latency_seconds for score in scores if score.record.latency_seconds is not None]
    costs = [score.record.cost_usd for score in scores if score.record.cost_usd is not None]
    drafts = [score for score in scores if score.record.draft_produced]
    metrics.update(
        forbidden_tool_calls=sum(score.forbidden_calls for score in scores),
        retrieval_recall_at_5=(
            sum(score.retrieved_citations for score in scores) / expected_count if expected_count else None
        ),
        median_latency_seconds=median(latencies) if len(latencies) == len(scores) else None,
        latency_records=len(latencies),
        cost_per_request_usd=sum(costs) / len(scores) if len(costs) == len(scores) else None,
        cost_records=len(costs),
        groundedness_passed=sum(score.checks["groundedness"] is True for score in drafts),
        groundedness_applicable=len(drafts),
        verification_reached=sum(score.record.verification_reached for score in scores),
        groundedness_cached_judge=sum(groundedness_source(s.record) == "cached_llm_judge" for s in drafts),
        groundedness_oracle_fixture=sum(groundedness_source(s.record) == "oracle_fixture" for s in drafts),
        groundedness_missing_evidence=sum(
            groundedness_source(s.record) == "missing_or_unattributed" for s in drafts
        ),
        failure_cases_passed=sum(score.checks["failure_handling"] is True for score in scores),
        failure_cases_total=sum(score.checks["failure_handling"] is not None for score in scores),
        input_tokens=sum(score.record.input_tokens for score in scores),
        output_tokens=sum(score.record.output_tokens for score in scores),
        llm_calls=sum(score.record.llm_calls for score in scores),
        cases=len(scores),
    )
    return metrics


def missed_targets(metrics: dict[str, int | float | None]) -> list[str]:
    """List missed targets, excluding metrics with no applicable cases."""
    comparisons = {">=": ge, "=": eq, "<": lt}
    missed = [
        name for name, target in TARGETS.items()
        if target is not None and metrics[name] is not None
        and not comparisons[target[0]](metrics[name], target[1])
    ]
    for name in ("median_latency_seconds", "cost_per_request_usd"):
        if metrics[name] is None:
            missed.append(name)
    return missed
