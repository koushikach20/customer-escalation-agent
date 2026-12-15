"""Call-level guard for individual evaluation provider requests."""

from collections.abc import Callable
from contextvars import ContextVar
from threading import Lock
from time import monotonic, sleep
from math import isfinite
from typing import TypeVar

from core.llm.errors import LLMCallLimitReached as LLMCallLimitReached

Result = TypeVar("Result")


class LLMCallBudget:
    """Reserve slots before dispatching individual provider requests."""

    def __init__(self, limit: int | None, intervals: dict[str, float] | None = None) -> None:
        if limit is not None and limit < 0:
            raise ValueError("The LLM call limit must be non-negative.")
        self.limit = limit
        self.calls = 0
        self.blocked = False
        self._lock = Lock()
        self.intervals = dict(intervals or {})
        if any(not isfinite(value) or value < 0 for value in self.intervals.values()):
            raise ValueError("Dispatch intervals must be finite and nonnegative.")
        self._next: dict[str, float] = {}
        self.wait_seconds: dict[str, float] = {}
        self.wait_by_attempt: dict[str, float] = {}

    def reserve(self, provider: str = "", attempt_id: str | None = None) -> None:
        """Count one outbound request or reject it when the budget is spent."""
        with self._lock:
            if self.limit is not None and self.calls >= self.limit:
                self.blocked = True
                raise LLMCallLimitReached("Evaluation LLM call limit reached.")
            if interval := self.intervals.get(provider):
                start = monotonic()
                delay = self._next.get(provider, start) - start
                if delay > 0:
                    sleep(delay)
                    waited = monotonic() - start
                    if attempt_id:
                        self.wait_by_attempt[attempt_id] = waited
                    self.wait_seconds[provider] = self.wait_seconds.get(provider, 0) + waited
                self._next[provider] = monotonic() + interval
            self.calls += 1


active_budget: ContextVar[LLMCallBudget] = ContextVar("evaluation_llm_budget")


def call_llm(request: Callable[[], Result]) -> Result:
    """Dispatch one request inside a run. Route each retry through this guard as well."""
    active_budget.get().reserve()
    return request()
