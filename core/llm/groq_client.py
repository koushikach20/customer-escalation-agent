"""Groq JSON adapter."""

from httpx import Client
from groq import APIConnectionError, APIStatusError, APITimeoutError, Groq

from core.config import Settings
from core.llm.base import JSONProvider, LLMResponse, provider_error
from core.llm.errors import LLMConnectionFailed, LLMInvalidConfiguration, LLMTimeout


class GroqLLM(JSONProvider):
    """Generate JSON using Groq chat completions."""

    provider = "groq"

    def __init__(
        self, settings: Settings, *, repair: bool = True, http_client: Client | None = None,
    ) -> None:
        super().__init__(settings, repair=repair)
        self.model = settings.groq_model
        key = settings.groq_api_key
        self._client = (
            Groq(
                api_key=key.get_secret_value(), max_retries=0, timeout=30.0, http_client=http_client,
            )
            if self.model and key and key.get_secret_value()
            else None
        )

    def _request(self, system: str, user: str, temperature: float) -> LLMResponse:
        if self._client is None:
            raise LLMInvalidConfiguration("Set GROQ_API_KEY and GROQ_MODEL")
        try:
            result = self._client.chat.completions.create(
                model=self.model,
                messages=[
                    {"role": "system", "content": system},
                    {"role": "user", "content": user},
                ],
                response_format={"type": "json_object"},
                temperature=temperature,
            )
        except APITimeoutError:
            raise LLMTimeout("Groq timed out") from None
        except APIConnectionError:
            raise LLMConnectionFailed("Groq connection failed") from None
        except APIStatusError as error:
            body = error.body
            if isinstance(body, dict):
                body = body.get("error", body)
            code = body.get("code") if isinstance(body, dict) else None
            if error.status_code == 400 and code == "json_validate_failed":
                return LLMResponse(raw_text="", provider=self.provider, model=self.model)
            raise provider_error(
                self.provider, error.status_code, quota_exhausted=code == "insufficient_quota",
                unsupported_format=code == "unsupported_response_format"
                or (code == "unsupported_value" and isinstance(body, dict) and body.get("param") == "response_format"),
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
