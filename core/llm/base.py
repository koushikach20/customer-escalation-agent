"""Shared interface and JSON validation for provider adapters."""

import json
import logging
from abc import ABC, abstractmethod
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import asdict, dataclass, field, replace
from time import perf_counter
from typing import Any, Generic, Literal, Protocol, TypeVar

from pydantic import BaseModel, ValidationError

from core.config import Settings
from core.llm.errors import (
    LLMAuthenticationFailed,
    LLMCallLimitReached,
    LLMInvalidConfiguration,
    LLMInvalidOutput,
    LLMRateLimited,
    LLMTimeout,
    LLMUnavailable,
    LLMUnknownFailure,
    LLMUnsupportedFormat,
)
from core.llm.telemetry import RequestTelemetry, cooldown_seconds, current_request, current_routing

_logger = logging.getLogger(__name__)

ModelT = TypeVar("ModelT", bound=BaseModel)
LLMAttempt = Literal["primary_retry", "schema_repair", "fallback"]
_attempt_observer: ContextVar[Callable[[LLMAttempt], None] | None] = ContextVar(
    "llm_attempt_observer", default=None,
)

_schema_repair_enabled: ContextVar[bool] = ContextVar("llm_schema_repair_enabled", default=True)
_generated_json_normalizer: ContextVar[Callable[[BaseModel], BaseModel] | None] = ContextVar(
    "generated_json_normalizer", default=None,
)


@contextmanager
def normalize_generated_json(normalizer: Callable[[BaseModel], BaseModel]) -> Iterator[None]:
    """Apply application-owned fields to fresh validated output before caching."""
    token = _generated_json_normalizer.set(normalizer)
    try:
        yield
    finally:
        _generated_json_normalizer.reset(token)


@contextmanager
def defer_schema_repair() -> Iterator[None]:
    """Allow a graph node to enforce a repair limit across provider calls."""
    token = _schema_repair_enabled.set(False)
    try:
        yield
    finally:
        _schema_repair_enabled.reset(token)


@contextmanager
def observe_llm_attempts(observer: Callable[[LLMAttempt], None]) -> Iterator[None]:
    """Observe retry, repair and fallback attempts within one client call."""
    token = _attempt_observer.set(observer)
    try:
        yield
    finally:
        _attempt_observer.reset(token)


def report_llm_attempt(attempt: LLMAttempt) -> None:
    """Report an attempt to the current observer, if one is registered."""
    if (observer := _attempt_observer.get()) is not None:
        observer(attempt)


@dataclass(frozen=True, kw_only=True)
class LLMResponse:
    """Raw generated text and provider metadata."""

    raw_text: str
    provider: str
    model: str
    latency_ms: float = 0
    input_tokens: int | None = None
    output_tokens: int | None = None
    total_tokens: int | None = None


_usage_observer: ContextVar[
    Callable[[str, str, str, LLMResponse | None, str | None, RequestTelemetry], None] | None
] = ContextVar("llm_usage_observer", default=None)


@contextmanager
def observe_provider_usage(
    observer: Callable[[str, str, str, LLMResponse | None, str | None, RequestTelemetry], None],
) -> Iterator[None]:
    """Observe provider responses, failures and cache hits without changing dispatch."""
    token = _usage_observer.set(observer)
    try:
        yield
    finally:
        _usage_observer.reset(token)


@dataclass(frozen=True, kw_only=True)
class LLMResult(LLMResponse, Generic[ModelT]):
    """A validated model and the response that produced it."""

    parsed: ModelT
    cache_key: str | None = None
    cache_hit: bool = field(default=False, compare=False)
    dispatched: bool = field(default=False, compare=False)

    @classmethod
    def validate(cls, response: LLMResponse, schema: type[ModelT]) -> "LLMResult[ModelT]":
        """Validate raw JSON and retain its provider metadata."""
        return cls(**vars(response), parsed=schema.model_validate_json(response.raw_text))


class LLMClient(Protocol):
    """Generate a JSON response conforming to a Pydantic model."""

    def generate_json(
        self, system: str, user: str, schema: type[ModelT], temperature: float = 0
    ) -> LLMResult[ModelT]:
        """Return validated output and provider metadata."""
        ...


