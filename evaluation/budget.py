"""Call-level guard for individual evaluation provider requests."""

from collections.abc import Callable
from contextvars import ContextVar
from threading import Lock
from typing import TypeVar

Result = TypeVar("Result")


class LLMCallLimitReached(RuntimeError):
    """An attempted provider request was blocked before execution."""


class LLMCallBudget:
    """Reserve slots before dispatching individual provider requests."""

    def __init__(self, limit: int | None) -> None:
        if limit is not None and limit < 0:
            raise ValueError("The LLM call limit must be non-negative.")
        self.limit = limit
        self.calls = 0
        self.blocked = False
        self._lock = Lock()

    def reserve(self) -> None:
        """Count one outbound request or reject it when the budget is spent."""
        with self._lock:
            if self.limit is not None and self.calls >= self.limit:
                self.blocked = True
                raise LLMCallLimitReached("Evaluation LLM call limit reached.")
            self.calls += 1


active_budget: ContextVar[LLMCallBudget] = ContextVar("evaluation_llm_budget")


def call_llm(request: Callable[[], Result]) -> Result:
    """Dispatch one request inside a run. Route each retry through this guard as well."""
    active_budget.get().reserve()
    return request()
