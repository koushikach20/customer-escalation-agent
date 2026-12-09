"""Bounded retries and fallback for JSON generation."""

from collections.abc import Callable
from threading import Lock
from time import monotonic, sleep

from core.llm.base import LLMClient, LLMResult, ModelT, report_llm_attempt
from core.llm.errors import LLMRateLimited, LLMUnavailable
from core.llm.telemetry import current_routing


class FallbackLLM:
    """Use the primary provider with two retries, then try the fallback once."""

    def __init__(
        self,
        primary: LLMClient,
        fallback: LLMClient | None = None,
        *,
        force_primary_down: bool = False,
        stop_on_rate_limit: bool = False,
        wait: Callable[[float], None] = sleep,
        max_retries: int = 2,
    ) -> None:
        self.primary = primary
        self.fallback = fallback
        self.force_primary_down = force_primary_down
        self._wait = wait
        self._stop_on_rate_limit = stop_on_rate_limit
        self._max_retries = max_retries
        if max_retries < 0:
            raise ValueError("The LLM retry limit must be non-negative")
        self._cooldowns: dict[str, tuple[float, str, str]] = {}
        self._interruption: tuple[str, float, str] | None = None
        self._lock = Lock()

    def generate_json(
        self, system: str, user: str, schema: type[ModelT], temperature: float = 0
    ) -> LLMResult[ModelT]:
        """Return the responding provider's result or raise if providers fail."""
        with self._lock:
            interruption = self._interruption
        if interruption is not None:
            message, delay, cause = interruption
            raise LLMRateLimited(message, cooldown=delay, cause=cause)
        error: LLMUnavailable = LLMUnavailable("Primary provider unavailable")
        if not self.force_primary_down:
            for attempt in range(self._max_retries + 1):
                if attempt:
                    report_llm_attempt("primary_retry")
                try:
                    return self._generate(
                        self.primary, "primary", "primary_retry" if attempt else "primary",
                        system, user, schema, temperature,
                    )
                except LLMUnavailable as failure:
                    error = failure
                    if self._stop_on_rate_limit and isinstance(failure, LLMRateLimited):
                        raise
                    if not failure.retryable or attempt == self._max_retries:
                        break
                    self._wait(0.25 * 2**attempt)

        if self.fallback is None:
            raise error
        report_llm_attempt("fallback")
        return self._generate(self.fallback, "fallback", "fallback", system, user, schema, temperature)

    def _generate(
        self, client: LLMClient, role: str, routing: str,
        system: str, user: str, schema: type[ModelT], temperature: float,
    ) -> LLMResult[ModelT]:
        with self._lock:
            cooldown = self._cooldowns.get(role)
        if cooldown is not None:
            until, message, cause = cooldown
            if (remaining := until - monotonic()) > 0:
                raise LLMRateLimited(message, cooldown=remaining, cause=cause)
        token = current_routing.set(routing)
        try:
            return client.generate_json(system, user, schema, temperature)
        except LLMRateLimited as error:
            until = monotonic() + error.cooldown
            with self._lock:
                if self._stop_on_rate_limit:
                    self._interruption = (str(error), error.cooldown, error.cause)
                else:
                    previous = self._cooldowns.get(role)
                    if previous is None or previous[0] < until:
                        self._cooldowns[role] = (until, str(error), error.cause)
            raise
        finally:
            current_routing.reset(token)
