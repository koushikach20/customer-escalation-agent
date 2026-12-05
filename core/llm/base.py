"""Shared interface and JSON validation for provider adapters."""

import json
from abc import ABC, abstractmethod
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, replace
from time import perf_counter
from typing import Generic, Literal, Protocol, TypeVar

from pydantic import BaseModel, ValidationError

from core.config import Settings
from core.llm.errors import LLMInvalidOutput, LLMRateLimited, LLMTimeout, LLMUnavailable

ModelT = TypeVar("ModelT", bound=BaseModel)
LLMAttempt = Literal["primary_retry", "schema_repair", "fallback"]
_attempt_observer: ContextVar[Callable[[LLMAttempt], None] | None] = ContextVar(
    "llm_attempt_observer", default=None,
)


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


@dataclass(frozen=True, kw_only=True)
class LLMResult(LLMResponse, Generic[ModelT]):
    """A validated model and the response that produced it."""

    parsed: ModelT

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

    def __init__(self, settings: Settings, *, repair: bool = True) -> None:
        from core.llm.cache import DiskCache

        self._cache = DiskCache(settings.llm_cache_dir) if settings.llm_cache else None
        self._repair = repair

    @abstractmethod
    def _request(self, system: str, user: str, temperature: float) -> LLMResponse:
        """Make a single provider request."""

    def generate_json(
        self, system: str, user: str, schema: type[ModelT], temperature: float = 0
    ) -> LLMResult[ModelT]:
        """Request JSON and repair a validation failure at most once."""
        schema_json = json.dumps(schema.model_json_schema(), sort_keys=True)
        if self._cache is not None:
            key = self._cache.key(self.provider, self.model, system, user, schema_json, temperature)
            cached = self._cache.get(key, schema)
            if cached is not None:
                return cached

        instructions = f"{system}\n\nReturn only a JSON object matching this schema:\n{schema_json}"
        started = perf_counter()
        response = self._timed_request(instructions, user, temperature, started)
        try:
            result = LLMResult.validate(response, schema)
        except ValidationError as error:
            if not self._repair:
                raise LLMInvalidOutput(response) from error
            details = error.json(include_input=False, include_context=False, include_url=False)
            repair = f"{instructions}\nYour previous output failed validation. Fix these errors:\n{details}"
            report_llm_attempt("schema_repair")
            repaired = self._timed_request(repair, user, temperature, started)
            response = replace(
                repaired,
                input_tokens=_sum_tokens(response.input_tokens, repaired.input_tokens),
                output_tokens=_sum_tokens(response.output_tokens, repaired.output_tokens),
                total_tokens=_sum_tokens(response.total_tokens, repaired.total_tokens),
            )
            try:
                result = LLMResult.validate(response, schema)
            except ValidationError as repair_error:
                raise LLMInvalidOutput(response) from repair_error
        if self._cache is not None:
            self._cache.put(key, response)
        return result

    def _timed_request(
        self, system: str, user: str, temperature: float, started: float
    ) -> LLMResponse:
        response = self._request(system, user, temperature)
        return replace(response, latency_ms=(perf_counter() - started) * 1000)


def _sum_tokens(first: int | None, second: int | None) -> int | None:
    return first + second if first is not None and second is not None else None


def provider_error(provider: str, status: int | None = None) -> LLMUnavailable:
    """Translate an SDK status without exposing its request or response body."""
    if status == 429:
        return LLMRateLimited(f"{provider} rate limited")
    if status in (408, 504):
        return LLMTimeout(f"{provider} timed out")
    return LLMUnavailable(f"{provider} request failed" + (f" (HTTP {status})" if status else ""))
