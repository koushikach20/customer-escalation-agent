"""Generic contracts shared by every domain.

Nothing refund-specific lives here: the core (graph, retriever, verifier,
approval gate, eval harness) only ever talks in these types.
"""
from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum
from typing import Any, Literal, Optional
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, model_validator


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def new_id(prefix: str) -> str:
    return f"{prefix}_{uuid4().hex[:12]}"


class Contract(BaseModel):
    """Base for every contract. Unknown fields are rejected, never ignored."""

    model_config = ConfigDict(extra="forbid")


# --------------------------------------------------------------------------
# Tools
# --------------------------------------------------------------------------
class ToolKind(str, Enum):
    READ = "read"    # only looks things up
    WRITE = "write"  # changes something in an external system


class ToolSpec(Contract):
    """Static description of a tool: what it is and how it must be treated."""

    name: str = Field(pattern=r"^[a-z][a-z0-9_]*$")
    description: str
    kind: ToolKind
    requires_approval: bool = False
    # idempotent=True means a retry with the same idempotency key is safe.
    idempotent: bool = True
    timeout_s: float = Field(default=10.0, gt=0)
    max_retries: int = Field(default=2, ge=0, le=5)

    @model_validator(mode="after")
    def _kind_rules(self) -> "ToolSpec":
        if self.kind is ToolKind.WRITE and not self.idempotent:
            raise ValueError("write tools must be idempotent (use an idempotency key)")
        if self.kind is ToolKind.READ and self.requires_approval:
            raise ValueError("read tools never need approval")
        return self


class ToolErrorCode(str, Enum):
    TIMEOUT = "timeout"
    UNAVAILABLE = "unavailable"
    NOT_FOUND = "not_found"
    INVALID_INPUT = "invalid_input"
    CONFLICT = "conflict"
    INTERNAL = "internal"


_RETRYABLE = {ToolErrorCode.TIMEOUT, ToolErrorCode.UNAVAILABLE, ToolErrorCode.INTERNAL}


class ToolError(Contract):
    code: ToolErrorCode
    message: str

    @property
    def retryable(self) -> bool:
        return self.code in _RETRYABLE


class ToolResult(Contract):
    """What every tool call returns, success or failure. Tools never raise
    into the graph; they return this."""

    call_id: str = Field(default_factory=lambda: new_id("call"))
    tool: str
    ok: bool
    data: Optional[dict[str, Any]] = None
    error: Optional[ToolError] = None
    latency_ms: Optional[float] = Field(default=None, ge=0)

    @model_validator(mode="after")
    def _ok_xor_error(self) -> "ToolResult":
        if self.ok and (self.error is not None or self.data is None):
            raise ValueError("ok result needs data and no error")
        if not self.ok and self.error is None:
            raise ValueError("failed result needs an error")
        return self


# --------------------------------------------------------------------------
# Evidence and verification
# --------------------------------------------------------------------------
class PolicyCitation(Contract):
    doc_id: str
    section: str
    chunk_id: str
    version: Optional[str] = None


class ToolEvidence(Contract):
    tool: str
    call_id: str


class VerifierReport(Contract):
    """Result of the groundedness check on a drafted resolution."""

    passed: bool
    groundedness_score: float = Field(ge=0, le=1)
    unsupported_claims: list[str] = Field(default_factory=list)
    checked_at: datetime = Field(default_factory=utcnow)

    @model_validator(mode="after")
    def _passed_means_clean(self) -> "VerifierReport":
        if self.passed and self.unsupported_claims:
            raise ValueError("a passing report cannot list unsupported claims")
        return self


# --------------------------------------------------------------------------
# Human approval
# --------------------------------------------------------------------------
class ApprovalStatus(str, Enum):
    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"
    EDITED = "edited"
    EXPIRED = "expired"


class ApprovalRequest(Contract):
    approval_id: str = Field(default_factory=lambda: new_id("appr"))
    request_id: str
    tool: str
    args: dict[str, Any]
    risk_summary: str
    required_role: str
    status: ApprovalStatus = ApprovalStatus.PENDING
    created_at: datetime = Field(default_factory=utcnow)
    expires_at: Optional[datetime] = None


class ApprovalDecision(Contract):
    approval_id: str
    decision: Literal["approve", "reject", "edit"]
    approver: str
    comment: Optional[str] = None
    edited_args: Optional[dict[str, Any]] = None

    @model_validator(mode="after")
    def _edit_needs_args(self) -> "ApprovalDecision":
        if self.decision == "edit" and not self.edited_args:
            raise ValueError("an 'edit' decision must carry edited_args")
        if self.decision != "edit" and self.edited_args is not None:
            raise ValueError("edited_args is only allowed with an 'edit' decision")
        return self


# --------------------------------------------------------------------------
# Audit log
# --------------------------------------------------------------------------
class AuditEventType(str, Enum):
    REQUEST_RECEIVED = "request_received"
    INTENT_PARSED = "intent_parsed"
    POLICY_RETRIEVED = "policy_retrieved"
    TOOL_CALLED = "tool_called"
    TOOL_FAILED = "tool_failed"
    VERIFIER_RESULT = "verifier_result"
    APPROVAL_REQUESTED = "approval_requested"
    APPROVAL_DECIDED = "approval_decided"
    ACTION_EXECUTED = "action_executed"
    ESCALATED = "escalated"
    RESPONSE_RETURNED = "response_returned"


class AuditEvent(Contract):
    event_id: str = Field(default_factory=lambda: new_id("evt"))
    request_id: str
    ts: datetime = Field(default_factory=utcnow)
    type: AuditEventType
    actor: str  # "agent", "tool:<name>", "verifier", or an approver's id
    payload: dict[str, Any] = Field(default_factory=dict)
