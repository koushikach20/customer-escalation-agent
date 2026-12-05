"""Offline baseline that always escalates."""

from time import perf_counter

from domain.refunds.contracts import Decision, EscalationReason, RequestType, Resolution, ResolveStatus
from domain.refunds.golden import GoldenCase
from evaluation.agent_interface import RunRecord


class NullAgent:
    """Escalate every request without gathering evidence."""

    def run(self, case: GoldenCase) -> RunRecord:
        """Return a schema-valid escalation without side effects."""
        start = perf_counter()
        resolution = Resolution(
            request_id=case.id,
            intent=RequestType.ESCALATION,
            decision=Decision.ESCALATE,
            reasoning="The baseline escalates every request.",
            confidence=0,
            requires_approval=False,
            escalation_reasons=[EscalationReason.LOW_CONFIDENCE],
        )
        return RunRecord(
            request_id=case.id,
            status=ResolveStatus.ESCALATED,
            resolution=resolution,
            latency_seconds=perf_counter() - start,
            cost_usd=0,
        )
