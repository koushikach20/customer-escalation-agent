"""Configuration for the service and its local dependencies."""

import os
from pathlib import Path

from dotenv import dotenv_values
from pydantic import BaseModel, Field, SecretStr


class Settings(BaseModel):
    """Validated environment settings with local development defaults."""

    gemini_api_key: SecretStr | None = None
    gemini_model: str = ""
    groq_api_key: SecretStr | None = None
    groq_model: str = ""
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
