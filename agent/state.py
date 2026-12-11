"""State carried between refund graph nodes."""

from typing_extensions import Required, TypedDict

from core.contracts import ApprovalRequest, AuditEvent, ToolResult, VerifierReport
from domain.refunds.contracts import (
    EscalationReason, GetRefundHistoryOut, ParsedIntent, PolicyHit, Resolution, ResolveRequest, ResolveStatus,
)


class AgentState(TypedDict, total=False):
    """A request, its evidence, and the progress of its resolution."""

    request: Required[ResolveRequest]
    raw_parsed_intent: ParsedIntent
    parsed_intent: ParsedIntent
    policy_hits: list[PolicyHit]
    tool_results: dict[str, ToolResult]
    refund_history: GetRefundHistoryOut | None
    escalation_reasons: list[EscalationReason]
    missing_info: list[str]
    step_count: int
    early_needs_info: bool
    retry_counts: dict[str, dict[str, int]]
    provider_fallback_attempts: dict[str, int]
    resolution: Resolution
    audit_events: list[AuditEvent]
    status: ResolveStatus
    approver: str | None
    approval: ApprovalRequest
    verifier: VerifierReport
    verifier_cache_key: str | None
    redraft: bool
    draft_produced: bool
    verification_reached: bool
    uncertain_action: str
