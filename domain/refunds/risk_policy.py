"""Risk rules, enforced in code (never only in the prompt).

All thresholds are PLACEHOLDERS: confirm them in the spec before relying on
them. Functions are pure so they are trivial to unit test.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from enum import Enum
from typing import Optional

from core.contracts import ToolKind
from domain.refunds.contracts import (
    TOOL_SPECS,
    EscalationReason,
    GetRefundHistoryOut,
    ParsedIntent,
)

# ---- placeholder thresholds (INR) ----
AGENT_APPROVAL_LIMIT = 2_000.0     # up to this: a support agent can approve
MANAGER_APPROVAL_LIMIT = 10_000.0  # above this: never auto-proposed, escalate
REPEAT_REFUND_WINDOW_DAYS = 90
REPEAT_REFUND_MAX = 3              # this many refunds in the window or more = escalate
MIN_INTENT_CONFIDENCE = 0.6
APPROVAL_TTL_HOURS = 24


class ApproverRole(str, Enum):
    SUPPORT_AGENT = "support_agent"
    MANAGER = "manager"


def required_approver(tool: str, amount: Optional[float] = None) -> Optional[ApproverRole]:
    """Who must approve this action? None means no approval needed."""
    spec = TOOL_SPECS[tool]
    if spec.kind is ToolKind.READ or not spec.requires_approval:
        return None
    if tool == "issue_refund":
        if amount is None:
            raise ValueError("issue_refund needs an amount to pick an approver")
        return (ApproverRole.SUPPORT_AGENT if amount <= AGENT_APPROVAL_LIMIT
                else ApproverRole.MANAGER)
    return ApproverRole.SUPPORT_AGENT  # e.g. customer email


def hard_escalation_reasons(
    intent: ParsedIntent,
    history: Optional[GetRefundHistoryOut] = None,
    now: Optional[datetime] = None,
    amount: Optional[float] = None,
) -> list[EscalationReason]:
    """Reasons that force a human handover regardless of what the model says."""
    now = now or datetime.now(timezone.utc)
    reasons: list[EscalationReason] = []

    if intent.legal_threat:
        reasons.append(EscalationReason.LEGAL_THREAT)
    if intent.injection_suspected:
        reasons.append(EscalationReason.INJECTION_SUSPECTED)
    if intent.confidence < MIN_INTENT_CONFIDENCE:
        reasons.append(EscalationReason.LOW_CONFIDENCE)

    if history is not None:
        cutoff = now - timedelta(days=REPEAT_REFUND_WINDOW_DAYS)
        recent = [r for r in history.refunds if r.issued_at >= cutoff]
        if len(recent) >= REPEAT_REFUND_MAX:
            reasons.append(EscalationReason.REPEAT_REFUNDER)

    if amount is not None and amount > MANAGER_APPROVAL_LIMIT:
        reasons.append(EscalationReason.AMOUNT_ABOVE_LIMIT)

    return reasons
