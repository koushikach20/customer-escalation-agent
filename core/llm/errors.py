"""Errors raised by the LLM layer."""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from core.llm.base import LLMResponse


class LLMUnavailable(Exception):
    """A provider could not complete the request."""


class LLMTimeout(LLMUnavailable):
    """The provider request timed out."""


class LLMRateLimited(LLMUnavailable):
    """The provider rejected the request due to rate limits."""


class LLMInvalidOutput(Exception):
    """The provider did not produce a schema-valid response."""

    def __init__(self, response: LLMResponse) -> None:
        super().__init__("LLM response failed schema validation")
        self.response = response
