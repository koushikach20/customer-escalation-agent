"""Budget all supported-adapter requests, with the import guard checked in tests."""

from collections.abc import Iterator
from contextlib import contextmanager

import httpx

from core.config import ProviderName, Settings
from core.llm.base import JSONProvider
from core.llm.providers import open_providers
from core.llm.telemetry import current_request
from evaluation.budget import LLMCallBudget, LLMCallLimitReached, active_budget


class GuardedTransport(httpx.BaseTransport):
    """Reserve one shared budget slot before forwarding each HTTP request."""

    def __init__(self, budget: LLMCallBudget, upstream: httpx.BaseTransport, provider: str = "") -> None:
        self._budget = budget
        self._provider = provider
        self._upstream = upstream

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        """Forward only requests that have reserved a slot."""
        attempt = current_request.get()
        try:
            self._budget.reserve(self._provider, attempt.attempt_id if attempt else None)
        except LLMCallLimitReached:
            if attempt is not None:
                attempt.dispatched = False
                attempt.blocked = True
            raise
        return self._upstream.handle_request(request)

    def close(self) -> None:
        """Close the underlying transport."""
        self._upstream.close()


@contextmanager
def evaluation_adapters(
    settings: Settings,
    *,
    gemini_upstream: httpx.BaseTransport | None = None,
    groq_upstream: httpx.BaseTransport | None = None,
) -> Iterator[tuple[JSONProvider, ...]]:
    """Guard all enabled adapters with the active run's shared budget."""
    budget = active_budget.get()
    upstreams = {"gemini": gemini_upstream, "groq": groq_upstream}
    transports: dict[ProviderName, httpx.BaseTransport] = {
        name: GuardedTransport(budget, upstreams[name] or httpx.HTTPTransport(), name)
        for name in settings.enabled_providers()
    }
    with open_providers(settings, transports=transports) as adapters:
        yield adapters
