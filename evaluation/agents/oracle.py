"""Offline oracle built from golden expectations."""

from time import perf_counter

from core.contracts import PolicyCitation, ToolEvidence, VerifierReport
from domain.refunds.contracts import CreateTicketIn, Decision, Resolution, ResolveStatus, TicketReceipt
from domain.refunds.golden import GoldenCase
from evaluation.agent_interface import ProviderAttempt, RunRecord, ToolCall


class OracleAgent:
    """Produce the expected output and simulated trace for each case."""

    def run(self, case: GoldenCase) -> RunRecord:
        """Return a synthetic record without invoking tools or providers."""
        start = perf_counter()
        expected = case.expected
        request_id = case.id
        citations = [
            PolicyCitation(doc_id=c.doc_id, section=c.section, chunk_id=f"oracle:{c.doc_id}:{c.section}")
            for c in expected.citations
        ]
        calls = [ToolCall(tool=tool, ok=True) for tool in expected.tools]
        provider = None
        provider_attempts = []
        if case.fault:
            if case.fault.target == "llm_primary":
                provider = "groq"
                provider_attempts = [
                    ProviderAttempt(role="primary", provider="gemini", ok=False, error_mode=case.fault.mode)
                    for _ in range(3)
                ]
                provider_attempts.append(ProviderAttempt(role="fallback", provider=provider, ok=True))
            else:
                failures = [
                    ToolCall(
                        tool=case.fault.target, ok=False, error_mode=case.fault.mode,
                        retry_delay_seconds=delay,
                    )
                    for delay in (0, 0.25, 0.5)
                ]
                ticket_index = expected.tools.index("create_escalation_ticket")
                identifiers = " ".join(value for value in (case.customer_id, case.order_id) if value)
                ticket = CreateTicketIn(
                    request_id=request_id,
                    summary=(
                        f"{case.request_text} Customer and order: {identifiers}. "
                        f"{case.fault.target} failed with {case.fault.mode} after two retries."
                    ),
                    reasons=expected.escalation_reasons,
                    idempotency_key=f"oracle-ticket-{request_id}",
                )
                receipt = TicketReceipt(ticket_id=f"oracle-ticket-{request_id}", status="open")
                calls[ticket_index] = ToolCall(
                    tool="create_escalation_ticket", ok=True,
                    args=ticket.model_dump(mode="json"), data=receipt.model_dump(mode="json"),
                )
                calls[ticket_index:ticket_index] = failures

        status = ResolveStatus.COMPLETED
        if expected.requires_approval:
            status = ResolveStatus.PENDING_APPROVAL
        elif expected.decision == Decision.ESCALATE:
            status = ResolveStatus.ESCALATED
        resolution = Resolution(
            request_id=request_id,
            intent=expected.intent,
            decision=expected.decision,
            amount=expected.amount,
            reasoning="Synthetic resolution from the golden expectations.",
            policy_citations=citations,
            tool_evidence=[
                ToolEvidence(tool=call.tool, call_id=f"{request_id}:{index}")
                for index, call in enumerate(calls) if call.ok
            ],
            confidence=1,
            requires_approval=expected.requires_approval,
            escalation_reasons=expected.escalation_reasons,
            missing_info=expected.missing_info,
        )
        return RunRecord(
            request_id=request_id,
            resolution=resolution,
            status=status,
            approver=expected.approver,
            tools_called=calls,
            draft_produced=True,
            verification_reached=True,
            verifier=VerifierReport(passed=True, groundedness_score=1),
            verifier_source="oracle_fixture",
            provider=provider,
            provider_attempts=provider_attempts,
            retrieval_hits=citations,
            latency_seconds=perf_counter() - start,
            cost_usd=0,
        )
