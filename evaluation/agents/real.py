"""Run the production refund graph against isolated mocks and guarded providers."""

import asyncio
from collections import Counter
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import asdict
from functools import partial
from importlib import import_module
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Lock
from time import perf_counter
from typing import Any, Literal

from pydantic import BaseModel, Field, TypeAdapter

from agent.graph import GraphDeps, build_graph
from agent.state import AgentState
from core.config import Settings
from core.llm.base import LLMClient, LLMResponse, LLMResult, ModelT, observe_provider_usage
from core.llm.errors import LLMRateLimited, LLMTimeout, LLMUnavailable
from core.llm.router import FallbackLLM
from core.llm.telemetry import RequestTelemetry
from core.tools.executor import ToolAttempt, ToolExecutor
from domain.refunds.contracts import ParsedIntent, ResolveRequest, ResolveStatus
from domain.refunds.golden import GoldenCase
from domain.refunds.mock_backend import seed
from domain.refunds.risk_policy import hard_escalation_reasons
from domain.refunds.tools.local_mock import build_local_toolbox
from evaluation.agent_interface import LogicalToolCall, ProviderAttempt, ProviderUsage, RankedPolicyHit, RunRecord, ToolCall
from evaluation.budget import LLMCallBudget, LLMCallLimitReached, active_budget
from evaluation.guarded_transport import evaluation_adapters
from evaluation.policy_worker import PolicyWorker, build_policy_search


class _ProviderTrace:
    def __init__(
        self, client: LLMClient, provider: str, role: Literal["primary", "fallback"],
        attempts: list[ProviderAttempt], usage: list[ProviderUsage], *, down: bool = False,
    ) -> None:
        self.client = client
        self.provider = provider
        self.role = role
        self.attempts = attempts
        self.down = down
        self.provider_used: str | None = None
        self.usage = usage

    def generate_json(
        self, system: str, user: str, schema: type[ModelT], temperature: float = 0,
    ) -> LLMResult[ModelT]:
        """Record provider results and the routing trace for the initial parse."""
        mode: Literal["timeout", "unavailable", "down"] | None = None
        ok = False
        try:
            if self.down:
                raise LLMUnavailable("Injected primary outage")
            with observe_provider_usage(self._usage_observer(schema)):
                result = self.client.generate_json(system, user, schema, temperature)
            self.provider_used = result.provider
            ok = True
            return result
        except LLMUnavailable as error:
            mode = "down" if self.down else (
                "timeout" if isinstance(error, LLMTimeout) else "unavailable"
            )
            raise
        finally:
            if schema is ParsedIntent:
                self.attempts.append(ProviderAttempt(
                    role=self.role, provider=self.provider, ok=ok, error_mode=mode,
                ))


    def _usage_observer(
        self, schema: type[ModelT],
    ) -> Callable[[str, str, str, LLMResponse | None, str | None, RequestTelemetry], None]:
        def observe(
            provider: str, model: str, purpose: str, response: LLMResponse | None, error: str | None,
            attempt: RequestTelemetry,
        ) -> None:
            self.usage.append(ProviderUsage(
                provider=provider, model=model, stage=schema.__name__, purpose=purpose,
                role=self.role, outcome=error or ("cache_hit" if purpose == "cache" else "response"),
                input_tokens=response.input_tokens if response else None,
                output_tokens=response.output_tokens if response else None,
                total_tokens=response.total_tokens if response else None,
                **asdict(attempt),
            ))
        return observe


def _tool_call(attempt: ToolAttempt) -> ToolCall:
    code = attempt.error.code.value if attempt.error else None
    return ToolCall(
        tool=attempt.tool, call_id=attempt.call_id, attempt=attempt.number, ok=code is None,
        error_code=code, error_mode=code if code in {"timeout", "unavailable"} else None,
        retry_delay_seconds=attempt.retry_delay_seconds, latency_seconds=attempt.latency_seconds,
        args=attempt.args, data=None if attempt.tool == "search_policy" else attempt.data,
    )


class _TokenRate(BaseModel):
    input: float = Field(ge=0, allow_inf_nan=False)
    output: float = Field(ge=0, allow_inf_nan=False)


