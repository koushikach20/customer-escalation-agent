"""Construct enabled providers using caller-owned HTTP resources."""

from collections.abc import Iterator, Mapping
from contextlib import ExitStack, contextmanager

import httpx

from core.config import ProviderName, Settings
from core.llm.base import JSONProvider
from core.llm.telemetry import ObservedTransport


@contextmanager
def open_providers(
    settings: Settings, *, transports: Mapping[ProviderName, httpx.BaseTransport] | None = None,
) -> Iterator[tuple[JSONProvider, ...]]:
    """Open configured adapters in order, with optional guarded transports."""
    settings.require_provider_credentials()
    with ExitStack() as resources:
        adapters = []
        for provider in settings.enabled_providers():
            transport = (transports or {}).get(provider)
            client = resources.enter_context(httpx.Client(
                transport=ObservedTransport(transport or httpx.HTTPTransport()),
                timeout=30.0, follow_redirects=False,
            ))
            if provider == "gemini":
                from core.llm.gemini import GeminiLLM

                adapters.append(GeminiLLM(settings, http_client=client))
            else:
                from core.llm.groq_client import GroqLLM

                adapters.append(GroqLLM(settings, http_client=client))
        yield tuple(adapters)
