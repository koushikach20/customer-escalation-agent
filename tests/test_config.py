"""Tests for local defaults and environment overrides."""

from pathlib import Path

import pytest
from pydantic import ValidationError

from core.config import Settings


@pytest.fixture(autouse=True)
def isolate_environment(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Isolate each test from the developer's environment and .env file."""
    monkeypatch.chdir(tmp_path)
    for field in Settings.model_fields:
        monkeypatch.delenv(field.upper(), raising=False)


def test_settings_defaults() -> None:
    settings = Settings.from_env()

    assert settings == Settings()
    assert settings.mock_backend_url == "http://localhost:8001"
    assert settings.llm_cache is True
    assert settings.gemini_api_key is None


def test_settings_environment_overrides(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    monkeypatch.setenv("LLM_CACHE", "false")
    monkeypatch.setenv("CHROMA_DIR", "test-index")

    settings = Settings.from_env()

    assert settings.gemini_api_key is not None
    assert settings.gemini_api_key.get_secret_value() == "test-key"
    assert "test-key" not in repr(settings)
    assert settings.llm_cache is False
    assert settings.chroma_dir == Path("test-index")


def test_settings_dotenv_fallback(monkeypatch: pytest.MonkeyPatch) -> None:
    Path(".env").write_text("GEMINI_MODEL=local-model\nGROQ_MODEL=local-fallback\n")
    monkeypatch.setenv("GEMINI_MODEL", "process-model")
    settings = Settings.from_env()

    assert settings.gemini_model == "process-model"
    assert settings.groq_model == "local-fallback"


def test_settings_rejects_invalid_boolean(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LLM_CACHE", "sometimes")

    with pytest.raises(ValidationError, match="llm_cache"):
        Settings.from_env()


@pytest.mark.parametrize("primary,fallback", [("none", "groq"), ("gemini", "other"), ("groq", "groq")])
def test_invalid_provider_selection(monkeypatch: pytest.MonkeyPatch, primary: str, fallback: str) -> None:
    """Reject unsupported and duplicate providers without exposing input secrets."""
    monkeypatch.setenv("LLM_PRIMARY_PROVIDER", primary)
    monkeypatch.setenv("LLM_FALLBACK_PROVIDER", fallback)
    monkeypatch.setenv("GROQ_API_KEY", "fake-secret")
    with pytest.raises(ValidationError) as error:
        Settings.from_env()
    assert "fake-secret" not in str(error.value)