def _cost(usage: list[ProviderUsage], rates: dict[str, _TokenRate], calls: int) -> float | None:
    live = [entry for entry in usage if entry.dispatched]
    if not rates or len(live) != calls:
        return None
    total = 0.0
    for entry in live:
        rate = rates.get(f"{entry.provider}/{entry.model}")
        if rate is None:
            return None
        if (rate.input and entry.input_tokens is None) or (rate.output and entry.output_tokens is None):
            return None
        total += ((entry.input_tokens or 0) * rate.input + (entry.output_tokens or 0) * rate.output) / 1_000_000
    return total


def prepare_retrieval_dependencies() -> None:
    """Load cold embedding dependencies before starting the timed worker."""
    import_module("sentence_transformers")


class RealAgent:
    """Run evaluations with live LLM adapters and a fresh mock database per case."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._rates = TypeAdapter(dict[str, _TokenRate]).validate_json(settings.eval_token_rates_json)
        self._policy: PolicyWorker | None = None
        self._draining_policy: PolicyWorker | None = None
        self._batch_lock = Lock()

    @contextmanager
    def evaluation_batch(self) -> Iterator[dict[str, float | bool | str | None]]:
        """Warm one read-only retriever and expose setup and cleanup timing."""
        if not self._batch_lock.acquire(blocking=False):
            raise RuntimeError("An evaluation batch is already active")
        try:
            if self._policy is not None or (self._draining_policy and self._draining_policy.pending):
                raise RuntimeError("Previous evaluation retrieval worker is still active")
            self._draining_policy = None
            started = perf_counter()
            timing: dict[str, float | bool | str | None] = {}
            try:
                prepare_retrieval_dependencies()
            except Exception as error:
                elapsed = perf_counter() - started
                timing.update(
                    dependency_preparation_seconds=elapsed, retrieval_startup_seconds=elapsed,
                    startup_failure_phase="dependency_preparation", startup_error=type(error).__name__,
                )
                yield timing
                return
            worker_started = perf_counter()
            try:
                worker = PolicyWorker(
                    partial(build_policy_search, self._settings),
                    self._settings.eval_retrieval_warmup_timeout_seconds,
                )
            except Exception as error:
                finished = perf_counter()
                timing.update(
                    dependency_preparation_seconds=worker_started - started,
                    retrieval_initialization_seconds=finished - worker_started,
                    retrieval_startup_seconds=finished - started,
                    startup_failure_phase="retrieval_initialization", startup_error=type(error).__name__,
                )
                yield timing
                return
            self._policy = worker
            finished = perf_counter()
            timing.update(
                dependency_preparation_seconds=worker_started - started,
                retrieval_initialization_seconds=finished - worker_started,
                retrieval_startup_seconds=finished - started,
                retrieval_initialization_error=worker.initialization_error,
            )
            if worker.initialization_error:
                timing.update(startup_failure_phase="retrieval_initialization",
                              startup_error=worker.initialization_error.value)
            try:
                yield timing
            finally:
                cleanup, pending = worker.close()
                timing.update(retrieval_cleanup_seconds=cleanup, retrieval_worker_pending=pending)
                self._policy = None
                self._draining_policy = worker if pending else None
        finally:
            self._batch_lock.release()

    def run(self, case: GoldenCase) -> RunRecord:
        """Run one case under the active evaluation budget."""
        if self._policy is None:
            with self.evaluation_batch() as startup:
                if startup.get("startup_failure_phase"):
                    return RunRecord(request_id=case.id, status=ResolveStatus.FAILED,
                                     error=str(startup["startup_error"]))
                return self.run(case)
        if self._policy.initialization_error:
            return RunRecord(request_id=case.id, status=ResolveStatus.FAILED,
                             error="RetrievalInitializationFailed")
        budget = active_budget.get(None)
        token = None
        if budget is None:
            budget = LLMCallBudget(None)
            token = active_budget.set(budget)
        before = budget.calls
        started = perf_counter()
        try:
            record = asyncio.run(self._run_case(case, started))
            elapsed = perf_counter() - started
            calls = budget.calls - before
            return record.model_copy(update={
                "case_execution_seconds": elapsed, "latency_seconds": elapsed, "llm_calls": calls,
                "post_response_cleanup_seconds": max(0, elapsed - record.case_execution_seconds),
                "cost_usd": _cost(record.provider_usage, self._rates, calls),
            })
        finally:
            if token is not None:
                active_budget.reset(token)

    async def _run_case(self, case: GoldenCase, started: float) -> RunRecord:
        fault = case.fault
        attempts: list[ProviderAttempt] = []
        tool_attempts: list[ToolAttempt] = []
        usage: list[ProviderUsage] = []
        retrieval_queries: list[dict[str, Any]] = []
        verification_cycles: list[dict[str, Any]] = []
        assert self._policy is not None
        with TemporaryDirectory() as directory, evaluation_adapters(self._settings) as adapters:
            db_path = Path(directory) / "eval.db"
            seed.build(db_path)
            toolbox = await build_local_toolbox(self._settings, db_path, fault)
            names = self._settings.enabled_providers()
            primary = _ProviderTrace(adapters[0], names[0], "primary", attempts, usage,
                                     down=bool(fault and fault.target == "llm_primary"))
            fallback = _ProviderTrace(adapters[1], names[1], "fallback", attempts, usage) if len(names) > 1 else None
            if primary.down:
                llm = FallbackLLM(primary, fallback, stop_on_rate_limit=True, wait=lambda _: None)
            else:
                llm = FallbackLLM(primary, fallback, stop_on_rate_limit=True)
            graph = build_graph(GraphDeps(
                llm=llm,
                toolbox=toolbox, executor=ToolExecutor(on_outcome=tool_attempts.append),
                retriever=self._policy.query,
                scoped_retriever=self._policy.query_scoped,
                focused_retriever=self._policy.query_plan,
                hard_escalation_reasons=hard_escalation_reasons,
                now=lambda: seed.REF,
                record_retrieval=retrieval_queries.append,
                record_verification=verification_cycles.append,
            ))
            request = ResolveRequest(
                request_id=case.id, text=case.request_text, customer_id=case.customer_id,
            )
            state: AgentState = {"request": request}
            error = None
            graph_started = perf_counter()
            try:
                async for snapshot in graph.astream(state, stream_mode="values"):
                    state = snapshot
            except LLMCallLimitReached:
                error = LLMCallLimitReached.__name__
            graph_finished = perf_counter()
        events = state.get("audit_events", [])
        if any(event.payload.get("error") == LLMRateLimited.__name__ for event in events):
            error = LLMRateLimited.__name__
        key = state.get("verifier_cache_key")
        settled_verification = next((cycle for cycle in reversed(verification_cycles) if "verifier" in cycle), {})
        attempt_counts = Counter(attempt.call_id for attempt in tool_attempts)
        return RunRecord(
            request_id=case.id, resolution=state.get("resolution"),
            status=state.get("status", ResolveStatus.FAILED),
            tools_called=[_tool_call(attempt) for attempt in tool_attempts],
            logical_tool_calls=[
                LogicalToolCall(
                    **result.model_dump(exclude={"data"}),
                    data={"hit_count": len(result.data["hits"])}
                    if result.tool == "search_policy" and result.ok and result.data else result.data,
                    attempt_count=attempt_counts[result.call_id],
                )
                for result in state.get("tool_results", {}).values()
            ],
            ranked_policy_hits=[
                RankedPolicyHit(**hit.citation().model_dump(), rank=rank, score=hit.score)
                for rank, hit in enumerate(state.get("policy_hits", []), 1)
            ],
            parsed_intent=state.get("parsed_intent"),
            raw_parsed_intent=state.get("raw_parsed_intent"),
            effective_missing_info=state.get("missing_info", []),
            draft_produced=state.get("draft_produced", False),
            verification_reached=(state.get("verification_reached", False)
                                  or any(entry.stage == "VerifierReport" for entry in usage)),
            provider_usage=usage, audit_events=events, verifier=state.get("verifier"),
            verifier_source=settled_verification.get("source"), verifier_cache_key=key,
            retrieval_queries=retrieval_queries, verification_cycles=verification_cycles,
            provider=(fallback.provider_used if fallback else None) or primary.provider_used, provider_attempts=attempts,
            approver=state.get("approver"), retrieval_hits=[
                hit.citation() for hit in state.get("policy_hits", [])
            ],
            graph_latency_seconds=graph_finished - graph_started,
            case_execution_seconds=graph_finished - started,
            input_tokens=sum(entry.input_tokens or 0 for entry in usage if entry.dispatched),
            output_tokens=sum(entry.output_tokens or 0 for entry in usage if entry.dispatched),
            error=error,
        )
