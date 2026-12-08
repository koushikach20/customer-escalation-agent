"""Parse requests, collect evidence, and resolve early exits."""

from asyncio import to_thread
from collections import Counter
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from inspect import isawaitable, iscoroutinefunction
from typing import Any

from core.contracts import (
    ApprovalRequest, AuditEvent, AuditEventType, ToolErrorCode, ToolEvidence, ToolKind, ToolResult, VerifierReport, utcnow,
)
from core.llm.base import JSONProvider, LLMAttempt, LLMClient, observe_llm_attempts
from core.llm.errors import LLMInvalidOutput, LLMRateLimited, LLMUnavailable
from core.llm.router import FallbackLLM
from core.tools.executor import ToolCallable, ToolExecutor, ToolFailure
from domain.refunds.contracts import (
    TOOL_IO, TOOL_SPECS, CreateTicketIn, Decision, EscalationReason, GetRefundHistoryOut,
    Order, ParsedIntent, ReasonCode, RequestType, Resolution, ResolveStatus, SearchPolicyOut, Urgency,
)

from domain.refunds.risk_policy import APPROVAL_TTL_HOURS, ApproverRole, required_approver

from agent.prompts import load_parse_prompt
from agent.resolution import applicable_policy_hits, check_grounding, generate_draft
from agent.state import AgentState

_EMPTY_POLICY = "No matching policy clauses"
_VALID_ORDER_ID = "valid order_id"
_TICKET_TOOL = "create_escalation_ticket"


@dataclass(frozen=True)
class GraphDeps:
    """Supply all external services and risk decisions to the graph."""

    llm: LLMClient
    toolbox: Mapping[str, ToolCallable]
    retriever: Callable[[str, int], SearchPolicyOut | Awaitable[SearchPolicyOut]]
    hard_escalation_reasons: Callable[
        [ParsedIntent, GetRefundHistoryOut | None, datetime, float | None], list[EscalationReason]
    ]
    executor: ToolExecutor = field(default_factory=ToolExecutor)
    now: Callable[[], datetime] = utcnow
    step_limit: int = 8
    judge: LLMClient | None = None


def _audit(
    state: AgentState, event: AuditEventType, *, actor: str = "agent", **payload: Any,
) -> None:
    state["audit_events"] = [
        *state.get("audit_events", []),
        AuditEvent(request_id=state["request"].request_id, type=event, actor=actor, payload=payload),
    ]


def _add_reasons(state: AgentState, *reasons: EscalationReason) -> None:
    state["escalation_reasons"] = list(dict.fromkeys([*state.get("escalation_reasons", []), *reasons]))


def parse_intent(state: AgentState, deps: GraphDeps) -> AgentState:
    """Parse the customer text through the injected JSON client."""
    state = state.copy()
    request = state["request"]
    _audit(state, AuditEventType.REQUEST_RECEIVED, node="parse_intent")
    attempts: Counter[LLMAttempt] = Counter()

    def record_attempt(attempt: LLMAttempt) -> None:
        attempts[attempt] += 1

    try:
        with observe_llm_attempts(record_attempt):
            result = deps.llm.generate_json(load_parse_prompt(), request.text, ParsedIntent)
    except (LLMUnavailable, LLMInvalidOutput) as error:
        _add_reasons(state, EscalationReason.TOOL_FAILURE)
        _audit(state, AuditEventType.TOOL_FAILED, node="parse_intent", error=type(error).__name__)
        return state
    finally:
        if attempts or isinstance(deps.llm, (FallbackLLM, JSONProvider)):
            _record_retries(state, "parse_intent", {
                "primary_retry": attempts["primary_retry"],
                "schema_repair": attempts["schema_repair"],
            })
            state["provider_fallback_attempts"] = {
                **state.get("provider_fallback_attempts", {}), "parse_intent": attempts["fallback"],
            }

    data = result.parsed.model_dump()
    if request.customer_id and request.customer_id.strip().lstrip("#").strip():
        data["customer_id"] = request.customer_id
        data["missing_fields"] = [name for name in data["missing_fields"] if name != "customer_id"]
    intent = ParsedIntent.model_validate(data)
    state["parsed_intent"] = intent
    state["early_needs_info"] = False
    state["missing_info"] = list(dict.fromkeys(intent.missing_fields))
    if intent.reason_code is ReasonCode.SUBSCRIPTION_CANCEL and not intent.order_id:
        # Subscription policy can use a renewal date without a store order.
        state["missing_info"] = [field for field in state["missing_info"] if field != "order_id"]
    if intent.request_type in {RequestType.REFUND, RequestType.REPLACEMENT}:
        if intent.reason_code is ReasonCode.UNKNOWN and "reason" not in state["missing_info"]:
            state["missing_info"].append("reason")
    if _missing_order_details(state):
        reasons = deps.hard_escalation_reasons(intent, None, deps.now(), intent.amount_claimed)
        _add_reasons(state, *reasons)
        state["early_needs_info"] = not reasons
    _audit(state, AuditEventType.INTENT_PARSED, node="parse_intent", provider=result.provider,
           confidence=intent.confidence)
    return state


