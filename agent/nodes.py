"""Parse requests, collect evidence, and resolve early exits."""

from asyncio import to_thread
from collections import Counter
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field
from datetime import date, datetime
from inspect import isawaitable, iscoroutinefunction
from typing import Any

from core.contracts import (
    ApprovalStatus, AuditEvent, AuditEventType, ToolErrorCode, ToolEvidence, ToolKind, ToolResult, VerifierReport, new_id, utcnow,
)
from core.audit import AuditStore, AuditUnavailable
from core.llm.base import JSONProvider, LLMAttempt, LLMClient, observe_llm_attempts
from core.llm.errors import LLMInvalidOutput, LLMRateLimited, LLMUnavailable
from core.llm.router import FallbackLLM
from core.tools.authorization import WriteAuthorization, write_key
from core.tools.executor import ToolCallable, ToolExecutor, ToolFailure
from domain.refunds.contracts import (
    TOOL_IO, TOOL_SPECS, CreateTicketIn, Decision, EscalationReason, GetRefundHistoryOut,
    GetPaymentsOut, Order, ParsedIntent, ReasonCode, RequestType, Resolution, ResolveStatus,
    SearchPolicyOut, Shipment, Urgency,
)

from domain.refunds.risk_policy import ApproverRole, required_approver
from domain.refunds.coverage import unsupported_information
from domain.refunds.information import (
    canonical_fields, denial_fields, effective_missing_fields, missing_order_details,
    resolve_refund_fields, subscription_fields,
)
from domain.refunds.search_context import SearchEvidence, evidence_query, focused_policy_query, transition_clause

from agent.prompts import load_parse_prompt
from agent.resolution import applicable_policy_hits, bind_action, check_grounding, generate_draft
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
    audit: AuditStore | None = None
    approval_record: Callable[[str], dict[str, str] | None] | None = None
    scoped_retriever: Callable[[str, int, date | None], Awaitable[SearchPolicyOut]] | None = None
    focused_retriever: Callable[[str, int, date | None, str], Awaitable[SearchPolicyOut]] | None = None
    record_retrieval: Callable[[dict[str, Any]], None] | None = None
    record_verification: Callable[[dict[str, Any]], None] | None = None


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

    state["raw_parsed_intent"] = result.parsed
    data = result.parsed.model_dump()
    if request.customer_id and request.customer_id.strip().lstrip("#").strip():
        data["customer_id"] = request.customer_id
        data["missing_fields"] = [name for name in data["missing_fields"] if name != "customer_id"]
    intent = ParsedIntent.model_validate(data)
    state["parsed_intent"] = intent
    state["early_needs_info"] = False
    state["missing_info"] = effective_missing_fields(intent)
    if (intent.request_type == RequestType.REFUND and intent.reason_code is ReasonCode.SUBSCRIPTION_CANCEL
            and not intent.order_id):
        state["missing_info"] = subscription_fields(state["missing_info"], request.text, deps.now().date())
    if intent.request_type in {RequestType.REFUND, RequestType.REPLACEMENT}:
        if intent.reason_code is ReasonCode.UNKNOWN and "reason" not in state["missing_info"]:
            state["missing_info"].append("reason")
    if missing_order_details(intent, state["missing_info"]):
        reasons = deps.hard_escalation_reasons(intent, None, deps.now(), intent.amount_claimed)
        _add_reasons(state, *reasons)
        state["early_needs_info"] = not reasons
        if not reasons:
            # Ask for lookup details first. The amount can be assessed after evidence reads.
            state["missing_info"] = [field for field in state["missing_info"] if field != "amount_claimed"]
    _audit(state, AuditEventType.INTENT_PARSED, node="parse_intent", provider=result.provider,
           confidence=intent.confidence)
    return state


