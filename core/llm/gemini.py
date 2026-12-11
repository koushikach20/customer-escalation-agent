"""Gemini JSON adapter."""

import re

import httpx
from google import genai
from google.genai import errors, types

from core.config import Settings
from core.llm.base import JSONProvider, LLMResponse, provider_error
from core.llm.errors import LLMConnectionFailed, LLMInvalidConfiguration, LLMTimeout


def _quota_details(payload: object) -> tuple[bool, float]:
    """Extract only Google RPC quota and retry fields."""
    if not isinstance(payload, dict):
        return False, 0
    error = payload.get("error", payload)
    details = error.get("details") if isinstance(error, dict) else None
    quota, delay = False, 0.0
    for detail in details if isinstance(details, list) else ():
        if not isinstance(detail, dict):
            continue
        kind = detail.get("@type")
        if kind == "type.googleapis.com/google.rpc.QuotaFailure":
            quota = True
        if kind == "type.googleapis.com/google.rpc.RetryInfo":
            value = detail.get("retryDelay")
            if isinstance(value, str) and re.fullmatch(r"[0-9]{1,9}(?:\.[0-9]{1,9})?s", value):
                delay = max(delay, float(value[:-1]))
    return quota, delay


class GeminiLLM(JSONProvider):
    """Generate JSON using the Gemini Developer API."""

    provider = "gemini"
    response_format = "application/json"

    def __init__(
        self, settings: Settings, *, repair: bool = True, http_client: httpx.Client | None = None,
    ) -> None:
        super().__init__(settings, repair=repair)
        self.model = settings.gemini_model
        key = settings.gemini_api_key
        self._client = (
            genai.Client(
                vertexai=False,
                api_key=key.get_secret_value(),
                http_options=types.HttpOptions(
                    timeout=30_000, retry_options=types.HttpRetryOptions(attempts=1),
                    httpx_client=http_client,
                ),
            )
            if self.model and key and key.get_secret_value()
            else None
        )

    def _request(self, system: str, user: str, temperature: float) -> LLMResponse:
        if self._client is None:
            raise LLMInvalidConfiguration("Set GEMINI_API_KEY and GEMINI_MODEL")
        try:
            result = self._client.models.generate_content(
                model=self.model,
                contents=user,
                config=types.GenerateContentConfig(
                    system_instruction=system,
                    response_mime_type="application/json",
                    temperature=temperature,
                ),
            )
        except httpx.TimeoutException:
            raise LLMTimeout("Gemini timed out") from None
        except httpx.RequestError:
            raise LLMConnectionFailed("Gemini connection failed") from None
        except errors.APIError as error:
            quota, delay = _quota_details(error.details) if error.code == 429 else (False, 0)
            raise provider_error(self.provider, error.code, quota_exhausted=quota, retry_delay=delay) from None
        usage = result.usage_metadata
        return LLMResponse(
            raw_text=result.text or "",
            provider=self.provider,
            model=self.model,
            input_tokens=usage.prompt_token_count if usage else None,
            output_tokens=usage.candidates_token_count if usage else None,
            total_tokens=usage.total_token_count if usage else None,
        )