def _missing_order_details(state: AgentState) -> bool:
    intent = state["parsed_intent"]
    missing = set(state["missing_info"])
    return (
        intent.request_type in {RequestType.REFUND, RequestType.REPLACEMENT}
        and not intent.order_id and not intent.customer_id
        and intent.reason_code is not ReasonCode.SUBSCRIPTION_CANCEL
        and "order_id" in missing and missing <= {"order_id", "reason"}
    )


def _checked_tool(name: str, tool: ToolCallable) -> ToolCallable:
    input_model, output_model = TOOL_IO[name]

    async def checked(**kwargs: Any) -> dict[str, Any]:
        authorization = {"approved": kwargs.pop("approved")} if name == _TICKET_TOOL else {}
        validated = input_model.model_validate(kwargs).model_dump(mode="json")
        if iscoroutinefunction(tool):
            raw = await tool(**validated, **authorization)
        else:
            raw = await to_thread(tool, **validated, **authorization)
        if isawaitable(raw):
            raw = await raw
        return output_model.model_validate(raw).model_dump(mode="json")

    return checked


def _record_retries(state: AgentState, node: str, counts: dict[str, int]) -> None:
    by_step = state.get("retry_counts", {})
    state["retry_counts"] = {**by_step, node: {**by_step.get(node, {}), **counts}}


async def _record_tool(
    state: AgentState, node: str, name: str,
    execute: Callable[[Callable[[int], None]], Awaitable[ToolResult]],
) -> ToolResult:
    attempts = 0

    def record_attempt(attempt: int) -> None:
        nonlocal attempts
        attempts = attempt

    result = await execute(record_attempt)
    state["tool_results"] = {**state.get("tool_results", {}), result.call_id: result}
    _record_retries(state, node, {name: max(0, attempts - 1)})
    _audit(state, AuditEventType.TOOL_CALLED, actor=f"tool:{name}", call_id=result.call_id,
           attempts=attempts)
    if result.error:
        _audit(state, AuditEventType.TOOL_FAILED, actor=f"tool:{name}", call_id=result.call_id,
               code=result.error.code.value)
    return result


async def _run_read(
    state: AgentState, deps: GraphDeps, name: str, arguments: dict[str, Any],
) -> ToolResult:
    spec = TOOL_SPECS[name]
    if spec.kind is not ToolKind.READ:
        raise PermissionError("Evidence gathering only accepts read tools")

    search_attempts = 0

    async def search_policy(query: str, top_k: int) -> dict[str, Any]:
        nonlocal search_attempts
        search_attempts += 1
        retry_empty = search_attempts <= spec.max_retries
        if iscoroutinefunction(deps.retriever):
            received = await deps.retriever(query, top_k)
        else:
            received = await to_thread(deps.retriever, query, top_k)
        hits = await received if isawaitable(received) else received
        # Use the executor's backoff, then retain an empty result as a successful read.
        if not hits.hits and retry_empty:
            raise ToolFailure(ToolErrorCode.UNAVAILABLE, _EMPTY_POLICY)
        return hits.model_dump(mode="json")

    def invoke(**kwargs: Any) -> Any:
        return deps.toolbox[name](**kwargs)

    tool = search_policy if name == "search_policy" else invoke
    return await _record_tool(state, "gather_evidence", name, lambda on_attempt: deps.executor.run(
        spec, _checked_tool(name, tool), arguments, on_attempt=on_attempt,
    ))