class JSONProvider(ABC):
    """Run shared schema prompting, validation, repair and caching."""

    provider: str
    model: str
    response_format: str | None = None

    def __init__(self, settings: Settings, *, repair: bool = True) -> None:
        from core.llm.cache import DiskCache

        self._cache = DiskCache(settings.llm_cache_dir) if settings.llm_cache else None
        self._repair = repair

    @abstractmethod
    def _request(
        self, system: str, user: str, temperature: float, *, native_format: dict[str, Any] | None = None,
    ) -> LLMResponse:
        """Make a single provider request."""

    def _native_format(self, schema: type[BaseModel], original: dict[str, Any]) -> dict[str, Any] | None:
        return None

    def generate_json(
        self, system: str, user: str, schema: type[ModelT], temperature: float = 0
    ) -> LLMResult[ModelT]:
        """Request JSON and repair a validation failure at most once."""
        original = schema.model_json_schema()
        schema_json = json.dumps(original, sort_keys=True)
        purpose = "schema_repair" if "Repair the previous response" in system else "generate"
        try:
            native_format = self._native_format(schema, original)
        except LLMUnsupportedFormat:
            attempt = RequestTelemetry(routing=current_routing.get())
            self._observe_usage(schema.__name__, purpose, attempt, error=LLMUnsupportedFormat.__name__)
            raise
        key = None
        if self._cache is not None:
            key = self._cache.key(
                self.provider, self.model, system, user, schema_json, temperature,
                native_format=json.dumps(native_format, sort_keys=True) if native_format else None,
            )
            cached = self._cache.get(key, schema)
            if cached is not None:
                self._observe_usage(schema.__name__, "cache", self._new_attempt(native_format), cached)
                return replace(cached, cache_key=key, cache_hit=True)

        instructions = f"{system}\n\nReturn only a JSON object matching this schema:\n{schema_json}"
        started = perf_counter()
        response, result = self._timed_request(instructions, user, temperature, schema, native_format, purpose=purpose)
        if isinstance(result, ValidationError):
            if not self._repair or not _schema_repair_enabled.get():
                raise LLMInvalidOutput(response) from None
            details = result.json(include_input=False, include_context=False, include_url=False)
            repair = f"{instructions}\nYour previous output failed validation. Fix these errors:\n{details}"
            report_llm_attempt("schema_repair")
            repaired, result = self._timed_request(repair, user, temperature, schema, native_format, purpose="schema_repair")
            if isinstance(result, ValidationError):
                raise LLMInvalidOutput(repaired) from None
            response = replace(
                repaired,
                input_tokens=_sum_tokens(response.input_tokens, repaired.input_tokens),
                output_tokens=_sum_tokens(response.output_tokens, repaired.output_tokens),
                total_tokens=_sum_tokens(response.total_tokens, repaired.total_tokens),
            )
        response = replace(response, latency_ms=(perf_counter() - started) * 1000)
        if (normalizer := _generated_json_normalizer.get()) is not None:
            parsed = normalizer(result.parsed)
            result = replace(result, parsed=parsed)
            response = replace(response, raw_text=parsed.model_dump_json())
        if self._cache is not None:
            self._cache.put(key, response)
        return replace(result, **vars(response), cache_key=key)

    def _new_attempt(self, native_format: dict[str, Any] | None) -> RequestTelemetry:
        selected_format = native_format["type"] if native_format is not None else self.response_format
        return RequestTelemetry(routing=current_routing.get(), response_format=selected_format)

    def _timed_request(
        self, system: str, user: str, temperature: float, schema: type[ModelT],
        native_format: dict[str, Any] | None, *, purpose: str,
    ) -> tuple[LLMResponse, LLMResult[ModelT] | ValidationError]:
        started = perf_counter()
        attempt = self._new_attempt(native_format)
        token = current_request.set(attempt)
        response = None
        category = None
        try:
            if native_format is None:
                response = self._request(system, user, temperature)
            else:
                response = self._request(system, user, temperature, native_format=native_format)
            try:
                return response, replace(LLMResult.validate(response, schema), dispatched=attempt.dispatched)
            except ValidationError as error:
                category = LLMInvalidOutput.__name__
                return response, error
        except (LLMUnavailable, LLMCallLimitReached) as error:
            if attempt.blocked:
                category = LLMCallLimitReached.__name__
                raise LLMCallLimitReached("LLM HTTP request limit reached") from None
            category = type(error).__name__
            if isinstance(error, LLMRateLimited):
                attempt.rate_limit_cause = error.cause
                attempt.cooldown_seconds = error.cooldown
            raise
        except Exception:
            category = LLMUnknownFailure.__name__
            raise LLMUnknownFailure(f"{self.provider} request failed") from None
        finally:
            current_request.reset(token)
            attempt.latency_ms = (perf_counter() - started) * 1000
            self._observe_usage(schema.__name__, purpose, attempt, response, category)

    def _observe_usage(
        self, stage: str, purpose: str, attempt: RequestTelemetry,
        response: LLMResponse | None = None, error: str | None = None,
    ) -> None:
        _logger.info(
            "LLM provider=%s model=%s stage=%s purpose=%s outcome=%s input_tokens=%s output_tokens=%s %s",
            self.provider, self.model, stage, purpose, error or ("cache_hit" if purpose == "cache" else "response"),
            response.input_tokens if response else None, response.output_tokens if response else None, asdict(attempt),
        )
        if (observer := _usage_observer.get()) is not None:
            observer(self.provider, self.model, purpose, response, error, attempt)


def _sum_tokens(first: int | None, second: int | None) -> int | None:
    return first + second if first is not None and second is not None else None


def provider_error(
    provider: str, status: int | None = None, *, quota_exhausted: bool = False,
    retry_delay: float = 0, unsupported_format: bool = False,
) -> LLMUnavailable:
    """Translate an SDK status without exposing its request or response body."""
    if status == 429:
        attempt = current_request.get()
        headers = attempt.rate_limits if attempt else {}
        cause = "quota_exhausted" if quota_exhausted else "unknown"
        for counter in ("requests", "tokens"):
            if headers.get(f"x-ratelimit-remaining-{counter}") == "0":
                cause = "quota_exhausted"
        return LLMRateLimited(
            f"{provider} rate limited", cooldown=max(retry_delay, cooldown_seconds(headers)), cause=cause,
        )
    if status in (408, 504):
        return LLMTimeout(f"{provider} timed out")
    message = f"{provider} request failed" + (f" (HTTP {status})" if status else "")
    if status in (401, 403):
        return LLMAuthenticationFailed(message)
    if unsupported_format or status == 415:
        return LLMUnsupportedFormat(message)
    if status in (400, 404, 405, 413, 422):
        return LLMInvalidConfiguration(message)
    if status is not None and 500 <= status < 600:
        return LLMUnavailable(message)
    return LLMUnknownFailure(message)
