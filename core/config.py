"""Configuration for the service and its local dependencies."""

import os
from pathlib import Path

from dotenv import dotenv_values
from pydantic import BaseModel, SecretStr


class Settings(BaseModel):
    """Validated environment settings with local development defaults."""

    gemini_api_key: SecretStr | None = None
    gemini_model: str = ""
    groq_api_key: SecretStr | None = None
    groq_model: str = ""
    mock_backend_url: str = "http://localhost:8001"
    mock_backend_api_key: SecretStr | None = None
    llm_cache: bool = True
    llm_cache_dir: Path = Path(".cache/llm")
    checkpoint_db: Path = Path(".cache/checkpoints.db")
    audit_db: Path = Path(".cache/audit.db")
    chroma_dir: Path = Path(".chroma")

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