async def _authorize_escalation_ticket(
    state: AgentState, deps: GraphDeps, ticket: CreateTicketIn,
) -> ToolResult:
    """Authorize only the registered low-risk ticket operation."""
    spec = TOOL_SPECS[_TICKET_TOOL]
    if spec.name != _TICKET_TOOL or spec.kind is not ToolKind.WRITE or spec.requires_approval:
        raise PermissionError("Automatic escalation ticket authorization is unavailable")
    spec = spec.model_copy(update={"max_retries": 1})

    def invoke(**kwargs: Any) -> Any:
        return deps.toolbox[_TICKET_TOOL](**kwargs)

    tool = _checked_tool(_TICKET_TOOL, invoke)
    return await _record_tool(state, "escalate", _TICKET_TOOL, lambda on_attempt: deps.executor.run(
        spec, tool, ticket.model_dump(mode="json"), approved=True, on_attempt=on_attempt,
    ))


async def gather_evidence(state: AgentState, deps: GraphDeps) -> AgentState:
    """Search policy and collect available order and customer evidence."""
    state = state.copy()
    intent = state["parsed_intent"]
    query = f"{intent.request_type.value} {intent.reason_code.value}: {state['request'].text}"
    policy = await _run_read(state, deps, "search_policy", {"query": query})
    if policy.ok:
        state["policy_hits"] = SearchPolicyOut.model_validate(policy.data).hits
    else:
        _add_reasons(state, EscalationReason.TOOL_FAILURE)
    _audit(state, AuditEventType.POLICY_RETRIEVED, node="gather_evidence", call_id=policy.call_id,
           ok=policy.ok, hit_count=len(state.get("policy_hits", [])))

    customer_id = intent.customer_id
    if intent.order_id:
        arguments = {"order_id": intent.order_id}
        order = await _run_read(state, deps, "get_order", arguments)
        if order.ok:
            customer_id = Order.model_validate(order.data).customer_id
        elif order.error and order.error.code == ToolErrorCode.NOT_FOUND:
            state["missing_info"] = [_VALID_ORDER_ID]
        else:
            _add_reasons(state, EscalationReason.TOOL_FAILURE)
        for name in ("get_shipment", "get_payments"):
            result = await _run_read(state, deps, name, arguments)
            if result.error and (
                _VALID_ORDER_ID not in state["missing_info"]
                or result.error.code != ToolErrorCode.NOT_FOUND
            ):
                _add_reasons(state, EscalationReason.TOOL_FAILURE)
    if customer_id:
        history = await _run_read(state, deps, "get_refund_history", {"customer_id": customer_id})
        if history.ok:
            state["refund_history"] = GetRefundHistoryOut.model_validate(history.data)
        else:
            _add_reasons(state, EscalationReason.TOOL_FAILURE)
    return state


def hard_rule_check(state: AgentState, deps: GraphDeps) -> AgentState:
    """Delegate risk decisions to the domain function."""
    state = state.copy()
    intent = state["parsed_intent"]
    amounts = [intent.amount_claimed or 0.0]
    if intent.request_type in {RequestType.REFUND, RequestType.REPLACEMENT}:
        amounts.extend(
            Order.model_validate(result.data).total_amount
            for result in state.get("tool_results", {}).values()
            if result.tool == "get_order" and result.ok
        )
    reasons = deps.hard_escalation_reasons(intent, state.get("refund_history"), deps.now(), max(amounts))
    _add_reasons(state, *reasons)
    if reasons:
        _audit(state, AuditEventType.ESCALATED, node="hard_rule_check", reasons=reasons)
    elif (not state.get("escalation_reasons") and not state.get("missing_info")
          and not applicable_policy_hits(state)):
        _add_reasons(state, EscalationReason.POLICY_SILENT)
        _audit(state, AuditEventType.ESCALATED, node="hard_rule_check",
               reason=EscalationReason.POLICY_SILENT.value,
               retrieved_hits=len(state.get("policy_hits", [])), applicable_hits=0)
    else:
        # The current audit contract has no general node-completed event.
        _audit(state, AuditEventType.INTENT_PARSED, node="hard_rule_check", reasons=[])
    return state