def _checked_tool(name: str, tool: ToolCallable) -> ToolCallable:
    input_model, output_model = TOOL_IO[name]

    async def checked(**kwargs: Any) -> dict[str, Any]:
        authorization = {"approved": kwargs.pop("approved")} if TOOL_SPECS[name].kind is ToolKind.WRITE else {}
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
    execute: Callable[[Callable[[int], None], Callable[[int, ToolErrorCode], None]], Awaitable[ToolResult]], *,
    audit: AuditStore | None = None, write_id: str | None = None,
    observed_failures: list[ToolErrorCode] | None = None,
) -> ToolResult:
    attempts = 0
    attempt_id = None

    def record_attempt(attempt: int) -> None:
        nonlocal attempts, attempt_id
        attempts = attempt
        if write_id is not None and audit is not None:
            attempt_id = new_id("attempt")
            _audit(state, AuditEventType.TOOL_CALLED, actor=f"tool:{name}", node=node,
                   attempt=attempt, attempt_id=attempt_id, outcome="prepared", idempotency_key=write_id)
            audit.append(state["audit_events"])

    def record_failure(attempt: int, code: ToolErrorCode) -> None:
        if observed_failures is not None:
            observed_failures.append(code)
        if write_id is not None and audit is not None:
            _audit(state, AuditEventType.TOOL_FAILED, actor=f"tool:{name}", node=node,
                   attempt=attempt, attempt_id=attempt_id, code=code.value, idempotency_key=write_id)
            audit.append(state["audit_events"])

    result = await execute(record_attempt, record_failure)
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
    *, placed_on: date | None = None, focus: str | None = None,
) -> ToolResult:
    spec = TOOL_SPECS[name]
    if spec.kind is not ToolKind.READ:
        raise PermissionError("Evidence gathering only accepts read tools")

    search_attempts = 0

    async def search_policy(query: str, top_k: int) -> dict[str, Any]:
        if deps.record_retrieval is not None:
            deps.record_retrieval({
                "query": query, "focused_query": focus if deps.focused_retriever is not None else None,
                "verified_order_date": placed_on.isoformat() if placed_on else None, "top_k": top_k,
            })
        nonlocal search_attempts
        search_attempts += 1
        retry_empty = search_attempts <= spec.max_retries
        if focus and deps.focused_retriever is not None:
            received = await deps.focused_retriever(query, top_k, placed_on, focus)
        elif deps.scoped_retriever is not None:
            received = await deps.scoped_retriever(query, top_k, placed_on)
        elif iscoroutinefunction(deps.retriever):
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
    return await _record_tool(state, "gather_evidence", name, lambda on_attempt, on_failure: deps.executor.run(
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
    args = ticket.model_dump(mode="json")
    authorization = WriteAuthorization.bind(_TICKET_TOOL, args, human=False)
    return await _record_tool(state, "escalate", _TICKET_TOOL, lambda on_attempt, on_failure: deps.executor.run(
        spec, tool, args, approved=True, authorization=authorization,
        on_attempt=on_attempt, on_failure=on_failure,
    ), audit=deps.audit, write_id=ticket.idempotency_key)


async def gather_evidence(state: AgentState, deps: GraphDeps) -> AgentState:
    """Search policy and collect available order and customer evidence."""
    state = state.copy()
    intent = state["parsed_intent"]
    verified_order = None
    shipment = None
    payments = None
    customer_id = intent.customer_id
    if intent.order_id:
        arguments = {"order_id": intent.order_id}
        order = await _run_read(state, deps, "get_order", arguments)
        if order.ok:
            verified_order = Order.model_validate(order.data)
            customer_id = verified_order.customer_id
        elif order.error and order.error.code == ToolErrorCode.NOT_FOUND:
            state["missing_info"] = [_VALID_ORDER_ID]
        else:
            _add_reasons(state, EscalationReason.TOOL_FAILURE)
        for name in ("get_shipment", "get_payments"):
            result = await _run_read(state, deps, name, arguments)
            if result.ok:
                if name == "get_shipment":
                    shipment = Shipment.model_validate(result.data)
                else:
                    payments = GetPaymentsOut.model_validate(result.data)
            elif result.error and (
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
    if shipment and shipment.order_id != intent.order_id:
        shipment = None
    if verified_order and verified_order.order_id != intent.order_id:
        verified_order = None
    if verified_order is not None:
        state["missing_info"] = resolve_refund_fields(
            intent, state["missing_info"], verified_order, payments, state.get("refund_history"),
            request_text=state["request"].text,
        )
    now = deps.now()
    amount = verified_order.total_amount if verified_order and intent.request_type in {
        RequestType.REFUND, RequestType.REPLACEMENT,
    } else None
    reasons = deps.hard_escalation_reasons(intent, state.get("refund_history"), now, amount)
    evidence = SearchEvidence(verified_order, shipment, payments, tuple(reasons))
    query = evidence_query(state["request"].text, intent, evidence, now)
    focus = focused_policy_query(intent, evidence) if deps.focused_retriever is not None else None
    policy = await _run_read(
        state, deps, "search_policy", {"query": query}, placed_on=evidence.placed_on, focus=focus,
    )
    if policy.ok:
        state["policy_hits"] = SearchPolicyOut.model_validate(policy.data).hits
        if verified_order is not None:
            state["missing_info"] = denial_fields(
                intent, state["missing_info"], verified_order, payments, state.get("refund_history"),
                applicable_policy_hits(state), state["request"].text,
            )
    else:
        _add_reasons(state, EscalationReason.TOOL_FAILURE)
    _audit(state, AuditEventType.POLICY_RETRIEVED, node="gather_evidence", call_id=policy.call_id,
           ok=policy.ok, hit_count=len(state.get("policy_hits", [])), planned_queries=2 if focus else 1)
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
    applicable_hits = applicable_policy_hits(state)
    if reasons:
        _audit(state, AuditEventType.ESCALATED, node="hard_rule_check", reasons=reasons)
    elif not state.get("escalation_reasons") and unsupported_information(
        intent, state["request"].text, applicable_hits,
    ):
        state["missing_info"] = []
        _add_reasons(state, EscalationReason.POLICY_SILENT)
        _audit(state, AuditEventType.ESCALATED, node="hard_rule_check",
               reason=EscalationReason.POLICY_SILENT.value, retrieved_hits=len(applicable_hits))
    elif (not state.get("escalation_reasons") and not state.get("missing_info")
          and not any(not transition_clause(hit.doc_id, hit.section) for hit in applicable_hits)):
        _add_reasons(state, EscalationReason.POLICY_SILENT)
        _audit(state, AuditEventType.ESCALATED, node="hard_rule_check",
               reason=EscalationReason.POLICY_SILENT.value,
               retrieved_hits=len(state.get("policy_hits", [])), applicable_hits=len(applicable_hits))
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
    uncertain = state.get("uncertain_action")
    reconciliation = (
        f"Reconcile {uncertain}: the write may already have succeeded. " if uncertain else ""
    )
    ticket = CreateTicketIn(
        request_id=request.request_id,
        summary=(reconciliation + f"Review request {request.request_id}. IDs: {identifiers}. Failures: {failures}. "
                 f"Customer text: {request.text}")[:1000],
        reasons=reasons,
        priority=intent.urgency if intent else Urgency.NORMAL,
        idempotency_key="temporary",
    )
    ticket = ticket.model_copy(update={"idempotency_key": write_key(
        request.request_id, _TICKET_TOOL, ticket.model_dump(mode="json", exclude={"idempotency_key"}),
    )})
    result = await _authorize_escalation_ticket(state, deps, ticket)
    if not result.ok:
        _add_reasons(state, EscalationReason.TOOL_FAILURE)
    if result.ok:
        state["audit_events"] = [*state.get("audit_events", []), AuditEvent(
            event_id=f"executed:{ticket.idempotency_key}", request_id=request.request_id,
            type=AuditEventType.ACTION_EXECUTED, actor=f"tool:{_TICKET_TOOL}",
            payload={"receipt": result.data, "idempotency_key": ticket.idempotency_key}, ts=deps.now(),
        )]
    _audit(state, AuditEventType.ESCALATED, node="escalate", reasons=state["escalation_reasons"],
           ticket_call_id=result.call_id, ticket_created=result.ok)
    reasoning = "Escalation ticket created." if result.ok else "Human review needed. Ticket creation failed."
    if reconciliation:
        reasoning = reconciliation + reasoning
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
        missing_info=canonical_fields(state.get("missing_info", [])) if decision == Decision.NEEDS_INFO else [],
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
    diagnostic = None
    if deps.record_verification is not None:
        draft = state["resolution"]
        diagnostic = {
            "redraft": state.get("redraft", False), "approver": state.get("approver"),
            "draft": draft.model_dump(
                mode="json", include={"decision", "amount", "currency", "requires_approval", "policy_citations"},
            ) | {"proposed_tools": [action.tool for action in draft.proposed_actions]},
        }
        deps.record_verification(diagnostic)
    try:
        report, key, provider = check_grounding(state, deps.judge or deps.llm, deps.now(), diagnostic=diagnostic)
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
    if diagnostic is not None:
        diagnostic["verifier"] = report.model_dump(mode="json")
        diagnostic["provider"] = provider
    _audit(state, AuditEventType.VERIFIER_RESULT, node="verify_grounding",
           passed=report.passed, score=report.groundedness_score, provider=provider,
           unsupported_claim_count=len(report.unsupported_claims))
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

async def execute_actions(state: AgentState, deps: GraphDeps) -> AgentState:
    """Execute the exact verified plan recorded by an authorized human decision."""
    approval = state["approval"]
    resolution = state["resolution"]
    payload = deps.approval_record(approval.request_id) if deps.approval_record else None
    if (
        resolution.decision != Decision.ELIGIBLE
        or approval.status not in {ApprovalStatus.APPROVED, ApprovalStatus.EDITED}
        or not state["verifier"].passed or payload is None
        or payload.get("resolution") != resolution.model_dump_json()
        or approval.request_id != state["request"].request_id
    ):
        raise PermissionError("Execution requires the recorded verified approval")

    if deps.audit is None:
        raise AuditUnavailable("A durable audit store is required for customer writes")
    persisted = deps.audit.read(resolution.request_id)
    settled = {event.event_id: event for event in persisted}
    prepared = {
        event.payload.get("idempotency_key") for event in persisted
        if event.type == AuditEventType.TOOL_CALLED and event.payload.get("outcome") == "prepared"
    }
    # Customer communication depends on the refund succeeding.
    actions = sorted(resolution.proposed_actions, key=lambda action: action.tool != "issue_refund")
    for action in actions:
        name = action.tool
        spec = TOOL_SPECS[name]
        if not spec.requires_approval:
            raise PermissionError("The approved path only handles approval-gated actions")
        args = bind_action(resolution.request_id, action).args
        if args != action.args:
            raise PermissionError("Approved arguments do not match the dispatch")
        key = args["idempotency_key"]
        success_id, failure_id = f"executed:{key}", f"write-outcome:{key}"
        if success_id in settled:
            continue
        if failure_id in settled:
            return _stop_action(state, name, settled[failure_id].payload["outcome"])

        tool = _checked_tool(name, deps.toolbox.get(name, lambda **_: None))
        authorization = WriteAuthorization.bind(name, args, human=True)
        failures: list[ToolErrorCode] = []
        result = await _record_tool(state, "execute_actions", name, lambda on_attempt, on_failure: deps.executor.run(
            spec, tool, args, approved=True, authorization=authorization,
            on_attempt=on_attempt, on_failure=on_failure,
        ), audit=deps.audit, write_id=key, observed_failures=failures)
        if result.ok and result.data["status"] != "failed":
            event = AuditEvent(
                event_id=success_id, request_id=resolution.request_id,
                type=AuditEventType.ACTION_EXECUTED, actor=f"tool:{name}",
                payload={"receipt": result.data, "idempotency_key": key, "outcome": "confirmed"},
                ts=deps.now(),
            )
            _persist_action_event(state, deps, event)
            continue

        ambiguous = {ToolErrorCode.TIMEOUT, ToolErrorCode.UNAVAILABLE, ToolErrorCode.INTERNAL,
                     ToolErrorCode.CONFLICT}
        if result.error:
            failures.append(result.error.code)
        outcome = "unknown" if key in prepared or ambiguous.intersection(failures) else "rejected"
        event = AuditEvent(
            event_id=failure_id, request_id=resolution.request_id,
            type=AuditEventType.TOOL_FAILED, actor=f"tool:{name}",
            payload={"outcome": outcome, "idempotency_key": key,
                     "code": result.error.code.value if result.error else "backend_failed"},
            ts=deps.now(),
        )
        _persist_action_event(state, deps, event)
        return _stop_action(state, name, outcome)

    state["status"] = ResolveStatus.COMPLETED
    _audit(state, AuditEventType.RESPONSE_RETURNED, node="execute_actions", status=state["status"].value)
    return state


def _persist_action_event(state: AgentState, deps: GraphDeps, event: AuditEvent) -> None:
    state["audit_events"] = [*state.get("audit_events", []), event]
    if deps.audit:
        deps.audit.append(state["audit_events"])


def _stop_action(state: AgentState, name: str, outcome: str) -> AgentState:
    if outcome == "unknown":
        state["uncertain_action"] = name
    _add_reasons(state, EscalationReason.TOOL_FAILURE)
    return state
