"""Bounded retries and fallback for JSON generation."""

from collections.abc import Callable
from time import sleep

from core.llm.base import LLMClient, LLMResult, ModelT, report_llm_attempt
from core.llm.errors import LLMRateLimited, LLMUnavailable


class FallbackLLM:
    """Use the primary provider with two retries, then try the fallback once."""

    def __init__(
        self,
        primary: LLMClient,
        fallback: LLMClient,
        *,
        force_primary_down: bool = False,
        stop_on_rate_limit: bool = False,
        wait: Callable[[float], None] = sleep,
    ) -> None:
        self.primary = primary
        self.fallback = fallback
        self.force_primary_down = force_primary_down
        self._wait = wait
        self._stop_on_rate_limit = stop_on_rate_limit

    def generate_json(
        self, system: str, user: str, schema: type[ModelT], temperature: float = 0
    ) -> LLMResult[ModelT]:
        """Return the responding provider's result or raise if providers fail."""
        if not self.force_primary_down:
            for attempt in range(3):
                if attempt:
                    report_llm_attempt("primary_retry")
                try:
                    return self.primary.generate_json(system, user, schema, temperature)
                except LLMUnavailable as error:
                    if self._stop_on_rate_limit and isinstance(error, LLMRateLimited):
                        raise
                    if attempt < 2:
                        self._wait(0.25 * 2**attempt)

        report_llm_attempt("fallback")
        try:
            return self.fallback.generate_json(system, user, schema, temperature)
        except LLMUnavailable as error:
            if self._stop_on_rate_limit and isinstance(error, LLMRateLimited):
                raise
            raise LLMUnavailable("Primary and fallback LLMs failed") from error