async def escalate(state: AgentState, deps: GraphDeps) -> AgentState:
    """Open the policy-authorized handoff ticket and record its outcome."""
    state = state.copy()
    request = state["request"]
    intent = state.get("parsed_intent")
    reasons = state["escalation_reasons"]
    failures = ", ".join(
        f"{result.tool} {result.error.code.value}"
        for result in state.get("tool_results", {}).values() if result.error
    )
    identifiers = " ".join(filter(None, (
        intent.order_id if intent else None, intent.customer_id if intent else None, request.customer_id,
    )))
    ticket = CreateTicketIn(
        request_id=request.request_id,
        summary=(f"Review request {request.request_id}. IDs: {identifiers}. Failures: {failures}. "
                 f"Customer text: {request.text}")[:1000],
        reasons=reasons,
        priority=intent.urgency if intent else Urgency.NORMAL,
        idempotency_key=f"escalation:{request.request_id}",
    )
    result = await _authorize_escalation_ticket(state, deps, ticket)
    if not result.ok:
        _add_reasons(state, EscalationReason.TOOL_FAILURE)
    _audit(state, AuditEventType.ESCALATED, node="escalate", reasons=state["escalation_reasons"],
           ticket_call_id=result.call_id, ticket_created=result.ok)
    reasoning = "Escalation ticket created." if result.ok else "Human review needed. Ticket creation failed."
    draft = state.get("resolution")
    report = state.get("verifier")
    if draft and report and report.passed and draft.decision == Decision.ESCALATE:
        reasoning = f"{draft.reasoning} {reasoning}"
    elif EscalationReason.POLICY_SILENT in reasons:
        reasoning = f"The retrieved policy does not provide enough evidence to decide. {reasoning}"
    return complete(state, Decision.ESCALATE, reasoning)


def needs_info(state: AgentState) -> AgentState:
    """Return a structured request for the missing details."""
    missing = state["missing_info"]
    reasoning = "Order not found. Please verify the order ID." if _VALID_ORDER_ID in missing else (
        f"Please provide the missing information: {', '.join(missing)}."
    )
    return complete(state, Decision.NEEDS_INFO, reasoning)


def complete(state: AgentState, decision: Decision, reasoning: str) -> AgentState:
    """Build the terminal resolution and record the response."""
    state = state.copy()
    intent = state.get("parsed_intent")
    state["status"] = ResolveStatus.ESCALATED if decision == Decision.ESCALATE else ResolveStatus.COMPLETED
    state["approver"] = None
    draft = state.get("resolution")
    report = state.get("verifier")
    citations = (
        draft.policy_citations
        if draft and report and report.passed and draft.decision == decision
        else [hit.citation() for hit in applicable_policy_hits(state)]
    )
    state["resolution"] = Resolution(
        request_id=state["request"].request_id,
        intent=intent.request_type if intent else RequestType.ESCALATION,
        decision=decision,
        reasoning=reasoning,
        policy_citations=citations,
        tool_evidence=[
            ToolEvidence(tool=result.tool, call_id=result.call_id)
            for result in state.get("tool_results", {}).values()
        ],
        confidence=intent.confidence if intent else 0,
        requires_approval=False,
        escalation_reasons=state.get("escalation_reasons", []),
        missing_info=state.get("missing_info", []) if decision == Decision.NEEDS_INFO else [],
    )
    _audit(state, AuditEventType.RESPONSE_RETURNED, node="needs_info" if decision == Decision.NEEDS_INFO
           else "escalate", decision=decision.value)
    return state


