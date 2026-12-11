"""Configuration for the service and its local dependencies."""

import os
from pathlib import Path
from typing import Literal

from dotenv import dotenv_values
from pydantic import BaseModel, ConfigDict, Field, SecretStr, model_validator

ProviderName = Literal["gemini", "groq"]


class Settings(BaseModel):
    """Validated environment settings with local development defaults."""

    model_config = ConfigDict(hide_input_in_errors=True)

    gemini_api_key: SecretStr | None = None
    gemini_model: str = ""
    groq_api_key: SecretStr | None = None
    groq_model: str = ""
    groq_response_format: Literal["json_object", "json_schema", "auto"] = "json_object"
    llm_primary_provider: ProviderName = "gemini"
    llm_fallback_provider: ProviderName | Literal["none"] = "groq"
    mock_backend_url: str = "http://localhost:8001"
    mock_backend_api_key: SecretStr | None = None
    mock_backend_db: Path = Path("domain/refunds/mock_backend/mock.db")
    mock_backend_client_timeout: float = Field(default=5.0, gt=0, allow_inf_nan=False)
    mock_backend_faults: str = "[]"
    llm_cache: bool = True
    llm_cache_dir: Path = Path(".cache/llm")
    checkpoint_db: Path = Path(".cache/checkpoints.db")
    audit_db: Path = Path(".cache/audit.db")
    cors_origins: str = ""
    chroma_dir: Path = Path(".chroma")
    eval_retrieval_warmup_timeout_seconds: float = Field(default=120, gt=0, allow_inf_nan=False)
    eval_token_rates_json: str = "{}"
    embedding_model: str = "sentence-transformers/all-MiniLM-L6-v2"

    @model_validator(mode="after")
    def validate_provider_order(self) -> "Settings":
        """Require different primary and fallback providers."""
        if self.llm_primary_provider == self.llm_fallback_provider:
            raise ValueError("The primary and fallback LLM providers must differ")
        return self

    def enabled_providers(self) -> tuple[ProviderName, ...]:
        """Return the configured providers in routing order."""
        if self.llm_fallback_provider == "none":
            return (self.llm_primary_provider,)
        return self.llm_primary_provider, self.llm_fallback_provider

    def require_provider_credentials(self) -> None:
        """Validate credentials at live entry points, keeping offline injection available."""
        for provider in self.enabled_providers():
            key = getattr(self, f"{provider}_api_key")
            model = getattr(self, f"{provider}_model")
            if not key or not key.get_secret_value().strip() or not model.strip():
                raise ValueError(f"Set {provider.upper()}_API_KEY and {provider.upper()}_MODEL")

    @classmethod
    def from_env(cls) -> "Settings":
        """Load settings from the environment, with local .env values as fallbacks."""
        environment = {**dotenv_values(".env"), **os.environ}
        values = {}
        for field in cls.model_fields:
            value = environment.get(field.upper())
            if value is not None:
                values[field] = value
        return cls.model_validate(values)
