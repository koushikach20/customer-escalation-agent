"""Groq JSON adapter."""

from typing import Any

from httpx import Client
from groq import APIConnectionError, APIStatusError, APITimeoutError, Groq
from pydantic import BaseModel

from core.config import Settings
from core.llm.base import JSONProvider, LLMResponse, provider_error
from core.llm.errors import LLMConnectionFailed, LLMInvalidConfiguration, LLMTimeout, LLMUnknownFailure, LLMUnsupportedFormat
from core.llm.groq_schema import GroqSchemaUnsupported, strict_response_format
from core.llm.telemetry import current_request

_CONFIG_CODES = (
    "invalid_json_schema", "invalid_schema", "invalid_request", "invalid_parameter",
    "model_not_found", "model_decommissioned", "unsupported_response_format", "unsupported_value",
)
_ERROR_CODES = (*_CONFIG_CODES, "json_validate_failed", "insufficient_quota", "rate_limit_exceeded", "invalid_api_key")
_ERROR_TYPES = ("invalid_request_error", "authentication_error", "rate_limit_error", "server_error")


def _classify_error(error: APIStatusError) -> tuple[str | None, str, bool]:
    body = error.body
    if isinstance(body, dict):
        body = body.get("error", body)
    body = body if isinstance(body, dict) else {}
    raw_code, raw_type = body.get("code"), body.get("type")
    code = raw_code if isinstance(raw_code, str) and raw_code in _ERROR_CODES else None
    param = body.get("param")
    unsupported_format = code == "unsupported_response_format" or (
        code == "unsupported_value" and param == "response_format"
    )
    category = "unknown"
    if error.status_code == 400:
        if code == "json_validate_failed":
            category = "invalid_generation"
        elif code in _CONFIG_CODES or (
            raw_type == "invalid_request_error" and param in ("model", "response_format", "response_format.json_schema")
        ):
            category = "invalid_configuration"
    if (attempt := current_request.get()) is not None:
        attempt.http_status = error.status_code
        attempt.provider_error_code = code
        attempt.provider_error_type = raw_type if isinstance(raw_type, str) and raw_type in _ERROR_TYPES else None
        attempt.failed_generation_present = "failed_generation" in body
        if error.status_code == 400:
            attempt.provider_error_category = category
    return code, category, unsupported_format


class GroqLLM(JSONProvider):
    """Generate JSON using Groq chat completions."""

    provider = "groq"
    response_format = "json_object"

    def __init__(
        self, settings: Settings, *, repair: bool = True, http_client: Client | None = None,
    ) -> None:
        super().__init__(settings, repair=repair)
        self.model = settings.groq_model
        self._format_mode = settings.groq_response_format
        key = settings.groq_api_key
        self._client = (
            Groq(
                api_key=key.get_secret_value(), max_retries=0, timeout=30.0, http_client=http_client,
            )
            if self.model and key and key.get_secret_value()
            else None
        )

    def _native_format(self, schema: type[BaseModel], original: dict[str, Any]) -> dict[str, Any] | None:
        if self._format_mode == "json_object":
            return None
        try:
            return strict_response_format(schema, original)
        except GroqSchemaUnsupported as error:
            if self._format_mode == "auto":
                return None
            raise LLMUnsupportedFormat(str(error)) from None

    def _request(
        self, system: str, user: str, temperature: float, *, native_format: dict[str, Any] | None = None,
    ) -> LLMResponse:
        if self._client is None:
            raise LLMInvalidConfiguration("Set GROQ_API_KEY and GROQ_MODEL")
        try:
            result = self._client.chat.completions.create(
                model=self.model,
                messages=[
                    {"role": "system", "content": system},
                    {"role": "user", "content": user},
                ],
                response_format=native_format or {"type": "json_object"},
                temperature=temperature,
            )
        except APITimeoutError:
            raise LLMTimeout("Groq timed out") from None
        except APIConnectionError:
            raise LLMConnectionFailed("Groq connection failed") from None
        except APIStatusError as error:
            code, category, unsupported_format = _classify_error(error)
            if category == "invalid_generation":
                return LLMResponse(raw_text="", provider=self.provider, model=self.model)
            if error.status_code == 400 and category == "unknown":
                raise LLMUnknownFailure("groq request rejected (HTTP 400)") from None
            raise provider_error(
                self.provider, error.status_code, quota_exhausted=code == "insufficient_quota",
                unsupported_format=unsupported_format,
            ) from None
        usage = result.usage
        return LLMResponse(
            raw_text=(result.choices[0].message.content or "") if result.choices else "",
            provider=self.provider,
            model=self.model,
            input_tokens=usage.prompt_tokens if usage else None,
            output_tokens=usage.completion_tokens if usage else None,
            total_tokens=usage.total_tokens if usage else None,
        )
