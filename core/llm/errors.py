"""Errors raised by the LLM layer."""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from core.llm.base import LLMResponse


class LLMCallLimitReached(RuntimeError):
    """An LLM HTTP request was blocked before dispatch."""


class LLMUnavailable(Exception):
    """A provider could not complete the request."""

    retryable = True


class LLMConnectionFailed(LLMUnavailable):
    """The provider connection failed."""


class LLMUnknownFailure(LLMUnavailable):
    """The provider failed without an indication that retrying would help."""

    retryable = False


class LLMInvalidConfiguration(LLMUnknownFailure):
    """The provider rejected a model or request configuration."""


class LLMAuthenticationFailed(LLMUnknownFailure):
    """The provider rejected credentials or permissions."""


class LLMUnsupportedFormat(LLMInvalidConfiguration):
    """The provider rejected the requested response format."""


class LLMTimeout(LLMUnavailable):
    """The provider request timed out."""


class LLMRateLimited(LLMUnavailable):
    """The provider rejected the request due to rate limits."""

    retryable = False

    def __init__(
        self, message: str = "Provider rate limited", *, cooldown: float = 1.0, cause: str = "unknown",
    ) -> None:
        super().__init__(message)
        self.cooldown = cooldown
        self.cause = cause


class LLMInvalidOutput(Exception):
    """The provider did not produce a schema-valid response."""

    def __init__(self, response: LLMResponse) -> None:
        super().__init__("LLM response failed schema validation")
        self.response = response
