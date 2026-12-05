"""Contracts shared by evaluation agents and the scorer."""

from typing import Any, Literal, Protocol

from pydantic import Field

from core.contracts import Contract, PolicyCitation, VerifierReport
from domain.refunds.contracts import Resolution, ResolveStatus
from domain.refunds.golden import GoldenCase


class ToolCall(Contract):
    """One attempted tool call, including failed calls."""

    tool: str
    ok: bool
    error_mode: Literal["timeout", "unavailable", "down"] | None = None
    retry_delay_seconds: float = Field(default=0, ge=0, allow_inf_nan=False)
    args: dict[str, Any] | None = None
    data: dict[str, Any] | None = None


class ProviderAttempt(Contract):
    """One ordered provider attempt, including injected failures."""

    role: Literal["primary", "fallback"]
    provider: str
    ok: bool
    error_mode: Literal["timeout", "unavailable", "down"] | None = None


class RunRecord(Contract):
    """One agent run with retrieval hits in rank order and latency excluding human wait."""

    request_id: str
    # Keep raw payloads so schema failures can be reported by the scorer.
    resolution: Resolution | dict[str, Any] | None = None
    status: ResolveStatus
    tools_called: list[ToolCall] = Field(default_factory=list)
    verifier: VerifierReport | None = None
    verifier_source: Literal["cached_llm_judge", "oracle_fixture"] | None = None
    verifier_cache_key: str | None = Field(default=None, min_length=1)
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
