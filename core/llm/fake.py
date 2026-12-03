"""Scripted JSON client for network-free tests and evaluations."""

from collections import deque
from collections.abc import Iterable

from pydantic import BaseModel, ValidationError

from core.llm.base import LLMResponse, LLMResult, ModelT
from core.llm.errors import LLMInvalidOutput


class FakeLLM:
    """Consume one scripted JSON string, model, or exception per call."""

    def __init__(
        self, script: Iterable[str | BaseModel | Exception], *, provider: str = "fake"
    ) -> None:
        self._script = deque(script)
        self.provider = provider
        self.calls: list[tuple[str, str, type[BaseModel], float]] = []

    def generate_json(
        self, system: str, user: str, schema: type[ModelT], temperature: float = 0
    ) -> LLMResult[ModelT]:
        """Record the call and return or raise the next scripted outcome."""
        self.calls.append((system, user, schema, temperature))
        if not self._script:
            raise AssertionError("FakeLLM script exhausted")
        outcome = self._script.popleft()
        if isinstance(outcome, Exception):
            raise outcome
        raw = outcome.model_dump_json() if isinstance(outcome, BaseModel) else outcome
        response = LLMResponse(raw_text=raw, provider=self.provider, model="fake")
        try:
            return LLMResult.validate(response, schema)
        except ValidationError as error:
            raise LLMInvalidOutput(response) from error
