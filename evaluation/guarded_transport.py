"""Budget all supported-adapter requests, with the import guard checked in tests."""

from collections.abc import Iterator
from contextlib import contextmanager

import httpx

from core.config import Settings
from core.llm.gemini import GeminiLLM
from core.llm.groq_client import GroqLLM
from evaluation.budget import LLMCallBudget, active_budget


class GuardedTransport(httpx.BaseTransport):
    """Reserve one shared budget slot before forwarding each HTTP request."""

    def __init__(self, budget: LLMCallBudget, upstream: httpx.BaseTransport) -> None:
        self._budget = budget
        self._upstream = upstream

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        """Forward only requests that have reserved a slot."""
        self._budget.reserve()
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
) -> Iterator[tuple[GeminiLLM, GroqLLM]]:
    """Create both supported adapters with the active evaluation run's budget."""
    budget = active_budget.get()
    with (
        httpx.Client(
            transport=GuardedTransport(budget, gemini_upstream or httpx.HTTPTransport()),
            timeout=30.0,
        ) as gemini_client,
        httpx.Client(
            transport=GuardedTransport(budget, groq_upstream or httpx.HTTPTransport()),
            timeout=30.0,
        ) as groq_client,
    ):
        yield GeminiLLM(settings, http_client=gemini_client), GroqLLM(settings, http_client=groq_client)