def draft_resolution(state: AgentState, deps: GraphDeps) -> AgentState:
    """Draft a resolution or escalate after exhausted schema or provider attempts."""
    state = state.copy()
    state["approver"] = None
    try:
        resolution = generate_draft(state, deps.llm, deps.now())
    except (LLMInvalidOutput, LLMUnavailable) as error:
        if isinstance(error, LLMInvalidOutput):
            state["draft_produced"] = True
        reason = (EscalationReason.UNGROUNDED_OUTPUT if isinstance(error, LLMInvalidOutput)
                  else EscalationReason.TOOL_FAILURE)
        _add_reasons(state, reason)
        _audit(state, AuditEventType.TOOL_FAILED, node="draft_resolution", error=type(error).__name__)
        return state

    state["resolution"] = resolution
    state["draft_produced"] = True
    roles = [
        required_approver(action.tool, resolution.amount)
        for action in resolution.proposed_actions
    ]
    if ApproverRole.MANAGER in roles:
        state["approver"] = ApproverRole.MANAGER.value
    elif ApproverRole.SUPPORT_AGENT in roles:
        state["approver"] = ApproverRole.SUPPORT_AGENT.value
    return state


def verify_grounding(state: AgentState, deps: GraphDeps) -> AgentState:
    """Verify the draft and allow one redraft before escalating."""
    state = state.copy()
    try:
        report, key, provider = check_grounding(state, deps.judge or deps.llm, deps.now())
    except (LLMInvalidOutput, LLMUnavailable) as error:
        report = VerifierReport(passed=False, groundedness_score=0,
                                unsupported_claims=["Groundedness judge failed."])
        key = provider = None
        _audit(state, AuditEventType.TOOL_FAILED, node="verify_grounding", error=type(error).__name__)
        if isinstance(error, LLMRateLimited):
            _add_reasons(state, EscalationReason.UNGROUNDED_OUTPUT)
    state["verification_reached"] = True
    state["verifier"] = report
    state["verifier_cache_key"] = key
    _audit(state, AuditEventType.VERIFIER_RESULT, node="verify_grounding",
           passed=report.passed, score=report.groundedness_score, provider=provider,
           unsupported_claims=report.unsupported_claims)
    if report.passed:
        resolution = state["resolution"]
        if resolution.decision == Decision.ESCALATE:
            _add_reasons(state, *resolution.escalation_reasons)
        elif resolution.decision == Decision.ELIGIBLE:
            _add_reasons(state, *deps.hard_escalation_reasons(
                state["parsed_intent"], state.get("refund_history"), deps.now(), resolution.amount,
            ))
    elif state.get("redraft"):
        _add_reasons(state, EscalationReason.UNGROUNDED_OUTPUT)
    else:
        state["redraft"] = True
    return state


def approval_gate(state: AgentState, deps: GraphDeps) -> AgentState:
    """Record the pending approval or return a no-action resolution."""
    state = state.copy()
    resolution = state["resolution"]
    state["status"] = ResolveStatus.COMPLETED
    if resolution.requires_approval:
        action = next(
            action for action in resolution.proposed_actions
            if required_approver(action.tool, resolution.amount) == state["approver"]
        )
        now = deps.now()
        approval = ApprovalRequest(
            request_id=resolution.request_id, tool=action.tool, args=action.args,
            risk_summary=resolution.reasoning, required_role=state["approver"],
            created_at=now, expires_at=now + timedelta(hours=APPROVAL_TTL_HOURS),
        )
        state["approval"] = approval
        state["status"] = ResolveStatus.PENDING_APPROVAL
        _audit(state, AuditEventType.APPROVAL_REQUESTED, node="approval_gate",
               approval_id=approval.approval_id, role=approval.required_role)
    _audit(state, AuditEventType.RESPONSE_RETURNED, node="approval_gate",
           decision=resolution.decision.value, status=state["status"].value)
    return state
