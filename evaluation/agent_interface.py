"""Contracts shared by evaluation agents and the scorer."""

from typing import Any, Literal, Protocol

from pydantic import Field

from core.contracts import AuditEvent, Contract, PolicyCitation, ToolResult, VerifierReport
from domain.refunds.contracts import ParsedIntent, Resolution, ResolveStatus
from domain.refunds.golden import GoldenCase


class ToolCall(Contract):
    """One attempted tool call, including failed calls."""

    tool: str
    ok: bool
    error_mode: Literal["timeout", "unavailable", "down"] | None = None
    retry_delay_seconds: float = Field(default=0, ge=0, allow_inf_nan=False)
    call_id: str | None = None
    attempt: int | None = None
    error_code: str | None = None
    latency_seconds: float | None = None
    args: dict[str, Any] | None = None
    data: dict[str, Any] | None = None


class ProviderAttempt(Contract):
    """One ordered provider attempt, including injected failures."""

    role: Literal["primary", "fallback"]
    provider: str
    ok: bool
    error_mode: Literal["timeout", "unavailable", "down"] | None = None


class LogicalToolCall(ToolResult):
    """A final tool result and the number of settled attempts for its call ID."""

    attempt_count: int


class ProviderUsage(Contract):
    """Available usage from one adapter request or cache hit."""

    provider: str
    model: str
    stage: str
    purpose: str
    role: Literal["primary", "fallback"]
    dispatched: bool
    outcome: str
    input_tokens: int | None = None
    output_tokens: int | None = None
    total_tokens: int | None = None
    attempt_id: str | None = None
    http_status: int | None = None
    latency_ms: float | None = None
    routing: str | None = None
    blocked: bool = False
    rate_limits: dict[str, str] = Field(default_factory=dict)
    rate_limit_cause: str | None = None
    cooldown_seconds: float | None = None
    response_format: str | None = None
    provider_error_code: str | None = None
    provider_error_type: str | None = None
    provider_error_category: str | None = None
    failed_generation_present: bool | None = None
    provider_request_id: str | None = None


class RankedPolicyHit(PolicyCitation):
    """Retrieved clause identity with its rank and raw fusion score."""

    rank: int
    score: float


class RunRecord(Contract):
    """One agent run with retrieval hits in rank order and latency excluding human wait."""

    request_id: str
    # Keep raw payloads so schema failures can be reported by the scorer.
    resolution: Resolution | dict[str, Any] | None = None
    status: ResolveStatus
    tools_called: list[ToolCall] = Field(default_factory=list)
    logical_tool_calls: list[LogicalToolCall] = Field(default_factory=list)
    ranked_policy_hits: list[RankedPolicyHit] = Field(default_factory=list)
    parsed_intent: ParsedIntent | None = None
    raw_parsed_intent: ParsedIntent | None = None
    effective_missing_info: list[str] = Field(default_factory=list)
    draft_produced: bool = False
    verification_reached: bool = False
    provider_usage: list[ProviderUsage] = Field(default_factory=list)
    graph_latency_seconds: float | None = None
    case_execution_seconds: float | None = None
    post_response_cleanup_seconds: float | None = None
    audit_events: list[AuditEvent] = Field(default_factory=list)
    verifier: VerifierReport | None = None
    verifier_source: Literal["live_llm_judge", "cached_llm_judge", "oracle_fixture"] | None = None
    verifier_cache_key: str | None = Field(default=None, min_length=1)
    retrieval_queries: list[dict[str, Any]] = Field(default_factory=list)
    verification_cycles: list[dict[str, Any]] = Field(default_factory=list)
    provider: str | None = None
    provider_attempts: list[ProviderAttempt] = Field(default_factory=list)
    approver: str | None = None
    retrieval_hits: list[PolicyCitation] = Field(default_factory=list)
    latency_seconds: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    llm_calls: int = Field(default=0, ge=0)
    input_tokens: int = Field(default=0, ge=0)
    output_tokens: int = Field(default=0, ge=0)
    cost_usd: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    error: str | None = None


class Agent(Protocol):
    """Execute evaluation cases using the guarded evaluation adapters for provider requests."""

    def run(self, case: GoldenCase) -> RunRecord:
        """Return an outcome and its recorded evidence."""
        ...
